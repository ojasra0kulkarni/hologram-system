"""Gesture classification: HandState -> GestureState.

Every measurement here is **scale-invariant**. Raw landmark distances shrink
as the hand moves away from the lens, so a fixed pixel threshold would make a
pinch register at 40 cm and refuse to register at 70 cm. Distances are
therefore divided by the hand's own palm length, which makes a pinch the same
number wherever the hand is.

Per-hand state (filters, hysteresis) is keyed by handedness rather than by
MediaPipe's hand index, because the index can swap between frames when two
hands cross while handedness does not.
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..vision.types import HandLandmarkIndex as L
from ..vision.types import HandState
from .filters import Hysteresis, OneEuroFilter, ScalarOneEuro
from .types import GestureKind, GestureState

# (tip, pip) pairs used for the "is this finger extended" test.
_FINGER_JOINTS = (
    (L.THUMB_TIP, L.THUMB_IP),
    (L.INDEX_TIP, L.INDEX_PIP),
    (L.MIDDLE_TIP, L.MIDDLE_PIP),
    (L.RING_TIP, L.RING_PIP),
    (L.PINKY_TIP, L.PINKY_PIP),
)


def palm_length(landmarks: np.ndarray) -> float:
    """Wrist -> middle knuckle, the reference length for every ratio here.

    Chosen over hand width because it barely changes as fingers open and
    close, so ratios built on it do not drift during the very gestures they
    are meant to classify.
    """
    return float(np.linalg.norm(
        landmarks[L.MIDDLE_MCP][:2] - landmarks[L.WRIST][:2]))


def pinch_ratio(landmarks: np.ndarray) -> float:
    """Thumb-index separation as a multiple of palm length.

    Roughly: < 0.35 pinched, > 1.2 open. Independent of distance to camera.
    """
    scale = palm_length(landmarks)
    if scale < 1e-6:
        return 10.0
    d = float(np.linalg.norm(landmarks[L.THUMB_TIP][:2] - landmarks[L.INDEX_TIP][:2]))
    return d / scale


def fingers_extended(landmarks: np.ndarray) -> Tuple[bool, ...]:
    """Per-finger extension, thumb..pinky.

    A finger is extended when its tip is further from the wrist than its own
    PIP joint. This is orientation-independent, unlike the common
    'tip.y < pip.y' test which silently breaks the moment the hand is not
    upright -- and hands over a hologram pyramid are rarely upright.
    """
    wrist = landmarks[L.WRIST][:2]
    out: List[bool] = []
    for tip, pip in _FINGER_JOINTS:
        d_tip = float(np.linalg.norm(landmarks[tip][:2] - wrist))
        d_pip = float(np.linalg.norm(landmarks[pip][:2] - wrist))
        out.append(d_tip > d_pip * 1.05)
    return tuple(out)


class _HandTrack:
    """Per-hand persistent state: filters and the pinch Schmitt trigger."""

    __slots__ = ("position", "pinch", "grip", "last_seen")

    def __init__(self, cfg) -> None:
        self.position = OneEuroFilter(cfg.position_min_cutoff, cfg.position_beta)
        self.pinch = ScalarOneEuro(cfg.pinch_min_cutoff, cfg.pinch_beta)
        self.grip = Hysteresis(cfg.pinch_on_ratio, cfg.pinch_off_ratio)
        self.last_seen = 0.0


class GestureRecognizer:
    """Stateful classifier. One instance for the whole session."""

    def __init__(self, cfg) -> None:
        self._cfg = cfg
        self._tracks: Dict[str, _HandTrack] = {}

    def reset(self) -> None:
        self._tracks.clear()

    def _track(self, handedness: str) -> _HandTrack:
        t = self._tracks.get(handedness)
        if t is None:
            t = _HandTrack(self._cfg)
            self._tracks[handedness] = t
        return t

    def classify(self, hands: Sequence[HandState],
                 t: Optional[float] = None) -> List[GestureState]:
        now = time.perf_counter() if t is None else t
        out: List[GestureState] = []
        seen: set = set()

        for hand in hands:
            key = hand.handedness or f"idx{hand.index}"
            seen.add(key)
            track = self._track(key)

            # Drop stale filter state if this hand vanished for a while --
            # otherwise it re-appears with a velocity computed across the gap
            # and the object lurches.
            if track.last_seen and (now - track.last_seen) > self._cfg.track_timeout_s:
                track.position.reset()
                track.pinch.reset()
                track.grip.reset()
            track.last_seen = now

            lm = hand.landmarks
            raw_ratio = pinch_ratio(lm)
            # The Schmitt trigger sees the RAW ratio, not the filtered one.
            #
            # Filtering before the threshold added the filter's settling time
            # to every gesture transition: moving from a fist into a pinch
            # spent several frames with a stale high ratio, during which the
            # hand classified as an open palm and silently released pause.
            # Hysteresis is already the anti-chatter mechanism, so filtering
            # here bought nothing and cost responsiveness.
            gripping = track.grip.update(raw_ratio)
            # The filtered value drives only the continuous 0-1 readout, where
            # smoothness matters and a few ms of lag is invisible.
            ratio = track.pinch(raw_ratio, now)
            extended = fingers_extended(lm)

            # The pinch point is the thumb/index midpoint: the natural pivot
            # of a physical pinch, and steadier than either fingertip alone.
            raw_point = (lm[L.THUMB_TIP] + lm[L.INDEX_TIP]) * 0.5
            point = track.position(raw_point.astype(np.float64), now)
            vel = track.position.velocity
            velocity = (float(vel[0]), float(vel[1]), float(vel[2])) \
                if vel is not None else (0.0, 0.0, 0.0)

            kind, conf = self._kind(gripping, ratio, extended)
            out.append(GestureState(
                hand_index=hand.index,
                handedness=hand.handedness,
                kind=kind,
                confidence=conf * hand.handedness_score,
                pinch=float(np.clip(ratio / max(1e-6, self._cfg.pinch_open_ratio), 0.0, 1.0)),
                position=(float(point[0]), float(point[1]), float(point[2])),
                velocity=velocity,
                fingers_extended=extended,  # type: ignore[arg-type]
            ))

        for key in list(self._tracks):
            if key not in seen and (now - self._tracks[key].last_seen) > 2.0:
                del self._tracks[key]
        return out

    def _kind(self, gripping: bool, ratio: float,
              ext: Tuple[bool, ...]) -> Tuple[GestureKind, float]:
        n_ext = sum(ext[1:])       # ignore the thumb; it is unreliable curled
        cfg = self._cfg

        # Fist is tested BEFORE pinch. In a real closed fist the thumb wraps
        # across the curled fingers, so thumb-to-index distance is small and
        # the pinch ratio alone would happily call it a pinch. No extended
        # finger is the unambiguous signal, so it wins.
        if n_ext == 0:
            return GestureKind.FIST, 0.9

        if gripping:
            # Confidence rises the further inside the threshold we are.
            margin = (cfg.pinch_off_ratio - ratio) / max(1e-6, cfg.pinch_off_ratio)
            return GestureKind.PINCH, float(np.clip(0.6 + margin, 0.0, 1.0))

        if ext[1] and not any(ext[2:]):
            return GestureKind.POINT, 0.85

        if n_ext >= 3:
            return GestureKind.OPEN_PALM, float(np.clip(0.5 + 0.15 * n_ext, 0.0, 1.0))

        return GestureKind.UNKNOWN, 0.4


def two_hand_span(gestures: Sequence[GestureState]) -> Optional[float]:
    """Distance between two pinch points, or None if fewer than two pinches."""
    pinching = [g for g in gestures if g.is_pinching]
    if len(pinching) < 2:
        return None
    a = np.asarray(pinching[0].position[:2])
    b = np.asarray(pinching[1].position[:2])
    return float(np.linalg.norm(a - b))
