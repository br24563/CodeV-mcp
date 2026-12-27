"""Typed image-quality analyses built on CODE V's macro functions.

Each returns numbers, not listing text. CODE V signals a failed calculation
with a negative return value rather than an error, so every row is checked
and a failed row makes the whole envelope ``ok: false``. The ``*_in`` functions
do the same inside an existing COM call.

Signatures follow the CODE V API Reference Guide (MTF_1FLD, RMS_1FLD) and the
Macro-PLUS Reference Manual (RMSSPOT).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from codev_mcp import magnification, snapshots
from codev_mcp.apertures import warn_stop_aperture
from codev_mcp.engine import CodeVEngine, Ops

# CVMTFTypeEnum, CVMTFWaveEnum, CVRMSFocusModeEnum (values from the type library)
MTF_DIF, MTF_GEO = 0, 1
MTF_SIW, MTF_SQW = 0, 1
FOCUS_NOM, FOCUS_BES = 0, 1


def _fields(cv: Any, fields: list[int] | None) -> list[int]:
    n = int(cv.FieldCount)
    if not fields:
        return list(range(1, n + 1))
    bad = [f for f in fields if not 1 <= f <= n]
    if bad:
        raise ValueError(f"Field numbers {bad} are outside 1..{n}.")
    return list(fields)


def _check(cv: Any, zoom: int, wavelength: int | None = None) -> None:
    if not 1 <= zoom <= int(cv.ZoomCount):
        raise ValueError(f"Zoom {zoom} is outside 1..{int(cv.ZoomCount)}.")
    if wavelength is not None and not 0 <= wavelength <= int(cv.WavelengthCount):
        raise ValueError(f"Wavelength {wavelength} is outside 0..{int(cv.WavelengthCount)}.")


def _finish(rows: list[dict], **extra: Any) -> dict:
    result: dict[str, Any] = {**extra, "results": rows}
    failed = [r for r in rows if "error" in r]
    if failed:
        result["ok"] = False
        result["failed_rows"] = len(failed)
    return result


def rms_spot_in(ops: Ops, zoom: int, fields: list[int] | None) -> dict:
    cv = ops.cv
    _check(cv, zoom)
    warn_stop_aperture(ops, zoom)
    rows = []
    for f in _fields(cv, fields):
        value = float(cv.EvaluateExpression(f"RMSSPOT({zoom},{f},1,0.01)"))
        row: dict[str, Any] = {"field": f}
        if value < 0:
            row["error"] = (
                "ray trace failure or no rays through the system"
                if value > -1.5
                else "ray grid not fully clipped: apertures and vignetting disagree"
            )
        else:
            row["rms_spot_diameter"] = value
        rows.append(row)
    return _finish(rows, zoom=zoom, units="lens units", note="Polychromatic, nominal focus.")


def rms_spot(engine: CodeVEngine, zoom: int, fields: list[int] | None) -> dict:
    return engine.with_ops(lambda ops: rms_spot_in(ops, zoom, fields))


def wavefront_error_in(
    ops: Ops,
    zoom: int,
    wavelength: int,
    nrd: int,
    best_focus: bool,
    fields: list[int] | None,
    psf: bool = True,
) -> dict:
    """``psf`` false leaves out strehl_psf, which takes most of the time."""
    cv = ops.cv
    _check(cv, zoom, wavelength)
    warn_stop_aperture(ops, zoom)
    mode = FOCUS_BES if best_focus else FOCUS_NOM
    # CODE V's PSF functions do not support true afocal mode (AFC Y), and
    # their error arrives too late to be kept out of the envelope reliably.
    afocal = float(cv.EvaluateExpression("(AFC)")) == 1.0
    rows = []
    for f in _fields(cv, fields):
        res = cv.RMS_1FLD(zoom, f, wavelength, nrd, mode)
        row: dict[str, Any] = {"field": f}
        if float(res("Result")) < 0:
            row["error"] = "calculation failed (input error or too few rays)"
        else:
            out = res("Output")
            rms = float(out[0])
            row.update(rms_waves=rms, focus_shift=float(out[1]), wavelength_nm=float(out[5]))
            # CODE V's value is exactly the Marechal formula exp(-(2 pi W)^2),
            # which collapses to ~0 well before the image does (6e-13 at
            # 0.84 waves, where the PSF peak is really 0.028).
            row["strehl_marechal"] = float(out[4]) if rms <= MARECHAL_LIMIT else None
            if psf and not best_focus and afocal:
                row["strehl_psf"] = None
                row["strehl_psf_note"] = "PSF not supported by CODE V for afocal systems"
            elif psf and not best_focus:
                value, errors, warnings = ops.soft(lambda: _psf_strehl(cv, zoom, f, wavelength))
                edge = _psf_edge_level(warnings + ops.held_warnings())
                row["strehl_psf"] = value
                if value is None:
                    row["strehl_psf_note"] = "PSF not available" + (f": {errors[0]}" if errors else "")
                else:
                    row["strehl_psf_reliable"] = edge is None
                    if edge is not None:
                        row["strehl_psf_note"] = (
                            f"The PSF overfills its grid: levels up to {edge}% at the edge. strehl_psf may be "
                            "wrong, usually too high, and the more so the higher that level.")
        rows.append(row)
    polychromatic = wavelength == 0 and int(cv.WavelengthCount) > 1
    return _finish(
        rows,
        zoom=zoom,
        wavelength="polychromatic" if wavelength == 0 else wavelength,
        focus="best per field" if best_focus else "nominal",
        note="Tilt removed. focus_shift is 0 at nominal focus. strehl_marechal is "
        f"exp(-(2 pi W)^2), given only up to {MARECHAL_LIMIT} waves RMS, where that "
        "approximation holds. strehl_psf is the peak of the computed PSF relative to "
        "a perfect lens, valid at any aberration level as long as the PSF fits its grid "
        "(strehl_psf_reliable); it is computed at nominal focus only."
        + (POLYCHROMATIC_NOTE if polychromatic else ""),
    )


def wavefront_error(
    engine: CodeVEngine,
    zoom: int,
    wavelength: int,
    nrd: int,
    best_focus: bool,
    fields: list[int] | None,
) -> dict:
    return engine.with_ops(lambda ops: wavefront_error_in(ops, zoom, wavelength, nrd, best_focus, fields))


MARECHAL_LIMIT = 0.15  # waves RMS; Strehl about 0.4

# Found by measurement: the formula gives CODE V's wavelength on 158 of its 159
# focal sample lenses (the other zooms its weights, which was not checked), and
# weighting each wavelength's variance by w/L^2 gives its RMS to 7 digits.
POLYCHROMATIC_NOTE = (
    " Polychromatic waves are counted at wavelength_nm, which is an effective wavelength, not the reference "
    "wavelength: sqrt(sum(w/L^2) / sum(w/L^4)) over the lens's wavelengths L and weights w. CODE V averages the "
    "squared error in waves with weights w/L^2, each wavelength's share of the PSF peak, and this is the wavelength "
    "at which one path error gives that same average. To count in waves of one wavelength, pass its number."
)

ANGLE_UNITS = {"RAD": "radian", "MR": "milliradian", "DEG": "degree", "MIN": "arcminute", "SEC": "arcsecond"}


def _psf_edge_level(warnings: list[str]) -> str | None:
    """The level at the edge of the PSF grid, in per cent, if CODE V warned about it.

    CODE V's own warning decides, without a limit of ours: on its sample lenses
    the Strehl was off by up to 10% with 1% at the edge, 60% with 5-8%, and by
    factors of up to 20 above 30%.
    """
    for text in warnings:
        if "edge of the PSF grid" in " ".join(text.split()):
            m = re.search(r"as great as\s+([\d.]+)\s*%", text)
            return m.group(1) if m else "?"
    return None


def _psf_strehl(cv: Any, zoom: int, field: int, wavelength: int) -> float | None:
    """Strehl ratio from the PSF (PSF_1FLD output 8), or None if it fails.

    Arguments follow the CODE V API guide: nominal focus, 128 grid, defaults
    elsewhere, normalised intensity.
    """
    try:
        res = cv.PSF_1FLD(zoom, field, wavelength, 1, 128, 0, 0, 0.0, 0, 1.0, 0, -1, 0.0)
    except Exception:
        return None
    if float(res("Result")) < 0:
        return None
    value = float(res("Output")[7])
    return value if 0.0 <= value <= 1.0 else None


OBJECT_SPACE_NOTE = (
    " Each frequency was divided by `magnification`, the real one at that field and azimuth, from chief rays at the "
    "reference wavelength; `image_frequency` is the result. Distortion makes it differ from paraxial_magnification, and "
    "along the field by about three times as much as across it."
)


def mtf_in(
    ops: Ops,
    frequencies: list[float],
    zoom: int,
    fields: list[int] | None,
    diffraction: bool,
    nrd: int,
    object_space: Path | None = None,
) -> dict:
    """``object_space`` takes the frequencies in object space. It is where a copy of the lens can be kept meanwhile."""
    cv = ops.cv
    _check(cv, zoom)
    if not frequencies:
        raise ValueError("Give at least one spatial frequency.")
    wanted, local = _fields(cv, fields), {}
    if object_space:
        if not all(float(f) > 0 for f in frequencies):
            raise ValueError("Frequencies in object space must be above 0.")
        if reason := magnification.refusal(ops, zoom):
            return {"ok": False, "error_detail": reason}
        measured = magnification.local_in(ops, object_space, zoom, wanted)
        if "magnifications" not in measured:
            return measured
        local = measured["magnifications"]
    warn_stop_aperture(ops, zoom)
    afocal = float(cv.EvaluateExpression("(AFC)")) == 1.0
    unit = ANGLE_UNITS.get(str(cv.EvaluateExpression("(ADM)")).strip().upper(), "angular unit")
    kind = MTF_DIF if diffraction else MTF_GEO
    rows = []
    for f in wanted:
        for freq in frequencies:
            row: dict[str, Any] = {"field": f, "frequency": float(freq)}
            for azimuth in (0.0, 90.0):
                m = local[f][int(azimuth)] if local else 1.0
                res = cv.MTF_1FLD(zoom, f, float(freq) / m, azimuth, nrd, kind, MTF_SIW, 0)
                key = f"azimuth_{int(azimuth)}"
                if float(res("Result")) < 0:
                    row["error"] = f"calculation failed at azimuth {int(azimuth)}" + (
                        f" (afocal: {freq} cycles per {unit} may be beyond the cutoff)" if afocal else "") + (
                        f" ({freq / m:.6g} cycles/mm at the image may be beyond the cutoff)" if local else "")
                    break
                out = res("Output")
                row[key] = {"modulation": float(out[0]), "diffraction_limit": float(out[3])}
                if local:
                    row[key].update(image_frequency=float(freq) / m, magnification=m)
            rows.append(row)
    return _finish(
        rows,
        zoom=zoom,
        type="diffraction" if diffraction else "geometrical",
        **({"frequency_units": "cycles/mm in object space", "paraxial_magnification": magnification.paraxial(ops, zoom)}
           if local else {"frequency_units": f"cycles per {unit} (afocal system)" if afocal else "cycles/mm at the image"}),
        note="Polychromatic, sine-wave object, nominal focus. Azimuth is the "
        "orientation of the spatial frequency at the image, in degrees. For fields "
        "along Y, azimuth 0 is radial (R) and 90 is tangential (T), matching CODE V's "
        "MTF chart." + (OBJECT_SPACE_NOTE if local else ""),
    )


def mtf(
    engine: CodeVEngine,
    frequencies: list[float],
    zoom: int,
    fields: list[int] | None,
    diffraction: bool,
    nrd: int,
    object_space: bool = False,
) -> dict:
    copy = snapshots.attempt_copy(engine, "before-mtf") if object_space else None
    r = engine.with_ops(lambda ops: mtf_in(ops, frequencies, zoom, fields, diffraction, nrd, copy))
    return snapshots.name_copy(r, copy) if copy else r


# -- field curves and distortion (FIE) -------------------------------------------

_FIE_ROW = re.compile(r"^\s*(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+"
                      r"(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$")


def _parse_fie(text: str) -> dict[int, dict]:
    """Parse FIE's listing into {zoom position: table}.

    Columns per row: relative field, angle (deg) or object height, X-focus and
    Y-focus at the image surface, the same two displaced by the axial
    defocus, and distortion in per cent.
    """
    tables: dict[int, dict] = {}
    current: dict | None = None
    for line in text.splitlines():
        if m := re.match(r"\s*POSITION\s+(\d+)", line):
            current = {"rows": [], "field_column": None, "wavelength_nm": None, "units": None}
            tables[int(m.group(1))] = current
        if current is None:
            continue
        if m := re.search(r"WAVELENGTH\s+([\d.]+)\s*NM", line):
            current["wavelength_nm"] = float(m.group(1))
        if "RELATIVE" in line and "FOCUS" in line:
            current["field_column"] = "object_height" if "OBJ" in line else "angle_deg"
        if m := re.search(r"Units of focus are\s+(\w+)", line):
            current["units"] = m.group(1).lower()
        if m := _FIE_ROW.match(line):
            rel, fld, x, y, _xd, _yd, dist = (float(v) for v in m.groups())
            current["rows"].append({"relative_field": rel, "field": fld, "x_focus": x, "y_focus": y,
                                    "distortion_percent": dist})
    return tables


def field_aberrations_in(ops: Ops, zoom: int) -> dict:
    _check(ops.cv, zoom)
    r = ops.cmd("FIE; PLO NO; GO")
    text = r["output"]
    if "Field values will not be calculated" in text:
        return {"ok": False, "not_applicable": True,
                "error_detail": "The lens defines only an on-axis field, so there are no field curves or "
                "distortion to report. Add off-axis fields to evaluate them."}
    if "non-rotationally symmetric" in text or "ROTATIONALLY SYMMETRIC FIELD ABERRATIONS" not in text:
        # CODE V's own advice for such systems: FIE is "probably inadequate";
        # its distortion figures are measured from an axis the light does not follow.
        return {"ok": False, "not_applicable": True,
                "error_detail": "The lens is not rotationally symmetric (decentered or tilted), so field curves "
                "and distortion measured from the axis are not meaningful. Use CODE V's Field Map option "
                "instead, e.g. run_command('FMA; GO'), or plot the spot diagram."}
    tables = _parse_fie(text)
    table = tables.get(zoom)
    if not table or not table["rows"]:
        return {"ok": False, "error_detail": f"No field-curve table found for zoom position {zoom}.",
                "listing_start": text[:1500]}
    axis = table["rows"][0]
    rows = []
    for row in table["rows"]:
        rows.append({
            "relative_field": row["relative_field"],
            table["field_column"]: row["field"],
            "distortion_percent": row["distortion_percent"],
            # Focus positions relative to the image surface.
            "sagittal_focus": row["x_focus"],
            "tangential_focus": row["y_focus"],
            # Relative to the on-axis focus: the field curves proper,
            # independent of where the image surface is placed.
            "sagittal_field_curve": row["x_focus"] - axis["x_focus"],
            "tangential_field_curve": row["y_focus"] - axis["y_focus"],
            "astigmatism": row["y_focus"] - row["x_focus"],
        })
    worst = max(rows, key=lambda x: abs(x["distortion_percent"]))
    return {
        "zoom": zoom,
        "wavelength_nm": table["wavelength_nm"],
        "focus_units": table["units"],
        "field_column": table["field_column"],
        "rows": rows,
        "max_distortion": {"percent": worst["distortion_percent"], "relative_field": worst["relative_field"]},
        "sign_convention": "Focus values are distances along the axis from the image surface to the "
        "focus. Negative means the focus lies in front of the image surface, on the lens side; "
        "positive means beyond it. Field curves are the same values measured from the on-axis "
        "focus. astigmatism = tangential - sagittal. Positive distortion is pincushion, "
        "negative is barrel.",
        "note": "From CODE V's FIE option at the reference wavelength, in steps of 10% of the "
        "maximum field (the first field is taken as the axis and the last as the maximum).",
    }


def field_aberrations(engine: CodeVEngine, zoom: int) -> dict:
    return engine.with_ops(lambda ops: field_aberrations_in(ops, zoom))
