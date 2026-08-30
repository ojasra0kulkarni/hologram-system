"""The real-time pipeline: camera -> landmarks -> gestures -> commands.

Runs on its own thread, deliberately **not** on the asyncio event loop. The
control loop must not be at the mercy of whatever else the loop is doing
(serving a file, accepting a socket), and Phase 1 measured what happens when
an unrelated subsystem gets into the loop: cv2.waitKey added ~7 ms of pickup
delay just by being called too often.

The server thread reads finished state out of single overwritten slots. As
everywhere else in this project, latest wins and nothing queues.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from .config import Config
from .diagnostics.metrics import PipelineMetrics
from .interaction.engine import InteractionEngine
from .interaction.types import InteractionFrame, InteractionKind
from .vision.camera import CameraError, CameraSource
from .vision.hand_landmarker import HandTracker, LandmarkerError
from .vision.types import TrackingFrame

log = logging.getLogger(__name__)


@dataclass
class PipelineStatus:
    running: bool = False
    error: Optional[str] = None
    camera_fps: float = 0.0
    inference_fps: float = 0.0
    cv_latency_ms: float = 0.0
    capture_to_hands_ms: float = 0.0
    dropped: int = 0
    brightness: float = 0.0
    low_light: bool = False
    camera_starved: bool = False
    hands: int = 0
    delegate: str = "cpu"
    width: int = 0
    height: int = 0


class Pipeline:
    """Owns the camera, the tracker and the interaction engine."""

    def __init__(self, cfg: Config) -> None:
        self._cfg = cfg
        self._camera = CameraSource(cfg.camera)
        self._tracker = HandTracker(cfg.mediapipe)
        self._engine = InteractionEngine(cfg.gesture)
        self._metrics = PipelineMetrics.create(cfg.diagnostics.latency_window)

        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

        self._interaction: Optional[InteractionFrame] = None
        self._interaction_seq = 0
        self._tracking: Optional[TrackingFrame] = None
        self._frame_bgr: Optional[np.ndarray] = None
        self._error: Optional[str] = None
        self._started = False

    # --------------------------------------------------------------- start

    def start(self) -> None:
        self._tracker.open()                     # raises LandmarkerError
        info = self._camera.open()               # raises CameraError
        self._camera.start()
        if info.height:
            self._engine.set_aspect(info.width / info.height)
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="pipeline", daemon=True)
        self._thread.start()
        self._started = True
        log.info("Pipeline running (%dx%d, delegate=%s)",
                 info.width, info.height, self._tracker.delegate_used)

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.perf_counter()

            if self._camera.fatal_error:
                with self._lock:
                    self._error = self._camera.fatal_error
                return

            frame, is_new = self._camera.latest()
            if frame is None:
                time.sleep(0.002)
                continue

            if is_new:
                self._metrics.capture_fps.tick()
                self._tracker.submit(frame.image, frame.seq, frame.capture_ns)
                with self._lock:
                    self._frame_bgr = frame.image

            tracking, tracking_is_new = self._tracker.latest()
            if tracking_is_new and tracking is not None:
                self._metrics.inference_fps.tick()
                self._metrics.cv_latency_ms.add(tracking.stamps.inference_ms)
                self._metrics.capture_to_result_ms.add(
                    tracking.stamps.capture_to_result_ms)
                interaction = self._engine.process(tracking)
                with self._lock:
                    self._tracking = tracking
                    self._interaction = interaction
                    self._interaction_seq += 1

            self._metrics.loop_fps.tick()
            self._metrics.loop_ms.add((time.perf_counter() - t0) * 1000.0)

            if not is_new and not tracking_is_new:
                # Nothing to do; yield rather than spin a core at 100 %.
                time.sleep(0.001)

    # ---------------------------------------------------------------- read

    def latest_interaction(self) -> Tuple[Optional[InteractionFrame], int]:
        """Returns (frame, sequence). Compare sequence to detect newness."""
        with self._lock:
            return self._interaction, self._interaction_seq

    def latest_tracking(self) -> Optional[TrackingFrame]:
        with self._lock:
            return self._tracking

    def latest_frame_bgr(self) -> Optional[np.ndarray]:
        with self._lock:
            return self._frame_bgr

    def status(self) -> PipelineStatus:
        m = self._metrics
        info = self._camera.info
        with self._lock:
            tracking = self._tracking
            err = self._error
        return PipelineStatus(
            running=self._started and err is None,
            error=err,
            camera_fps=round(m.capture_fps.rate, 1),
            inference_fps=round(m.inference_fps.rate, 1),
            cv_latency_ms=round(m.cv_latency_ms.mean, 1),
            capture_to_hands_ms=round(m.capture_to_result_ms.mean, 1),
            dropped=self._camera.dropped_frames,
            brightness=round(self._camera.brightness, 1),
            low_light=self._camera.is_low_light,
            # A camera delivering far below the rate it negotiated almost
            # always means something else has the device open. Windows lets a
            # second process attach to a UVC webcam and then both get starved,
            # which is confusing to diagnose from the symptoms alone.
            camera_starved=(
                self._started
                and m.capture_fps.rate > 0
                and m.capture_fps.rate < self._cfg.camera.fps * 0.6
            ),
            hands=tracking.num_hands if tracking else 0,
            delegate=self._tracker.delegate_used,
            width=info.width if info else 0,
            height=info.height if info else 0,
        )

    # --------------------------------------------------------------- close

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._camera.close()
        self._tracker.close()
        self._started = False
