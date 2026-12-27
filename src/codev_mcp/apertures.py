"""Warnings for user apertures that override the aperture specification.

CODE V sizes the beam by the pupil specification (EPD, FNO, NA or NAO) unless
user-entered apertures say otherwise, and two cases change the beam without a
word in the results:

- A user aperture on the stop surface is used in place of the specification.
  The analysis listings say so, but the functions behind get_rms_spot, get_mtf
  and get_wavefront_error produce no listing.
- SET VIG fits each field's beam to the apertures, so an oversized aperture on
  the stop gives negative vignetting factors, which enlarge it.
"""

from __future__ import annotations

from typing import Any

from codev_mcp.engine import Ops

# Relative difference between the stop aperture and the beam that still counts
# as a match. CODE V's sample lenses have differences up to 5.2%, and its own
# listings start to remark on a smaller aperture at 6%.
STOP_TOLERANCE = 0.055
# Vignetting factors down to this are not reported.
ENLARGEMENT_LIMIT = 0.1
_SHAPES = (("CIR",), ("REX", "REY"), ("ELX", "ELY"))  # circle, rectangle, ellipse (semi-dimensions)


def _read(ops: Ops, expression: str) -> float | None:
    """A database item, or None if CODE V has no value for it.

    An aperture that is not defined reads as a number with a warning.
    """
    value, errors, warnings = ops.soft(lambda: float(ops.eva(expression)))
    return None if errors or warnings else value


def _stop_mismatch(ops: Ops, zoom: int) -> dict[str, Any] | None:
    """The user aperture on the stop and the specified beam there, if they differ."""
    stop = int(ops.cv.StopSurface)
    sizes: list[float] = []
    for items in _SHAPES:
        sizes = [v for item in items if (v := _read(ops, f"({item} S{stop} Z{zoom})"))]
        if sizes:
            break
    beam = abs(_read(ops, f"(HMY S{stop} Z{zoom})") or 0.0) if sizes else 0.0  # paraxial marginal ray height
    if not beam:
        return None
    if min(sizes) < beam * (1 - STOP_TOLERANCE):
        kind = "smaller"
    elif max(sizes) > beam * (1 + STOP_TOLERANCE):
        kind = "larger"
    else:
        return None
    return {"stop": stop, "aperture": " x ".join(f"{v:.6g}" for v in sizes), "beam": beam, "kind": kind}


def stop_override(ops: Ops, zoom: int = 1) -> dict[str, Any] | None:
    """The user aperture on the stop, if the analyses use it instead of the specified beam."""
    found = _stop_mismatch(ops, zoom)
    return None if not found or _read(ops, "(CA)") == 0 else found  # CA NO: they ignore user apertures


def warn_stop_aperture(ops: Ops, zoom: int = 1) -> None:
    """Add a warning when a user aperture on the stop replaces the specified beam."""
    found = stop_override(ops, zoom)
    if not found:
        return
    ops.warn(
        f"The stop (surface {found['stop']}) has a user aperture of semi-diameter {found['aperture']}, {found['kind']} "
        f"than the beam that the aperture specification (EPD, FNO, NA or NAO) gives there ({found['beam']:.6g}). "
        "CODE V's analyses use the user aperture, so spot, MTF and wavefront results are not for the specified beam. "
        "If the specification should set the beam, put the stop on a flat dummy surface without an aperture and keep "
        "this aperture on the lens surface, or delete it.")


def warn_enlarged_beams(ops: Ops, fields: list[dict]) -> None:
    """Add a warning when SET VIG enlarged beams beyond the aperture specification.

    Negative factors alone do not show that: pupil aberration needs them off
    axis, strongly in wide-angle lenses, for the beam to fill the specified
    stop. They do when the stop has an oversized aperture, or when the field on
    axis has them (seen in decentered systems).
    """
    enlarged, on_axis = {}, False
    for row in fields:
        lowest = min((v for v in row["vignetting"].values() if v is not None), default=0.0)
        if lowest < -ENLARGEMENT_LIMIT:
            enlarged[row["field"]] = 1 - lowest
            on_axis = on_axis or (row["x"] == 0 and row["y"] == 0)
    if not enlarged:
        return
    if not on_axis and (_stop_mismatch(ops, 1) or {}).get("kind") != "larger":
        return
    numbers = ", ".join(str(f) for f in enlarged)
    ops.warn(
        f"SET VIG gave negative vignetting factors for field(s) {numbers}: the apertures are larger than the beam "
        "that the aperture specification (EPD, FNO, NA or NAO) sets, so the beam was enlarged to fill them, up to "
        f"{max(enlarged.values()):.3g} times. Use vignetting='clear' if the specification should set the beam.")
