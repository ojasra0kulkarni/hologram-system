"""The coordinate chain: Camera -> Interaction -> Object -> Render.

    Camera space       normalised image coords from MediaPipe.
                       x,y in [0,1], origin top-left, y DOWN.
                       Already mirrored if camera.flip_horizontal is on.

    Interaction space   centred, y UP, aspect-corrected, x,y in [-1,1].
                        Only a configurable sub-rectangle of the camera frame
                        maps to that range, so the operator never has to reach
                        the very edge of the frame to reach the edge of the
                        interaction volume.

    Object space        deltas after gain, ready to apply to a scene object.

    Render space        lives on the client. The PC never computes it.

The layers exist because the physical pyramid will eventually be calibrated
against the camera. When that happens only `CameraToInteraction` changes;
gesture classification and object control are untouched. Coupling MediaPipe's
image coordinates straight to Three.js would have made that a rewrite.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np


@dataclass(frozen=True)
class ActiveRegion:
    """The sub-rectangle of the camera frame that maps to [-1,1].

    Defaults to the middle 70 % of the frame. Hands are tracked poorly at the
    extreme edges anyway, so mapping the full frame would spend interaction
    range on the region where the data is worst.
    """

    x_min: float = 0.15
    x_max: float = 0.85
    y_min: float = 0.15
    y_max: float = 0.85

    def validate(self) -> None:
        if not (0.0 <= self.x_min < self.x_max <= 1.0):
            raise ValueError(f"bad x range: {self.x_min}..{self.x_max}")
        if not (0.0 <= self.y_min < self.y_max <= 1.0):
            raise ValueError(f"bad y range: {self.y_min}..{self.y_max}")


class CameraToInteraction:
    """Maps camera space to interaction space.

    This is the single place where image conventions are converted, and the
    only class that will need to change when the physical pyramid is
    calibrated against the camera.
    """

    def __init__(self, region: ActiveRegion, aspect: float = 1.0,
                 invert_y: bool = True) -> None:
        region.validate()
        self._r = region
        self._aspect = max(1e-6, aspect)
        self._invert_y = invert_y

    def set_aspect(self, aspect: float) -> None:
        self._aspect = max(1e-6, aspect)

    def point(self, p) -> Tuple[float, float, float]:
        """Map one camera-space point to interaction space."""
        r = self._r
        x = (float(p[0]) - r.x_min) / (r.x_max - r.x_min)
        y = (float(p[1]) - r.y_min) / (r.y_max - r.y_min)
        x = x * 2.0 - 1.0
        y = y * 2.0 - 1.0
        if self._invert_y:
            y = -y                      # image y is down, interaction y is up
        x *= self._aspect               # keep circles circular
        z = float(p[2]) if len(p) > 2 else 0.0
        return (x, y, z)

    def delta(self, d) -> Tuple[float, float, float]:
        """Map a camera-space *displacement*. No origin shift, only scale."""
        r = self._r
        dx = float(d[0]) / (r.x_max - r.x_min) * 2.0 * self._aspect
        dy = float(d[1]) / (r.y_max - r.y_min) * 2.0
        if self._invert_y:
            dy = -dy
        dz = float(d[2]) if len(d) > 2 else 0.0
        return (dx, dy, dz)


def apply_deadzone(value: float, deadzone: float) -> float:
    """Zero out sub-threshold motion, then rescale so there is no step.

    A naive deadzone (`if abs(v) < dz: return 0`) makes the object jump by
    `dz` the instant it engages. Rescaling the remainder keeps motion
    continuous across the boundary.
    """
    if deadzone <= 0.0:
        return value
    a = abs(value)
    if a <= deadzone:
        return 0.0
    return float(np.sign(value)) * (a - deadzone) / (1.0 - deadzone)
