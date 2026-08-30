"""Smoothing that does not cost latency.

The brief is explicit: no large moving-average window, because a window of N
frames delays the signal by roughly N/2 frames. At 30 fps a 10-frame average
would add ~165 ms -- more than ten times the entire inference budget.

The One Euro filter is used instead. It is an adaptive low-pass whose cutoff
frequency rises with the signal's speed:

  * hand nearly still -> low cutoff -> jitter is removed
  * hand moving fast  -> high cutoff -> almost no lag

That is exactly the trade a direct-manipulation interface wants: precision
when placing, responsiveness when moving. A fixed EMA cannot do both, since
any alpha low enough to kill jitter also smears fast motion.

Reference: Casiez, Roussel & Vogel, "1 Euro Filter: A Simple Speed-based
Low-pass Filter for Noisy Input in Interactive Systems", CHI 2012.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np


def _alpha(cutoff_hz: float, dt: float) -> float:
    """Low-pass coefficient for a given cutoff and timestep."""
    tau = 1.0 / (2.0 * math.pi * max(1e-6, cutoff_hz))
    return 1.0 / (1.0 + tau / max(1e-6, dt))


class OneEuroFilter:
    """Adaptive low-pass over a fixed-shape numpy array.

    min_cutoff  lower  -> more smoothing when the hand is still
    beta        higher -> less smoothing when the hand moves fast
    """

    __slots__ = ("_min_cutoff", "_beta", "_d_cutoff",
                 "_x_prev", "_dx_prev", "_t_prev")

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.03,
                 d_cutoff: float = 1.0) -> None:
        self._min_cutoff = float(min_cutoff)
        self._beta = float(beta)
        self._d_cutoff = float(d_cutoff)
        self._x_prev: Optional[np.ndarray] = None
        self._dx_prev: Optional[np.ndarray] = None
        self._t_prev: float = 0.0

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = None
        self._t_prev = 0.0

    @property
    def initialised(self) -> bool:
        return self._x_prev is not None

    @property
    def velocity(self) -> Optional[np.ndarray]:
        """Smoothed derivative, in input-units per second."""
        return self._dx_prev

    def __call__(self, x: np.ndarray, t: float) -> np.ndarray:
        """Filter sample `x` taken at monotonic time `t` (seconds)."""
        x = np.asarray(x, dtype=np.float64)
        if self._x_prev is None:
            self._x_prev = x.copy()
            self._dx_prev = np.zeros_like(x)
            self._t_prev = t
            return x.copy()

        dt = t - self._t_prev
        if dt <= 0.0:
            # Duplicate or out-of-order sample: hold, do not divide by zero.
            return self._x_prev.copy()
        self._t_prev = t

        dx = (x - self._x_prev) / dt
        a_d = _alpha(self._d_cutoff, dt)
        self._dx_prev = a_d * dx + (1.0 - a_d) * self._dx_prev

        # Speed-dependent cutoff: the whole point of the filter.
        speed = np.abs(self._dx_prev)
        cutoff = self._min_cutoff + self._beta * speed
        # alpha is elementwise here, so each axis adapts independently.
        tau = 1.0 / (2.0 * np.pi * np.maximum(1e-6, cutoff))
        a = 1.0 / (1.0 + tau / dt)

        self._x_prev = a * x + (1.0 - a) * self._x_prev
        return self._x_prev.copy()


class ScalarOneEuro:
    """One Euro over a single float. Same maths, no array overhead."""

    __slots__ = ("_min_cutoff", "_beta", "_d_cutoff",
                 "_x_prev", "_dx_prev", "_t_prev")

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.03,
                 d_cutoff: float = 1.0) -> None:
        self._min_cutoff = float(min_cutoff)
        self._beta = float(beta)
        self._d_cutoff = float(d_cutoff)
        self._x_prev: Optional[float] = None
        self._dx_prev: float = 0.0
        self._t_prev: float = 0.0

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0

    def __call__(self, x: float, t: float) -> float:
        if self._x_prev is None:
            self._x_prev = float(x)
            self._t_prev = t
            return float(x)
        dt = t - self._t_prev
        if dt <= 0.0:
            return self._x_prev
        self._t_prev = t
        dx = (x - self._x_prev) / dt
        a_d = _alpha(self._d_cutoff, dt)
        self._dx_prev = a_d * dx + (1.0 - a_d) * self._dx_prev
        cutoff = self._min_cutoff + self._beta * abs(self._dx_prev)
        a = _alpha(cutoff, dt)
        self._x_prev = a * x + (1.0 - a) * self._x_prev
        return self._x_prev


class Hysteresis:
    """Schmitt trigger for threshold-based gestures.

    A single threshold makes a gesture chatter on/off when the measurement
    sits near it -- a pinch flickering at 30 Hz is far worse than one that
    engages 20 ms late. Engaging and releasing at different levels removes
    that entirely.
    """

    __slots__ = ("_on_below", "_off_above", "_state")

    def __init__(self, on_below: float, off_above: float) -> None:
        if off_above <= on_below:
            raise ValueError(
                f"off_above ({off_above}) must exceed on_below ({on_below}); "
                "otherwise there is no hysteresis band."
            )
        self._on_below = on_below
        self._off_above = off_above
        self._state = False

    def update(self, value: float) -> bool:
        if self._state:
            if value > self._off_above:
                self._state = False
        else:
            if value < self._on_below:
                self._state = True
        return self._state

    @property
    def state(self) -> bool:
        return self._state

    def reset(self) -> None:
        self._state = False
