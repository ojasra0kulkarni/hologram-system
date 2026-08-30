"""Configuration loading.

Layering, lowest precedence first:
    1. pc/config/default.json   (checked in, sane defaults)
    2. pc/config/local.json     (gitignored, per-machine overrides)
    3. explicit overrides passed by the caller / CLI flags

Nothing in this project reads a magic number out of source. Sections that
belong to later phases live in the JSON but are exposed via `Config.section()`
until they earn a typed dataclass.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger(__name__)

# pc/hologram_pc/config.py -> pc/ -> repo root
PC_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PC_DIR.parent
CONFIG_DIR = PC_DIR / "config"
DEFAULT_CONFIG = CONFIG_DIR / "default.json"
LOCAL_CONFIG = CONFIG_DIR / "local.json"


class ConfigError(RuntimeError):
    pass


@dataclass
class CameraConfig:
    index: int = 0
    backend: str = "dshow"          # dshow | msmf | any
    width: int = 640
    height: int = 480
    fps: int = 30
    fourcc: str = "MJPG"            # "" disables the fourcc request
    buffer_size: int = 1
    flip_horizontal: bool = True    # mirror, so moving right moves right
    autofocus: bool = False         # hunting autofocus adds latency spikes
    warmup_frames: int = 5
    open_timeout_s: float = 5.0
    # Auto-exposure lengthens integration time in dim rooms and the UVC driver
    # pays for it by quartering the frame rate (measured: 30 -> 7.5 fps).
    # Locking exposure is the single biggest latency win in the capture stage.
    auto_exposure: bool = False
    exposure: float = -5.0          # log2 seconds; -5 == 1/32 s
    low_light_warn_level: float = 12.0   # mean 0-255 below which we warn


@dataclass
class MediaPipeConfig:
    model_path: str = "models/hand_landmarker.task"
    num_hands: int = 2
    min_hand_detection_confidence: float = 0.5
    min_hand_presence_confidence: float = 0.5
    min_tracking_confidence: float = 0.5
    delegate: str = "auto"          # auto | cpu | gpu
    running_mode: str = "live_stream"

    def resolved_model_path(self) -> Path:
        p = Path(self.model_path)
        return p if p.is_absolute() else (REPO_ROOT / p)


@dataclass
class DiagnosticsConfig:
    fps_window: int = 60
    latency_window: int = 120
    stats_hz: float = 5.0
    log_level: str = "INFO"


@dataclass
class DebugConfig:
    draw_landmarks: bool = True
    draw_connections: bool = True
    draw_handedness: bool = True
    draw_stats: bool = True
    performance_mode: bool = False


@dataclass
class GestureConfig:
    # Schmitt-trigger band for the pinch, as a multiple of palm length.
    # Engaging lower than it releases stops the gesture chattering when the
    # measurement sits on the threshold.
    pinch_on_ratio: float = 0.45
    pinch_off_ratio: float = 0.60
    pinch_open_ratio: float = 1.60   # ratio treated as "fully open" for the 0-1 readout
    # One Euro filter tuning. Higher beta = less lag when moving fast.
    position_min_cutoff: float = 1.2
    position_beta: float = 0.03
    pinch_min_cutoff: float = 1.5
    pinch_beta: float = 0.02
    track_timeout_s: float = 0.35    # forget filter state after this gap
    # Fraction of the frame that maps to the full interaction range.
    active_region: tuple = (0.15, 0.85, 0.15, 0.85)
    rotate_gain: float = 3.2         # kept for objects that bind rotation
    rotate_deadzone: float = 0.004
    max_rotation_step: float = 0.35  # radians per frame, anti-teleport clamp
    # Grab-and-move: hand travel in interaction space -> object travel.
    translate_gain: float = 2.2
    translate_deadzone: float = 0.004
    max_translate_step: float = 0.25
    # One-hand thumb-index spread -> scale.
    spread_gain: float = 1.4         # applied to log(spread ratio)
    spread_deadzone: float = 0.012   # larger than the two-hand one: finger
                                     # spread is noisier than hand separation
    scale_min_confidence: float = 0.5
    scale_cooldown_s: float = 0.45   # ignore spread just after releasing a grab
    scale_gain: float = 1.0          # applied to log(span ratio)
    scale_deadzone: float = 0.006
    max_scale_step: float = 0.12
    min_scale_span: float = 0.05     # guard log() against a collapsing span
    pause_hold_frames: int = 3       # frames of fist before pausing
    resume_hold_frames: int = 4      # frames of open palm before resuming


@dataclass
class NetworkConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    send_hz: float = 60.0
    idle_send_hz: float = 10.0       # heartbeat rate when nothing is happening
    stale_packet_ms: int = 120       # client discards commands older than this
    ping_interval_s: float = 5.0
    client_dist: str = "client/dist"

    def resolved_client_dist(self) -> Path:
        p = Path(self.client_dist)
        return p if p.is_absolute() else (REPO_ROOT / p)


@dataclass
class Config:
    camera: CameraConfig
    mediapipe: MediaPipeConfig
    diagnostics: DiagnosticsConfig
    debug: DebugConfig
    gesture: GestureConfig
    network: NetworkConfig
    raw: Dict[str, Any]

    def section(self, name: str) -> Dict[str, Any]:
        """Untyped access for config belonging to not-yet-built phases."""
        return self.raw.get(name, {})


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _build(cls, data: Dict[str, Any]):
    """Instantiate a config dataclass, ignoring unknown keys but warning."""
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        log.warning("%s: ignoring unknown config keys: %s", cls.__name__, sorted(unknown))
    return cls(**{k: v for k, v in data.items() if k in known})


def load_config(overrides: Optional[Dict[str, Any]] = None) -> Config:
    if not DEFAULT_CONFIG.exists():
        raise ConfigError(f"Missing default config: {DEFAULT_CONFIG}")
    try:
        raw = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{DEFAULT_CONFIG} is not valid JSON: {e}") from e

    if LOCAL_CONFIG.exists():
        try:
            raw = _deep_merge(raw, json.loads(LOCAL_CONFIG.read_text(encoding="utf-8")))
            log.info("Applied local config overrides from %s", LOCAL_CONFIG)
        except json.JSONDecodeError as e:
            raise ConfigError(f"{LOCAL_CONFIG} is not valid JSON: {e}") from e

    if overrides:
        raw = _deep_merge(raw, overrides)

    gesture = _build(GestureConfig, raw.get("gesture", {}))
    # JSON has no tuples; normalise so downstream unpacking is safe.
    gesture.active_region = tuple(gesture.active_region)  # type: ignore[assignment]
    if len(gesture.active_region) != 4:
        raise ConfigError(
            "gesture.active_region must have exactly 4 values "
            f"[x_min, x_max, y_min, y_max], got {gesture.active_region!r}"
        )

    return Config(
        camera=_build(CameraConfig, raw.get("camera", {})),
        mediapipe=_build(MediaPipeConfig, raw.get("mediapipe", {})),
        diagnostics=_build(DiagnosticsConfig, raw.get("diagnostics", {})),
        debug=_build(DebugConfig, raw.get("debug", {})),
        gesture=gesture,
        network=_build(NetworkConfig, raw.get("network", {})),
        raw=raw,
    )
