"""Vision-layer vocabulary.

This module is the boundary between MediaPipe and the rest of the system.
Nothing downstream (gesture engine, networking, renderer) should import
mediapipe directly -- it consumes these types instead. That keeps the
landmark backend swappable and keeps object code ignorant of the CV stack.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional, Sequence, Tuple

import numpy as np


class HandLandmarkIndex(IntEnum):
    """Canonical MediaPipe 21-point hand topology indices."""

    WRIST = 0
    THUMB_CMC = 1
    THUMB_MCP = 2
    THUMB_IP = 3
    THUMB_TIP = 4
    INDEX_MCP = 5
    INDEX_PIP = 6
    INDEX_DIP = 7
    INDEX_TIP = 8
    MIDDLE_MCP = 9
    MIDDLE_PIP = 10
    MIDDLE_DIP = 11
    MIDDLE_TIP = 12
    RING_MCP = 13
    RING_PIP = 14
    RING_DIP = 15
    RING_TIP = 16
    PINKY_MCP = 17
    PINKY_PIP = 18
    PINKY_DIP = 19
    PINKY_TIP = 20


NUM_LANDMARKS = 21

# MediaPipe 1.x removed mediapipe.python.solutions (and with it the
# HAND_CONNECTIONS constant and drawing_utils), so the topology is declared
# here rather than imported. See docs/architecture.md.
HAND_CONNECTIONS: Tuple[Tuple[int, int], ...] = (
    # thumb
    (0, 1), (1, 2), (2, 3), (3, 4),
    # index
    (0, 5), (5, 6), (6, 7), (7, 8),
    # middle
    (5, 9), (9, 10), (10, 11), (11, 12),
    # ring
    (9, 13), (13, 14), (14, 15), (15, 16),
    # pinky
    (13, 17), (17, 18), (18, 19), (19, 20),
    # palm closure
    (0, 17),
)

FINGERTIPS: Tuple[int, ...] = (
    HandLandmarkIndex.THUMB_TIP,
    HandLandmarkIndex.INDEX_TIP,
    HandLandmarkIndex.MIDDLE_TIP,
    HandLandmarkIndex.RING_TIP,
    HandLandmarkIndex.PINKY_TIP,
)


@dataclass(frozen=True)
class HandState:
    """One tracked hand at one instant.

    landmarks:       (21, 3) float32, normalised image space.
                     x,y in [0,1] relative to frame width/height; z is depth
                     relative to the wrist, in roughly the same scale as x.
    world_landmarks: (21, 3) float32, metric-ish space in metres, origin at
                     the hand's approximate geometric centre. Camera-pose
                     independent, which is what the gesture engine wants for
                     scale-invariant measurements.
    """

    index: int
    handedness: str          # "Left" | "Right" (as reported by MediaPipe)
    handedness_score: float
    landmarks: np.ndarray
    world_landmarks: Optional[np.ndarray] = None

    def point(self, idx: int) -> np.ndarray:
        return self.landmarks[idx]


@dataclass(frozen=True)
class FrameStamps:
    """Monotonic nanosecond stamps for one frame's trip through the pipeline.

    All values come from time.perf_counter_ns() so they are immune to wall
    clock changes. Wall-clock time is never used for latency maths.
    """

    capture_ns: int              # frame grabbed off the camera
    mp_submit_ns: int = 0        # handed to MediaPipe detect_async
    mp_result_ns: int = 0        # result_callback fired

    @property
    def inference_ms(self) -> float:
        if not self.mp_result_ns or not self.mp_submit_ns:
            return 0.0
        return (self.mp_result_ns - self.mp_submit_ns) / 1e6

    @property
    def capture_to_result_ms(self) -> float:
        if not self.mp_result_ns:
            return 0.0
        return (self.mp_result_ns - self.capture_ns) / 1e6


@dataclass(frozen=True)
class TrackingFrame:
    """The complete output of the vision layer for one processed frame."""

    frame_id: int
    stamps: FrameStamps
    hands: Sequence[HandState] = field(default_factory=tuple)
    frame_width: int = 0
    frame_height: int = 0

    @property
    def num_hands(self) -> int:
        return len(self.hands)
