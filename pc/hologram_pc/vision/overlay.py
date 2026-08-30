"""Landmark drawing.

MediaPipe 1.x dropped `mediapipe.python.solutions.drawing_utils`, so the
skeleton overlay is drawn directly with OpenCV against the topology declared
in `types.HAND_CONNECTIONS`.

This module is debug-only. Nothing here runs in performance mode, and nothing
downstream depends on it -- it exists so a human can see what the tracker sees.
"""

from __future__ import annotations

from typing import Iterable, Sequence

import cv2
import numpy as np

from .types import HAND_CONNECTIONS, HandLandmarkIndex, HandState

# BGR. Per-finger colouring makes it obvious at a glance when the model
# mislabels a digit.
_FINGER_COLORS = {
    "thumb": (80, 180, 255),
    "index": (80, 255, 140),
    "middle": (255, 210, 80),
    "ring": (255, 130, 200),
    "pinky": (170, 120, 255),
    "palm": (200, 200, 200),
}

_CONNECTION_GROUP = {}
for _c in HAND_CONNECTIONS:
    _a, _b = _c
    if _b <= 4:
        _CONNECTION_GROUP[_c] = "thumb"
    elif _b <= 8:
        _CONNECTION_GROUP[_c] = "index"
    elif _b <= 12:
        _CONNECTION_GROUP[_c] = "middle"
    elif _b <= 16:
        _CONNECTION_GROUP[_c] = "ring"
    else:
        _CONNECTION_GROUP[_c] = "pinky"
_CONNECTION_GROUP[(0, 17)] = "palm"
_CONNECTION_GROUP[(5, 9)] = "palm"
_CONNECTION_GROUP[(9, 13)] = "palm"
_CONNECTION_GROUP[(13, 17)] = "palm"

_HANDEDNESS_COLOR = {"Left": (120, 200, 255), "Right": (140, 255, 160)}


def _to_pixels(landmarks: np.ndarray, width: int, height: int) -> np.ndarray:
    """Normalised (N,3) -> integer pixel (N,2), clipped to the frame."""
    pts = np.empty((landmarks.shape[0], 2), dtype=np.int32)
    pts[:, 0] = np.clip(landmarks[:, 0] * width, 0, width - 1).astype(np.int32)
    pts[:, 1] = np.clip(landmarks[:, 1] * height, 0, height - 1).astype(np.int32)
    return pts


def draw_hands(
    image: np.ndarray,
    hands: Sequence[HandState],
    *,
    draw_connections: bool = True,
    draw_landmarks: bool = True,
    draw_handedness: bool = True,
) -> np.ndarray:
    """Draw hand skeletons onto `image` in place. Returns the same array."""
    h, w = image.shape[:2]
    for hand in hands:
        pts = _to_pixels(hand.landmarks, w, h)

        if draw_connections:
            for conn in HAND_CONNECTIONS:
                a, b = conn
                color = _FINGER_COLORS[_CONNECTION_GROUP.get(conn, "palm")]
                cv2.line(image, tuple(pts[a]), tuple(pts[b]), color, 2, cv2.LINE_AA)

        if draw_landmarks:
            for i, (x, y) in enumerate(pts):
                is_tip = i in (4, 8, 12, 16, 20)
                cv2.circle(image, (int(x), int(y)), 5 if is_tip else 3,
                           (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(image, (int(x), int(y)), 5 if is_tip else 3,
                           (30, 30, 30), 1, cv2.LINE_AA)

        if draw_handedness:
            wrist = pts[HandLandmarkIndex.WRIST]
            label = f"{hand.handedness} {hand.handedness_score:.2f}"
            color = _HANDEDNESS_COLOR.get(hand.handedness, (255, 255, 255))
            org = (int(wrist[0]) - 30, max(18, int(wrist[1]) + 24))
            cv2.putText(image, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                        (0, 0, 0), 3, cv2.LINE_AA)
            cv2.putText(image, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                        color, 1, cv2.LINE_AA)
    return image


def draw_text_block(
    image: np.ndarray,
    lines: Iterable[str],
    *,
    origin: tuple = (10, 10),
    line_height: int = 20,
    scale: float = 0.5,
    color: tuple = (230, 230, 230),
    bg: bool = True,
) -> np.ndarray:
    """Draw a small HUD panel of text with a dark backing plate."""
    lines = list(lines)
    if not lines:
        return image
    x, y = origin
    if bg:
        # Measure the real rendered width; a chars-times-constant estimate
        # under-sizes the plate and lets long stat lines spill off it.
        pad = 8
        widest = max(
            cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0]
            for s in lines
        )
        w = min(image.shape[1] - x, widest + pad * 2 + 8)
        h = min(image.shape[0] - y, line_height * len(lines) + pad * 2)
        overlay = image[y:y + h, x:x + w]
        if overlay.size:
            cv2.addWeighted(overlay, 0.35,
                            np.zeros_like(overlay), 0.65, 0, dst=overlay)
    for i, text in enumerate(lines):
        ty = y + 8 + line_height * (i + 1) - 4
        cv2.putText(image, text, (x + 8, ty), cv2.FONT_HERSHEY_SIMPLEX, scale,
                    (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(image, text, (x + 8, ty), cv2.FONT_HERSHEY_SIMPLEX, scale,
                    color, 1, cv2.LINE_AA)
    return image
