"""The interaction engine: GestureState[] -> InteractionCommand.

Gesture bindings (all thresholds and gains live in config):

    open palm          idle (and resumes from pause)
    pinch + move       GRAB: translate the object through space
    two-finger spread  scale, from thumb-index distance on one hand
    fist               pause -- freezes interaction, holds pose
    point              select

Objects spin on their own; there is no manual rotation binding. That is
deliberate. A rotationally symmetric object -- an arc reactor, the atom's
nucleus -- barely appears to move when it spins, so rotation is a poor way to
show life in a pyramid. Translation is unmistakable, so the grab gesture is
spent on it.

Only *deltas* leave this module. The renderer owns absolute object state, so
a dropped packet costs a fraction of a unit rather than a visible snap.
"""

from __future__ import annotations

import time
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .gestures import GestureRecognizer
from .spaces import ActiveRegion, CameraToInteraction, apply_deadzone
from .types import (
    GestureKind,
    GestureState,
    InteractionCommand,
    InteractionFrame,
    InteractionKind,
)


class InteractionEngine:
    """Stateful: remembers the anchor a drag started from."""

    def __init__(self, cfg, aspect: float = 4.0 / 3.0) -> None:
        self._cfg = cfg
        self._recognizer = GestureRecognizer(cfg)
        self._space = CameraToInteraction(
            ActiveRegion(*cfg.active_region), aspect=aspect)
        self._anchor: Optional[Tuple[float, float, float]] = None
        self._anchor_hand: Optional[str] = None
        self._span: Optional[float] = None
        self._pinch_ref: Optional[float] = None
        self._pinch_ref_hand: Optional[str] = None
        self._scale_cooldown = 0.0
        self._paused = False
        self._fist_frames = 0
        self._palm_frames = 0
        self._frames = 0

    # -------------------------------------------------------------- config

    def set_aspect(self, aspect: float) -> None:
        self._space.set_aspect(aspect)

    def reset(self) -> None:
        self._recognizer.reset()
        self._anchor = None
        self._anchor_hand = None
        self._span = None
        self._pinch_ref = None
        self._pinch_ref_hand = None
        self._scale_cooldown = 0.0
        self._paused = False
        self._fist_frames = 0
        self._palm_frames = 0

    @property
    def paused(self) -> bool:
        return self._paused

    # --------------------------------------------------------------- main

    def process(self, tracking, t: Optional[float] = None) -> InteractionFrame:
        now = time.perf_counter() if t is None else t
        hands = tracking.hands if tracking is not None else ()
        gestures = self._recognizer.classify(hands, now)
        command = self._command(gestures, now)
        self._frames += 1
        return InteractionFrame(
            frame_id=tracking.frame_id if tracking is not None else self._frames,
            capture_ns=tracking.stamps.capture_ns if tracking is not None else 0,
            gestures=tuple(gestures),
            command=command,
        )

    # ----------------------------------------------------------- commands

    def _command(self, gestures: Sequence[GestureState],
                 now: float) -> InteractionCommand:
        cfg = self._cfg

        # Pause latches on a held fist and releases on a held open palm.
        #
        # Both need a hold because a hand moving into a pinch passes through
        # a frame or two that classify as open palm while the pinch ratio
        # catches up. Releasing on a single such frame made pausing unreliable
        # in exactly the situation it exists for.
        if any(g.kind is GestureKind.FIST for g in gestures):
            self._fist_frames += 1
            self._palm_frames = 0
        elif any(g.kind is GestureKind.OPEN_PALM for g in gestures):
            self._palm_frames += 1
            self._fist_frames = 0
        else:
            self._fist_frames = 0
            self._palm_frames = 0

        if self._fist_frames >= cfg.pause_hold_frames:
            if not self._paused:
                self._paused = True
                self._drop_anchors()
        elif self._palm_frames >= cfg.resume_hold_frames:
            self._paused = False

        if self._paused:
            return InteractionCommand(InteractionKind.PAUSED, confidence=1.0)

        pinching = [g for g in gestures if g.is_pinching]

        # Two pinched hands still scale, by the distance between them. It is
        # the more precise of the two scale gestures and costs nothing to keep.
        if len(pinching) >= 2:
            self._drop_scale_ref()
            return self._scale_two_hand(pinching[:2])
        self._span = None

        # One pinched hand grabs and drags.
        if len(pinching) == 1:
            self._drop_scale_ref()
            # Releasing a grab means opening the fingers, which would otherwise
            # read as a deliberate two-finger spread and inflate the object.
            # Suppress the spread gesture briefly after any grab.
            self._scale_cooldown = now + cfg.scale_cooldown_s
            return self._translate(pinching[0])
        self._anchor = None
        self._anchor_hand = None

        # Otherwise, an unpinched hand's thumb-index spread drives scale.
        spread = self._scale_two_finger(gestures, now)
        if spread is not None:
            return spread

        pointing = [g for g in gestures if g.kind is GestureKind.POINT]
        if pointing:
            return InteractionCommand(
                InteractionKind.SELECT, confidence=pointing[0].confidence)

        return InteractionCommand(InteractionKind.IDLE)

    # --------------------------------------------------------- translation

    def _translate(self, g: GestureState) -> InteractionCommand:
        """Grab and move. Hand travel maps to object travel."""
        cfg = self._cfg
        p = self._space.point(g.position)

        # A new pinch, or a pinch that changed hands, starts a fresh drag.
        # Without this the object leaps by the whole gap between where the
        # last drag ended and where this one began.
        if self._anchor is None or self._anchor_hand != g.handedness:
            self._anchor = p
            self._anchor_hand = g.handedness
            return InteractionCommand(InteractionKind.TRANSLATE,
                                      confidence=g.confidence)

        dx = apply_deadzone(p[0] - self._anchor[0], cfg.translate_deadzone)
        dy = apply_deadzone(p[1] - self._anchor[1], cfg.translate_deadzone)
        self._anchor = p

        tx = float(np.clip(dx * cfg.translate_gain,
                           -cfg.max_translate_step, cfg.max_translate_step))
        ty = float(np.clip(dy * cfg.translate_gain,
                           -cfg.max_translate_step, cfg.max_translate_step))

        if tx == 0.0 and ty == 0.0:
            return InteractionCommand(InteractionKind.TRANSLATE,
                                      confidence=g.confidence)
        return InteractionCommand(
            kind=InteractionKind.TRANSLATE,
            position_delta=(tx, ty, 0.0),
            confidence=g.confidence,
        )

    # --------------------------------------------------------------- scale

    def _scale_two_finger(self, gestures: Sequence[GestureState],
                          now: float) -> Optional[InteractionCommand]:
        """Scale from one hand's thumb-index separation.

        `GestureState.pinch` is already the normalised 0-1 spread (0 fully
        closed, 1 fully open) and is palm-length relative, so it means the same
        thing at any distance from the camera.
        """
        cfg = self._cfg
        if now < self._scale_cooldown:
            return None

        # Only an open, tracked hand drives this -- not a fist, and not a
        # hand that is barely detected.
        candidates = [g for g in gestures
                      if g.kind in (GestureKind.OPEN_PALM, GestureKind.UNKNOWN)
                      and g.confidence >= cfg.scale_min_confidence]
        if not candidates:
            self._drop_scale_ref()
            return None
        g = candidates[0]

        spread = max(cfg.min_scale_span, g.pinch)
        if self._pinch_ref is None or self._pinch_ref_hand != g.handedness:
            self._pinch_ref = spread
            self._pinch_ref_hand = g.handedness
            return None

        # Log ratio, like the two-hand path: opening and closing the fingers
        # back to where they started restores the original size exactly.
        ratio = float(np.log(spread / self._pinch_ref))
        delta = apply_deadzone(ratio, cfg.spread_deadzone)
        self._pinch_ref = spread
        if delta == 0.0:
            return None

        s = float(np.clip(delta * cfg.spread_gain,
                          -cfg.max_scale_step, cfg.max_scale_step))
        return InteractionCommand(
            kind=InteractionKind.SCALE,
            scale_delta=s,
            confidence=g.confidence,
        )

    def _scale_two_hand(self, pair: Sequence[GestureState]) -> InteractionCommand:
        cfg = self._cfg
        a = self._space.point(pair[0].position)
        b = self._space.point(pair[1].position)
        span = float(np.hypot(a[0] - b[0], a[1] - b[1]))

        if self._span is None or self._span < cfg.min_scale_span:
            self._span = max(span, cfg.min_scale_span)
            return InteractionCommand(
                InteractionKind.SCALE,
                confidence=min(pair[0].confidence, pair[1].confidence))

        # Log of the span *ratio*, not the raw difference.
        #
        # A linear delta is not reversible: spreading the hands by 0.2 and
        # bringing them back by 0.2 does not restore the original size,
        # because the same absolute change means a different proportional
        # change at a different starting span. A log ratio is symmetric by
        # construction -- the client applies scale *= exp(delta), so any path
        # that returns the hands to their original separation returns the
        # object to its original size.
        span = max(span, cfg.min_scale_span)
        ratio = float(np.log(span / self._span))
        delta = apply_deadzone(ratio, cfg.scale_deadzone)
        self._span = span
        s = float(np.clip(delta * cfg.scale_gain,
                          -cfg.max_scale_step, cfg.max_scale_step))
        # Two pinches also cancel any single-hand drag in progress.
        self._anchor = None
        self._anchor_hand = None
        return InteractionCommand(
            kind=InteractionKind.SCALE,
            scale_delta=s,
            confidence=min(pair[0].confidence, pair[1].confidence),
        )

    # -------------------------------------------------------------- state

    def _drop_scale_ref(self) -> None:
        self._pinch_ref = None
        self._pinch_ref_hand = None

    def _drop_anchors(self) -> None:
        self._anchor = None
        self._anchor_hand = None
        self._span = None
        self._drop_scale_ref()
