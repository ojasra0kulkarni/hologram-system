"""The wire protocol. Small, versioned, and stale-tolerant.

Design rules taken from the brief:

* Send what the client *needs*, not what the CV stack *has*. The gesture
  engine has already reduced 21 landmarks x 2 hands into a handful of deltas,
  so the hot path ships those. Raw landmarks are available but off by default
  and only for the PC development UI, never for the iPhone.
* Every message carries a monotonic timestamp so the receiver can discard a
  packet that arrived after a newer one.
* Deltas, not absolute pose. A lost packet costs a fraction of a degree.

Message types, PC -> client:

    hello          once on connect: config the client needs
    object_control the hot path, ~60 Hz
    hand_debug     landmarks for the dev UI, opt-in per connection
    jarvis_visual  Phase 19 audio-reactive envelope (interface only for now)
    stats          low-rate telemetry for the diagnostics panel

Client -> PC:

    ping           latency probe, echoed back as pong
    subscribe      choose which streams this connection wants
    set_object     switch the active hologram object
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence

PROTOCOL_VERSION = 1

# Wall-clock epoch captured once, paired with a monotonic origin. Lets us emit
# a stable millisecond timeline that never goes backwards, even if the system
# clock is adjusted mid-session.
_T0_MONO_NS = time.perf_counter_ns()
_T0_WALL_MS = time.time() * 1000.0


def now_ms() -> float:
    """Monotonic milliseconds on a wall-clock-anchored timeline."""
    return _T0_WALL_MS + (time.perf_counter_ns() - _T0_MONO_NS) / 1e6


def stamp_from_ns(capture_ns: int) -> float:
    """Convert a capture perf_counter_ns stamp onto the same timeline."""
    return _T0_WALL_MS + (capture_ns - _T0_MONO_NS) / 1e6


def _r(v: float, n: int = 4) -> float:
    """Round for the wire.

    Full float64 repr costs ~17 bytes per number and the client cannot use
    the precision -- 4 decimals on a normalised delta is far below one pixel.
    Across 2 hands x 21 landmarks x 3 axes this is the difference between a
    ~2.5 KB and a ~1 KB frame.
    """
    return round(float(v), n)


@dataclass
class ObjectControl:
    """The hot-path message. Kept deliberately small."""

    timestamp: float
    frame_id: int
    interaction: str
    rotation_delta: Sequence[float] = (0.0, 0.0, 0.0)
    scale_delta: float = 0.0
    position_delta: Sequence[float] = (0.0, 0.0, 0.0)
    confidence: float = 0.0
    gesture: str = "none"
    pinch: float = 1.0
    hands: int = 0
    target: Optional[str] = None

    def to_wire(self) -> Dict[str, Any]:
        msg: Dict[str, Any] = {
            "t": "oc",                       # short key: this is the 60 Hz path
            "ts": _r(self.timestamp, 1),
            "id": self.frame_id,
            "ia": self.interaction,
            "g": self.gesture,
            "n": self.hands,
        }
        # Omit zero fields entirely; the client defaults them. On an idle
        # frame this halves the message.
        if any(self.rotation_delta):
            msg["r"] = [_r(v, 5) for v in self.rotation_delta]
        if self.scale_delta:
            msg["s"] = _r(self.scale_delta, 5)
        if any(self.position_delta):
            msg["p"] = [_r(v, 5) for v in self.position_delta]
        if self.confidence:
            msg["c"] = _r(self.confidence, 2)
        if self.pinch != 1.0:
            msg["pn"] = _r(self.pinch, 3)
        if self.target:
            msg["tg"] = self.target
        return msg


@dataclass
class HandDebug:
    """Landmarks for the PC development UI only.

    This is roughly 20x the size of an ObjectControl message, which is exactly
    why the iPhone never subscribes to it.
    """

    timestamp: float
    frame_id: int
    width: int
    height: int
    hands: List[Dict[str, Any]] = field(default_factory=list)

    def to_wire(self) -> Dict[str, Any]:
        return {
            "t": "hd",
            "ts": _r(self.timestamp, 1),
            "id": self.frame_id,
            "w": self.width,
            "h": self.height,
            "hands": self.hands,
        }


@dataclass
class JarvisVisual:
    """Phase 19 interface. Compact audio envelope, never raw audio.

    Defined now so the client can render against it and the contract is
    settled; the PC-side audio tap is not implemented in this version.
    """

    timestamp: float
    amplitude: float = 0.0          # 0-1 instantaneous
    energy: float = 0.0             # 0-1 smoothed
    speaking: bool = False
    bands: Sequence[float] = ()     # coarse FFT bands, 0-1 each

    def to_wire(self) -> Dict[str, Any]:
        return {
            "t": "jv",
            "ts": _r(self.timestamp, 1),
            "a": _r(self.amplitude, 3),
            "e": _r(self.energy, 3),
            "sp": self.speaking,
            "b": [_r(v, 3) for v in self.bands],
        }


def hello(object_id: str, objects: Sequence[Dict[str, Any]],
          stale_ms: int, send_hz: float) -> Dict[str, Any]:
    return {
        "t": "hello",
        "v": PROTOCOL_VERSION,
        "ts": _r(now_ms(), 1),
        "object": object_id,
        "objects": list(objects),
        "staleMs": stale_ms,
        "sendHz": send_hz,
    }


def stats(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"t": "stats", "ts": _r(now_ms(), 1), **payload}


def pong(client_ts: Any) -> Dict[str, Any]:
    """Echo the client's stamp so it can compute RTT without a shared clock."""
    return {"t": "pong", "ts": _r(now_ms(), 1), "cts": client_ts}


def encode(msg: Dict[str, Any]) -> str:
    # separators drop the spaces json.dumps adds by default -- a few percent
    # off every frame for free.
    return json.dumps(msg, separators=(",", ":"))


def hand_to_wire(hand, include_world: bool = False) -> Dict[str, Any]:
    """Serialise one HandState for the debug stream."""
    out: Dict[str, Any] = {
        "h": hand.handedness,
        "sc": _r(hand.handedness_score, 2),
        # Flat array, not [{x,y,z}...]: same numbers, ~40 % fewer bytes.
        "lm": [_r(v, 4) for v in hand.landmarks[:, :3].ravel().tolist()],
    }
    if include_world and hand.world_landmarks is not None:
        out["wl"] = [_r(v, 4) for v in hand.world_landmarks.ravel().tolist()]
    return out
