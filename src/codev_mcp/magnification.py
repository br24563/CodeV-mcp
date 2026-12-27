"""The magnification at each field, from real rays, to turn object-space frequencies into image-space ones.

(RED) is paraxial and one number for the whole field. Distortion makes the real
magnification differ from field to field, and between the two directions at one
field: with third-order distortion d, a small target is 1 + d times larger
across the field and 1 + 3d times along it. So it is measured where it is
needed: chief rays from four object points close around the field point give how
far the image point moves with the object point.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from codev_mcp import snapshots
from codev_mcp.engine import CodeVError, Ops
from codev_mcp.sysdata import INFINITE
from codev_mcp.thickness import quietly

STEP = 1e-3  # distance of the neighbouring object points, as a part of the object's size
PER_CALL = 6  # fields at a time: four neighbours each, and CODE V holds 25 fields
AZIMUTHS = (0, 90)


def refusal(ops: Ops, zoom: int) -> str | None:
    """Why there is no object space to give frequencies in, or None."""
    if abs(float(ops.eva(f"(THI S0 Z{zoom})"))) >= INFINITE:
        return ("The object is at infinity, so a frequency in cycles/mm in object space has no meaning. Give frequencies "
                "at the image (frequency_space 'image').")
    if float(ops.eva("(AFC)")) == 1.0:
        return ("The system is afocal: its image is at infinity, so there is no magnification. Give frequencies in image "
                "space (frequency_space 'image').")
    return None


def paraxial(ops: Ops, zoom: int) -> float:
    """The size of (RED), whose sign CODE V gives positive for an inverted image."""
    return abs(float(ops.eva(f"(RED Z{zoom})")))


def _chief_ray(ops: Ops, zoom: int, reference: int, field: int, what: str) -> tuple[float, float, float, float]:
    """Object point and image point (x, y, x', y') of a field's chief ray at the reference wavelength."""
    failed, errors, _ = ops.soft(lambda: float(ops.cv.RAYRSI(zoom, reference, field, 0, [0.0, 0.0, 0.0, 0.0])))
    if errors or failed:
        raise CodeVError(f"The magnification at {what} could not be measured: its chief ray does not reach the image.")
    x, y, u, v = (float(ops.eva(f"({item})")) for item in ("X S0", "Y S0", "X SI", "Y SI"))
    return x, y, u, v


def local_in(ops: Ops, copy: Path, zoom: int, fields: list[int]) -> dict[str, Any]:
    """``magnifications``, {field: {azimuth: magnification}}, for a finite object and image; or ``ok`` false.

    A pattern at azimuth 0 varies along the image's x, one at 90 along y, so
    each needs how fast that coordinate changes over the object. The size is
    given, whether or not the image is inverted. The object points are entered
    as fields in place of the lens's own, and the lens is put back afterwards.
    """
    reference = int(float(ops.eva(f"(REF Z{zoom})")))
    points = [_chief_ray(ops, zoom, reference, f, f"field {f}")[:2] for f in fields]
    size = max(math.hypot(*p) for p in points) or abs(ops.soft(lambda: float(ops.eva("(SD S1)")))[0] or 1.0)
    step = STEP * size

    def measure() -> dict[str, Any]:
        out: dict[int, dict[int, float]] = {}
        for start in range(0, len(fields), PER_CALL):
            near = [(x + dx, y + dy) for x, y in points[start:start + PER_CALL]
                    for dx, dy in ((-step, 0.0), (step, 0.0), (0.0, -step), (0.0, step))]
            for item, i in (("YOB", 1), ("XOB", 0)):  # Y first: entering it can set X to 0
                text = f"{item} " + " ".join(f"{p[i]:.15g}" for p in near)
                if errors := ops.soft(lambda: ops.cmd(text))[1]:
                    raise CodeVError("The magnification could not be measured: " + "; ".join(errors))
            for k, f in enumerate(fields[start:start + PER_CALL]):
                left, right, below, above = (_chief_ray(ops, zoom, reference, 4 * k + i, f"field {f}") for i in (1, 2, 3, 4))
                wide, high = right[0] - left[0], above[1] - below[1]
                out[f] = {azimuth: math.hypot((right[i] - left[i]) / wide, (above[i] - below[i]) / high)
                          for azimuth, i in zip(AZIMUTHS, (2, 3))}
                if not all(out[f].values()):
                    raise CodeVError(f"The magnification at field {f} is 0: its image does not move with the object point.")
        return {"magnifications": out}

    # What CODE V warns about here is about the neighbouring points, not about the lens's fields.
    return quietly(ops, lambda: snapshots.borrow(ops, copy, measure))
