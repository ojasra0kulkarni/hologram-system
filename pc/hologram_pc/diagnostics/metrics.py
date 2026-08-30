"""Lightweight latency and rate telemetry.

Spec section 17: "Measure latency instead of guessing." Every stage stamps
a monotonic nanosecond time and the deltas land here.

Deliberately allocation-light: fixed-size deques, no pandas, no per-sample
objects. These are updated inside the real-time loop, so they must cost
approximately nothing.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional


class RollingStat:
    """Fixed-window mean/min/max/percentile over a stream of floats."""

    __slots__ = ("_buf", "_name")

    def __init__(self, window: int = 120, name: str = "") -> None:
        self._buf: Deque[float] = deque(maxlen=max(1, window))
        self._name = name

    def add(self, value: float) -> None:
        self._buf.append(value)

    def __len__(self) -> int:
        return len(self._buf)

    @property
    def mean(self) -> float:
        return sum(self._buf) / len(self._buf) if self._buf else 0.0

    @property
    def last(self) -> float:
        return self._buf[-1] if self._buf else 0.0

    @property
    def min(self) -> float:
        return min(self._buf) if self._buf else 0.0

    @property
    def max(self) -> float:
        return max(self._buf) if self._buf else 0.0

    def percentile(self, p: float) -> float:
        """p in [0,100]. Nearest-rank; the window is small so sorting is cheap."""
        if not self._buf:
            return 0.0
        ordered = sorted(self._buf)
        k = min(len(ordered) - 1, max(0, int(round((p / 100.0) * len(ordered) + 0.5)) - 1))
        return ordered[k]

    def summary(self) -> str:
        if not self._buf:
            return f"{self._name}: --"
        return (f"{self._name}: {self.mean:5.1f} avg  "
                f"{self.percentile(95):5.1f} p95  {self.max:5.1f} max")


class RateCounter:
    """Events per second over a sliding time window."""

    __slots__ = ("_stamps", "_window_s")

    def __init__(self, window_s: float = 2.0) -> None:
        self._stamps: Deque[float] = deque()
        self._window_s = window_s

    def tick(self, now: Optional[float] = None) -> None:
        t = now if now is not None else time.perf_counter()
        self._stamps.append(t)
        cutoff = t - self._window_s
        while self._stamps and self._stamps[0] < cutoff:
            self._stamps.popleft()

    @property
    def rate(self) -> float:
        if len(self._stamps) < 2:
            return 0.0
        span = self._stamps[-1] - self._stamps[0]
        return (len(self._stamps) - 1) / span if span > 0 else 0.0


@dataclass
class PipelineMetrics:
    """All Phase 1 telemetry in one place.

    Stage names match the spec's telemetry list so later phases can extend it
    (gesture, websocket send/recv, render) without renaming anything.
    """

    capture_fps: RateCounter
    inference_fps: RateCounter
    loop_fps: RateCounter
    cv_latency_ms: RollingStat        # detect_async -> result_callback
    capture_to_result_ms: RollingStat  # camera grab -> hand state available
    loop_ms: RollingStat               # our own per-iteration cost

    @classmethod
    def create(cls, window: int = 120) -> "PipelineMetrics":
        return cls(
            capture_fps=RateCounter(),
            inference_fps=RateCounter(),
            loop_fps=RateCounter(),
            cv_latency_ms=RollingStat(window, "cv"),
            capture_to_result_ms=RollingStat(window, "e2e"),
            loop_ms=RollingStat(window, "loop"),
        )
