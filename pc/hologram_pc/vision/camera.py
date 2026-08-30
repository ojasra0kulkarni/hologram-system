"""Low-latency webcam capture.

Design rule from the spec: "prefer dropping stale frames over building a
queue of old frames". This module enforces that structurally rather than by
convention -- a dedicated grab thread reads the camera as fast as the device
delivers, and overwrites a *single* slot. There is no queue, so a backlog of
stale frames is not merely discouraged, it is unrepresentable.

Consumers poll `latest()`. If the consumer is slower than the camera, frames
are silently dropped and the consumer always sees the newest one.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np

log = logging.getLogger(__name__)

_BACKENDS = {
    "dshow": cv2.CAP_DSHOW,   # DirectShow: opens ~1s faster than MSMF on Windows
    "msmf": cv2.CAP_MSMF,
    "any": cv2.CAP_ANY,
}


class CameraError(RuntimeError):
    """Raised with an actionable message when the camera cannot be used."""


@dataclass(frozen=True)
class Frame:
    """A captured frame plus the monotonic instant it became available."""

    seq: int
    image: np.ndarray      # BGR, HxWx3 uint8
    capture_ns: int


@dataclass
class CameraInfo:
    index: int
    backend: str
    width: int
    height: int
    fps: float
    fourcc: str


class CameraSource:
    """Threaded latest-frame-wins camera reader."""

    def __init__(self, cfg) -> None:
        self._cfg = cfg
        self._cap: Optional[cv2.VideoCapture] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._slot: Optional[Frame] = None
        self._seq = 0
        self._dropped = 0
        self._consumed_seq = -1
        self._read_failures = 0
        self._fatal: Optional[str] = None
        self._brightness = 0.0
        self._seq_since_bright = 0
        self.info: Optional[CameraInfo] = None

    # ---------------------------------------------------------------- open

    def open(self) -> CameraInfo:
        cfg = self._cfg
        backend_id = _BACKENDS.get(cfg.backend.lower())
        if backend_id is None:
            raise CameraError(
                f"Unknown camera backend {cfg.backend!r}. "
                f"Expected one of: {', '.join(sorted(_BACKENDS))}"
            )

        log.info("Opening camera index=%s backend=%s", cfg.index, cfg.backend)
        cap = cv2.VideoCapture(cfg.index, backend_id)
        if not cap.isOpened():
            cap.release()
            raise CameraError(
                f"Camera unavailable: could not open index {cfg.index} using the "
                f"'{cfg.backend}' backend.\n"
                "  - Check Settings > Privacy & security > Camera is enabled for desktop apps.\n"
                "  - Close any other app holding the webcam (Teams, Zoom, Camera).\n"
                "  - Run 'python pc/scripts/check_env.py' to list working camera indices."
            )

        # Request format *before* the first read; some UVC drivers latch on open.
        if cfg.fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*cfg.fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
        cap.set(cv2.CAP_PROP_FPS, cfg.fps)
        # Ask the driver for the shallowest possible internal buffer. Not all
        # backends honour it, which is exactly why the grab thread exists.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, cfg.buffer_size)
        if not cfg.autofocus:
            # Autofocus hunting causes periodic multi-frame latency spikes.
            cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
        if not cfg.auto_exposure:
            # 0.25 is the DirectShow magic value for "manual exposure".
            # Measured on the reference machine: auto = 7.5 fps, manual = 30 fps,
            # at identical image brightness. See docs/latency.md.
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
            cap.set(cv2.CAP_PROP_EXPOSURE, cfg.exposure)

        deadline = time.perf_counter() + cfg.open_timeout_s
        ok, probe = cap.read()
        while not ok and time.perf_counter() < deadline:
            time.sleep(0.05)
            ok, probe = cap.read()
        if not ok or probe is None:
            cap.release()
            raise CameraError(
                f"Camera at index {cfg.index} opened but delivered no frames within "
                f"{cfg.open_timeout_s:.0f}s. The device may be claimed by another "
                "process, or be a disconnected virtual camera."
            )

        for _ in range(max(0, cfg.warmup_frames)):
            cap.read()  # let auto-exposure settle before we report FPS

        fcc = int(cap.get(cv2.CAP_PROP_FOURCC))
        self._cap = cap
        self.info = CameraInfo(
            index=cfg.index,
            backend=cfg.backend,
            width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            fps=float(cap.get(cv2.CAP_PROP_FPS)),
            fourcc="".join(chr((fcc >> (8 * i)) & 0xFF) for i in range(4)).strip("\x00 "),
        )
        log.info(
            "Camera ready: %dx%d @%.1ffps fourcc=%s",
            self.info.width, self.info.height, self.info.fps, self.info.fourcc or "?",
        )
        if (self.info.width, self.info.height) != (cfg.width, cfg.height):
            log.warning(
                "Camera negotiated %dx%d instead of the requested %dx%d",
                self.info.width, self.info.height, cfg.width, cfg.height,
            )
        if cfg.fourcc and self.info.fourcc and self.info.fourcc != cfg.fourcc:
            # Harmless -- many UVC webcams expose only one pixel format. Worth
            # saying out loud so nobody chases a phantom MJPG speedup.
            log.info(
                "Camera ignored the %s request and is delivering %s; this device "
                "likely supports only one pixel format.", cfg.fourcc, self.info.fourcc,
            )
        return self.info

    # --------------------------------------------------------------- start

    def start(self) -> None:
        if self._cap is None:
            raise CameraError("start() called before open()")
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="camera-grab", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        cap = self._cap
        assert cap is not None
        flip = self._cfg.flip_horizontal
        while not self._stop.is_set():
            ok, img = cap.read()
            ts = time.perf_counter_ns()
            if not ok or img is None:
                self._read_failures += 1
                if self._read_failures >= 30:
                    self._fatal = (
                        "Camera stopped delivering frames (30 consecutive read "
                        "failures). It was probably unplugged or claimed by another app."
                    )
                    log.error("%s", self._fatal)
                    return
                time.sleep(0.01)
                continue
            self._read_failures = 0
            if flip:
                # Mirror so the operator's right hand appears on the right.
                img = cv2.flip(img, 1)
            self._seq_since_bright += 1
            if self._seq_since_bright >= 15:
                # Subsampled so the brightness probe costs ~1/64 of a full mean.
                self._seq_since_bright = 0
                self._brightness = float(img[::8, ::8].mean())
            with self._lock:
                if self._slot is not None and self._slot.seq > self._consumed_seq:
                    self._dropped += 1     # overwriting a frame nobody consumed
                self._seq += 1
                self._slot = Frame(seq=self._seq, image=img, capture_ns=ts)

    # ---------------------------------------------------------------- read

    def latest(self) -> Tuple[Optional[Frame], bool]:
        """Return (frame, is_new). Never blocks, never returns a stale queue."""
        with self._lock:
            frame = self._slot
            if frame is None:
                return None, False
            is_new = frame.seq != self._consumed_seq
            self._consumed_seq = frame.seq
            return frame, is_new

    @property
    def dropped_frames(self) -> int:
        return self._dropped

    @property
    def captured_frames(self) -> int:
        return self._seq

    @property
    def fatal_error(self) -> Optional[str]:
        return self._fatal

    @property
    def brightness(self) -> float:
        """Mean pixel value, 0-255, sampled every 15th frame."""
        return self._brightness

    @property
    def is_low_light(self) -> bool:
        return 0.0 < self._brightness < self._cfg.low_light_warn_level

    # --------------------------------------------------------------- close

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def __enter__(self) -> "CameraSource":
        self.open()
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()
