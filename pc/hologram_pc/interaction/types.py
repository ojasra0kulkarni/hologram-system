"""Interaction-layer vocabulary.

The chain the brief asks for:

    HandState  ->  GestureState  ->  InteractionCommand

`HandState` is produced by the vision layer and knows about pixels.
`GestureState` is a classification: what the hand is *doing*.
`InteractionCommand` is what the object should *do about it* -- deltas only,
no absolute pose, so the renderer stays authoritative over object state.

Nothing here imports mediapipe, cv2, or any networking code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence, Tuple


class GestureKind(str, Enum):
    """What a single hand is doing. Values are the wire representation."""

    NONE = "none"            # no hand present
    OPEN_PALM = "open_palm"  # tracked, deliberately not interacting
    PINCH = "pinch"          # thumb + index closed: the grab gesture
    FIST = "fist"            # all fingers curled: pause interaction
    POINT = "point"          # index extended, others curled: selection
    UNKNOWN = "unknown"      # tracked but not confidently classified


class InteractionKind(str, Enum):
    """What the interaction engine decided to do with the gesture(s)."""

    IDLE = "idle"
    ROTATE = "rotate"
    SCALE = "scale"
    TRANSLATE = "translate"
    SELECT = "select"
    PAUSED = "paused"


@dataclass(frozen=True)
class GestureState:
    """Classification of one hand at one instant."""

    hand_index: int
    handedness: str
    kind: GestureKind
    confidence: float
    # 0 = fully closed pinch, 1 = wide open. Continuous, so the client can
    # drive a visual affordance rather than only reacting to the threshold.
    pinch: float
    # Smoothed pinch-point position in interaction space, x/y in [0,1],
    # z is the hand's relative depth proxy.
    position: Tuple[float, float, float]
    # Per-second velocity in interaction space.
    velocity: Tuple[float, float, float]
    # Extended-finger flags, thumb..pinky. Useful for future gestures.
    fingers_extended: Tuple[bool, bool, bool, bool, bool] = (
        False, False, False, False, False)

    @property
    def is_pinching(self) -> bool:
        return self.kind is GestureKind.PINCH


@dataclass(frozen=True)
class InteractionCommand:
    """A frame's worth of object control. Deltas, never absolutes.

    Sending deltas rather than an absolute pose means a dropped or reordered
    packet degrades into a slightly smaller movement instead of a visible
    snap, and the renderer remains the single owner of object state.
    """

    kind: InteractionKind
    # radians this frame, applied in object space
    rotation_delta: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    # multiplicative-ish scale delta; 0.0 means no change
    scale_delta: float = 0.0
    # normalised units this frame
    position_delta: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    confidence: float = 0.0
    # id of whatever the user is pointing at, when kind is SELECT
    target: Optional[str] = None

    @property
    def is_idle(self) -> bool:
        return (
            self.kind in (InteractionKind.IDLE, InteractionKind.PAUSED)
            and self.rotation_delta == (0.0, 0.0, 0.0)
            and self.scale_delta == 0.0
            and self.position_delta == (0.0, 0.0, 0.0)
        )


@dataclass(frozen=True)
class InteractionFrame:
    """Everything the interaction layer produced for one tracking frame."""

    frame_id: int
    capture_ns: int
    gestures: Sequence[GestureState] = field(default_factory=tuple)
    command: InteractionCommand = field(
        default_factory=lambda: InteractionCommand(InteractionKind.IDLE))
