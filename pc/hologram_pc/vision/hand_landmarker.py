"""MediaPipe Hand Landmarker in LIVE_STREAM mode.

LIVE_STREAM is the asynchronous running mode: `detect_async` returns
immediately and MediaPipe invokes `result_callback` on its own worker thread
when inference finishes. That decouples our capture/render loop from
inference time, which is the whole point for a real-time control loop.

Two rules the Tasks API enforces, both handled here:
  * timestamps handed to detect_async must be strictly increasing
  * the callback runs on a MediaPipe thread, not ours

Verified against mediapipe 1.0.1. Note that 1.x removed the legacy
`mediapipe.python.solutions` package, so this is the only supported path.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Optional

import numpy as np

import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision

from .types import FrameStamps, HandState, TrackingFrame

log = logging.getLogger(__name__)


class LandmarkerError(RuntimeError):
    """Raised with an actionable message when the landmarker cannot start."""


class HandTracker:
    """Async wrapper around MediaPipe HandLandmarker.

    Thread-safety: `submit()` is called from the capture/render loop;
    `_on_result()` is called from a MediaPipe worker thread. They meet at
    `self._slot`, guarded by `self._lock`. As with the camera there is a
    single slot and no queue -- the latest hand state is the only one that
    matters, so a slow consumer drops results instead of accumulating them.
    """

    def __init__(self, cfg) -> None:
        self._cfg = cfg
        self._landmarker: Optional[mp_vision.HandLandmarker] = None
        self._lock = threading.Lock()
        self._slot: Optional[TrackingFrame] = None
        self._consumed_id = -1
        # timestamp_ms -> (frame_id, capture_ns, submit_ns); bounded so a
        # dropped/never-returned inference cannot leak memory.
        self._pending: "OrderedDict[int, tuple]" = OrderedDict()
        self._last_ts_ms = -1
        self._t0_ns = time.perf_counter_ns()
        self._submitted = 0
        self._completed = 0
        self.delegate_used = "cpu"

    # ---------------------------------------------------------------- open

    def open(self) -> None:
        cfg = self._cfg
        model_path = cfg.resolved_model_path()
        if not model_path.exists():
            raise LandmarkerError(
                f"MediaPipe model missing: {model_path}\n"
                "  Download it with:  python pc/scripts/download_model.py\n"
                "  Or manually from https://storage.googleapis.com/mediapipe-models/"
                "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
            )
        size = model_path.stat().st_size
        if size < 1_000_000:
            raise LandmarkerError(
                f"MediaPipe model at {model_path} is only {size} bytes -- the "
                "download was truncated. Delete it and re-run download_model.py."
            )

        requested = cfg.delegate.lower()
        order = {
            "auto": ["cpu"],   # see docstring below: GPU delegate is Linux/Android only
            "cpu": ["cpu"],
            "gpu": ["gpu", "cpu"],
        }.get(requested)
        if order is None:
            raise LandmarkerError(
                f"Unknown delegate {cfg.delegate!r}; expected auto, cpu or gpu."
            )

        last_error: Optional[Exception] = None
        for choice in order:
            try:
                self._landmarker = self._build(model_path, choice)
                self.delegate_used = choice
                log.info("HandLandmarker ready (delegate=%s, num_hands=%d)",
                         choice, cfg.num_hands)
                return
            except Exception as e:                     # noqa: BLE001 - report and fall back
                last_error = e
                log.warning("Delegate '%s' unavailable (%s); falling back.", choice, e)

        raise LandmarkerError(
            f"Could not create the HandLandmarker with any delegate in {order}. "
            f"Last error: {last_error}"
        )

    def _build(self, model_path, delegate: str) -> mp_vision.HandLandmarker:
        cfg = self._cfg
        delegate_enum = (
            mp_python.BaseOptions.Delegate.GPU if delegate == "gpu"
            else mp_python.BaseOptions.Delegate.CPU
        )
        options = mp_vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(
                model_asset_path=str(model_path),
                delegate=delegate_enum,
            ),
            running_mode=mp_vision.RunningMode.LIVE_STREAM,
            num_hands=cfg.num_hands,
            min_hand_detection_confidence=cfg.min_hand_detection_confidence,
            min_hand_presence_confidence=cfg.min_hand_presence_confidence,
            min_tracking_confidence=cfg.min_tracking_confidence,
            result_callback=self._on_result,
        )
        return mp_vision.HandLandmarker.create_from_options(options)

    # -------------------------------------------------------------- submit

    def submit(self, bgr: np.ndarray, frame_id: int, capture_ns: int) -> bool:
        """Hand a frame to MediaPipe. Returns False if the frame was skipped.

        Skipping happens only when the derived millisecond timestamp is not
        strictly greater than the previous one (i.e. two frames landed inside
        the same millisecond). Submitting those would make the Tasks API throw.
        """
        if self._landmarker is None:
            raise LandmarkerError("submit() called before open()")

        ts_ms = (capture_ns - self._t0_ns) // 1_000_000
        if ts_ms <= self._last_ts_ms:
            return False
        self._last_ts_ms = ts_ms

        rgb = np.ascontiguousarray(bgr[:, :, ::-1])   # BGR -> RGB without a copy of cvtColor's LUT path
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        submit_ns = time.perf_counter_ns()
        with self._lock:
            self._pending[ts_ms] = (frame_id, capture_ns, submit_ns, bgr.shape[1], bgr.shape[0])
            while len(self._pending) > 16:
                self._pending.popitem(last=False)
        self._submitted += 1
        self._landmarker.detect_async(image, ts_ms)
        return True

    # ------------------------------------------------------------ callback

    def _on_result(self, result, output_image, timestamp_ms: int) -> None:
        """Runs on a MediaPipe worker thread."""
        result_ns = time.perf_counter_ns()
        with self._lock:
            meta = self._pending.pop(timestamp_ms, None)
        if meta is None:
            # Result for a frame we already evicted; nothing useful to pair it to.
            return
        frame_id, capture_ns, submit_ns, width, height = meta

        hands = []
        for i, lm_list in enumerate(result.hand_landmarks):
            landmarks = np.asarray(
                [(lm.x, lm.y, lm.z) for lm in lm_list], dtype=np.float32
            )
            world = None
            if i < len(result.hand_world_landmarks):
                world = np.asarray(
                    [(lm.x, lm.y, lm.z) for lm in result.hand_world_landmarks[i]],
                    dtype=np.float32,
                )
            handed = result.handedness[i][0] if i < len(result.handedness) else None
            hands.append(
                HandState(
                    index=i,
                    handedness=handed.category_name if handed else "Unknown",
                    handedness_score=float(handed.score) if handed else 0.0,
                    landmarks=landmarks,
                    world_landmarks=world,
                )
            )

        tf = TrackingFrame(
            frame_id=frame_id,
            stamps=FrameStamps(
                capture_ns=capture_ns,
                mp_submit_ns=submit_ns,
                mp_result_ns=result_ns,
            ),
            hands=tuple(hands),
            frame_width=width,
            frame_height=height,
        )
        with self._lock:
            self._slot = tf
            self._completed += 1

    # ---------------------------------------------------------------- read

    def latest(self) -> tuple[Optional[TrackingFrame], bool]:
        """Return (tracking_frame, is_new). Latest-wins, never queued."""
        with self._lock:
            tf = self._slot
            if tf is None:
                return None, False
            is_new = tf.frame_id != self._consumed_id
            self._consumed_id = tf.frame_id
            return tf, is_new

    @property
    def in_flight(self) -> int:
        with self._lock:
            return len(self._pending)

    @property
    def submitted(self) -> int:
        return self._submitted

    @property
    def completed(self) -> int:
        return self._completed

    # --------------------------------------------------------------- close

    def close(self) -> None:
        if self._landmarker is not None:
            self._landmarker.close()
            self._landmarker = None

    def __enter__(self) -> "HandTracker":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()
