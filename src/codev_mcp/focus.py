"""MTF through focus: at several positions of the image surface, or of the object.

Every modulation is CODE V's own (MTF_1FLD, as in get_mtf) with the surface
moved: the image by its defocus (THI SI), the object by its distance (THI S0).
Between those positions the curves are interpolated, to find where they peak
and where they cross the threshold. The lens is changed only for the
calculation and is put back from a copy.

Moving the object shows the depth of field only if nothing refocuses. So first
every solve becomes the value it has, or a paraxial image solve would follow
the object, and the entrance pupil diameter is held instead of the f-number or
NA: the stop does not change its size when the object moves.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Callable

from codev_mcp import analyses, edits, magnification, snapshots
from codev_mcp.apertures import warn_stop_aperture
from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.sysdata import INFINITE
from codev_mcp.thickness import UNITS_MM

BUDGET_S = 600.0  # a call that outlasts its deadline ends CODE V, so this stops by itself first
MIN_STEPS, MAX_STEPS = 3, 101
PER_STEP = 50  # points interpolated between two measured ones
SIGNS = {
    "image": "Positions are movements of the image surface from where it is now: positive is away from the lens, in the "
             "direction of the light, as for the focus values of get_field_aberrations.",
    "object": "Positions are movements of the object from where it is now: positive is away from the lens, against the light.",
}
NOTE = ("best_focus of a curve is where it peaks. That of a field or of all_fields is where the lowest of their curves is "
        "highest. depth is the range around best_focus in which the modulation stays at or above the threshold. "
        "Modulations at `positions` and in all_fields are CODE V's; positions in between are interpolated. ")
NOTES = {
    "image": "The rest of the lens stays as it is.",
    "object": "The object moves without refocusing: solves keep their present values and the stop its size. The fields stay "
              "as the lens defines them (object heights, angles or image heights).",
}


# -- the curves -------------------------------------------------------------------


def _dense(xs: list[float], ys: list[float]) -> list[float]:
    """The curve at PER_STEP points in every step: a cubic through each two, with slopes from their neighbours."""
    last = len(xs) - 1
    slopes = [(ys[min(i + 1, last)] - ys[max(i - 1, 0)]) / (min(i + 1, last) - max(i - 1, 0)) for i in range(last + 1)]
    out = []
    for i in range(last):
        for k in range(PER_STEP):
            t = k / PER_STEP
            out.append((1 + 2 * t) * (1 - t) ** 2 * ys[i] + t * (1 - t) ** 2 * slopes[i]
                       + t * t * (3 - 2 * t) * ys[i + 1] - t * t * (1 - t) * slopes[i + 1])
    return [*out, ys[-1]]


def _peak(where: list[float], curve: list[float], threshold: float | None) -> dict[str, Any]:
    """Where the curve is highest, how high, and the depth around it."""
    top = max(range(len(curve)), key=curve.__getitem__)
    out: dict[str, Any] = {"at": where[top], "height": curve[top]}
    if top in (0, len(curve) - 1):
        out["at_range_end"] = True
    if threshold is None:
        return out
    if curve[top] < threshold:
        return {**out, "depth": None}
    depth, cut = {}, []
    for name, way, end in (("from", -1, 0), ("to", 1, len(curve) - 1)):
        i = top
        while i != end and curve[i + way] >= threshold:
            i += way
        if i == end:
            depth[name] = where[end]
            cut.append(name)
        else:
            inside, outside = curve[i], curve[i + way]
            depth[name] = where[i] + (where[i + way] - where[i]) * (inside - threshold) / (inside - outside)
    out["depth"] = {**depth, "width": depth["to"] - depth["from"], **({"beyond_range": cut} if cut else {})}
    return out


# -- moving a surface ---------------------------------------------------------------


def _held(ops: Ops, zoom: int) -> list[float]:
    """What must stay where it is when the object moves: every curvature, and every thickness after the object."""
    n = int(ops.cv.SurfaceCount)
    return [float(ops.eva(f"({item} S{s} Z{zoom})")) for s in range(1, n - 1) for item in ("THI", "RDY")]


def _run(ops: Ops, text: str) -> None:
    if errors := ops.soft(lambda: ops.cmd(text))[1]:
        raise CodeVError(f"CODE V did not accept {text}: " + "; ".join(errors))


def _mover(ops: Ops, zoom: int, shift: str) -> Callable[[float], None]:
    """Prepare the lens, and return what moves the image or the object to a position."""
    if shift == "image":
        name, sign = "SI", 1.0
        for s in range(1, int(ops.cv.SurfaceCount) - 1):  # each mirror turns the light, and distances with it
            sign = -sign if str(ops.eva(f"(RMD S{s} Z{zoom})")).strip() != "REFR" else sign
        still: list[float] = []
    else:
        name, sign = "S0", 1.0
        still, pupil = _held(ops, zoom), float(ops.eva(f"(EPD Z{zoom})"))
        for s in range(int(ops.cv.SurfaceCount) - 1):
            for kind in ("THI", "CUY"):
                if solve := edits._solve(ops, kind, s):
                    ops.soft(lambda: edits._release(ops, kind, s, solve))
        _run(ops, f"EPD {pupil:.15g}")
    start = float(ops.eva(f"(THI {name} Z{zoom})"))

    def move(position: float) -> None:
        to = start + sign * position
        _run(ops, f"THI {name} {to:.15g}")
        if not math.isclose(got := float(ops.eva(f"(THI {name} Z{zoom})")), to, rel_tol=1e-9, abs_tol=1e-9):
            raise CodeVError(f"The {shift} could not be moved: its thickness reads back as {got:g}, not {to:g}.")
        for i, (a, b) in enumerate(zip(still, _held(ops, zoom) if still else [])):
            if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
                raise CodeVError(f"The {'curvature' if i % 2 else 'thickness'} of surface {i // 2 + 1} follows the object distance, "
                                 "through a pickup or solve, so the object cannot be moved alone. Remove it on a copy of the lens.")

    return move


def default_range(ops: Ops, zoom: int, shift: str, frequency: float) -> float:
    """Half the range to look at, from the f-number: about where defocus alone takes the modulation to 0.

    ``frequency`` is at the image. A ray cone of f-number N spreads defocus z
    over z / N, which a frequency f resolves up to z = 1.2 N / f; diffraction
    widens that towards the cutoff.
    """
    fno = abs(float(ops.eva(f"(FNO Z{zoom})")))
    wavelength = 1e-6 * float(ops.eva(f"(WL W{int(float(ops.eva(f'(REF Z{zoom})')))})"))
    half = 1.2 * fno / frequency / (1 - min(frequency * wavelength * fno, 0.8))
    half /= UNITS_MM.get(str(ops.eva("(DIM)")).strip(), 1.0)
    if shift == "object":
        half /= magnification.paraxial(ops, zoom) ** 2  # longitudinal magnification
        if distance := abs(float(ops.eva(f"(THI S0 Z{zoom})"))):
            half = min(half, 0.5 * distance)
    return half


# -- the measurement ------------------------------------------------------------------


def half_range(ops: Ops, zoom: int, shift: str, frequencies: list[float], object_space: bool) -> float:
    """default_range for the lowest frequency, which needs the widest one."""
    return default_range(ops, zoom, shift, min(frequencies) / (magnification.paraxial(ops, zoom) if object_space else 1.0))


def _refusal(ops: Ops, zoom: int, shift: str, object_space: bool) -> str | None:
    if shift == "object" and abs(float(ops.eva(f"(THI S0 Z{zoom})"))) >= INFINITE:
        return "The object is at infinity, so it cannot be moved. Use shift 'image' for the depth of focus."
    if object_space and (reason := magnification.refusal(ops, zoom)):
        return reason
    if float(ops.eva("(AFC)")) == 1.0:
        return "The system is afocal: its image is at infinity, so there is no image surface to focus."
    return None


def _check_arguments(frequencies: list[float], focus_range: list[float] | None, steps: int, threshold: float | None) -> None:
    if not frequencies:
        raise ValueError("Give at least one spatial frequency.")
    if not all(float(f) > 0 for f in frequencies):
        raise ValueError("Each frequency must be above 0.")
    if not MIN_STEPS <= steps <= MAX_STEPS:
        raise ValueError(f"steps must be {MIN_STEPS} to {MAX_STEPS}.")
    if threshold is not None and not 0 < threshold < 1:
        raise ValueError("threshold is a modulation between 0 and 1, so 30% is 0.3.")
    if focus_range is not None and (len(focus_range) != 2 or not all(map(math.isfinite, focus_range))
                                    or not focus_range[0] < focus_range[1]):
        raise ValueError("focus_range is two numbers in lens units, the lower one first, e.g. [-0.1, 0.1].")


def through_focus_in(
    ops: Ops,
    copy: Path,
    frequencies: list[float],
    zoom: int = 1,
    fields: list[int] | None = None,
    shift: str = "image",
    focus_range: list[float] | None = None,
    steps: int = 21,
    threshold: float | None = None,
    object_space: bool = False,
    diffraction: bool = True,
    nrd: int = 0,
    until: float | None = None,
) -> dict[str, Any]:
    """The through-focus curves, inside a COM call. ``copy`` is where the lens is kept meanwhile.

    ``until`` is when to give up, on the clock of time.monotonic.
    """
    _check_arguments(frequencies, focus_range, steps, threshold)
    cv = ops.cv
    analyses._check(cv, zoom)
    wanted = analyses._fields(cv, fields)
    if reason := _refusal(ops, zoom, shift, object_space):
        return {"ok": False, "error_detail": reason}
    warn_stop_aperture(ops, zoom)
    if focus_range is None:
        half = half_range(ops, zoom, shift, frequencies, object_space)
        focus_range = [-half, half]
    first, last = focus_range
    if shift == "object" and 0 < float(ops.eva(f"(THI S0 Z{zoom})")) <= -first:
        return {"ok": False, "error_detail": f"focus_range would move the object through the lens: it is {ops.eva(f'(THI S0 Z{zoom})'):g} away."}
    positions = [first + (last - first) * i / (steps - 1) for i in range(steps)]
    kind = analyses.MTF_DIF if diffraction else analyses.MTF_GEO
    until = time.monotonic() + BUDGET_S if until is None else until

    def measure() -> dict[str, Any]:
        move = _mover(ops, zoom, shift)
        ends: list[dict] = []
        for position in (first, last) if object_space else ():
            move(position)
            r = magnification.local_in(ops, copy.with_name(f"{copy.stem}-moved.len"), zoom, wanted)
            if "magnifications" not in r:
                return r
            ends.append(r["magnifications"])

        def reduction(field: int, azimuth: int, position: float) -> float:
            """Image over object frequency there. It is linear in the distance of the object, and nearly so in the focus."""
            if not ends:
                return 1.0
            a, b = (1 / end[field][azimuth] for end in ends)
            return a + (b - a) * (position - first) / (last - first)

        def modulation(field: int, azimuth: int, frequency: float, position: float) -> float | None:
            if time.monotonic() > until:
                raise CodeVError("This takes too long. Ask for fewer steps, fields or frequencies.")
            r = cv.MTF_1FLD(zoom, field, frequency * reduction(field, azimuth, position), float(azimuth), nrd, kind,
                            analyses.MTF_SIW, 0)
            return None if float(r("Result")) < 0 else float(r("Output")[0])

        keys = [(q, f, a) for q in map(float, frequencies) for f in wanted for a in magnification.AZIMUTHS]
        curves: dict[tuple, list[float | None]] = {key: [] for key in keys}
        for position in positions:
            move(position)
            for key in keys:
                q, f, a = key
                curves[key].append(modulation(f, a, q, position))
        where = [first + (last - first) * i / ((steps - 1) * PER_STEP) for i in range((steps - 1) * PER_STEP + 1)]
        results = []
        for q in map(float, frequencies):
            results.append(_one_frequency(q, {k[1:]: v for k, v in curves.items() if k[0] == q}, positions, where, threshold))
            block = results[-1]
            if object_space:
                for row in block["curves"]:
                    row["magnification"] = 1 / reduction(row["field"], row["azimuth"], 0.0)
                    row["image_frequency"] = q / row["magnification"]
            if block["all_fields"]:
                move(at := block["all_fields"]["best_focus"])
                block["all_fields"]["modulation"] = [
                    {"field": row["field"], "azimuth": row["azimuth"], "modulation": modulation(row["field"], row["azimuth"], q, at)}
                    for row in block["curves"] if "error" not in row]
        return {"results": results}

    def borrowed() -> dict[str, Any]:
        try:
            return snapshots.borrow(ops, copy, measure)
        finally:
            ops.held_warnings()

    out, errors, warnings = ops.soft(borrowed)  # what CODE V says at every position is said once
    if out is None:
        raise CodeVError("; ".join(dict.fromkeys(errors)))
    for text in dict.fromkeys(warnings):
        ops.warn(text)
    if "results" not in out or not out.get("ok", True):
        return out
    failed = sum("error" in row for block in out["results"] for row in block["curves"])
    return {
        **({"ok": False, "failed_rows": failed, "error_detail": f"{failed} curve(s) could not be calculated; see `error`."
            + "".join(f" CODE V: {' '.join(e.split())}" for e in list(dict.fromkeys(errors))[:3])} if failed else {}),
        "zoom": zoom,
        "shift": shift,
        "type": "diffraction" if diffraction else "geometrical",
        "frequency_units": "cycles/mm in object space" if object_space else "cycles/mm at the image",
        **({"paraxial_magnification": magnification.paraxial(ops, zoom)} if object_space else {}),
        "position_units": "lens units",
        "positions": positions,
        **({"threshold": threshold} if threshold is not None else {}),
        **out,
        "sign_convention": SIGNS[shift],
        "note": NOTE + NOTES[shift] + " For fields along Y, azimuth 0 is radial and 90 is tangential."
        + (analyses.OBJECT_SPACE_NOTE if object_space else ""),
    }


def _one_frequency(frequency: float, curves: dict[tuple[int, int], list[float | None]], positions: list[float],
                   where: list[float], threshold: float | None) -> dict[str, Any]:
    dense: dict[tuple[int, int], list[float]] = {}
    rows = []
    for (field, azimuth), values in curves.items():
        row: dict[str, Any] = {"field": field, "azimuth": azimuth, "modulation": values}
        if None in values:
            row["error"] = (f"calculation failed at position {positions[values.index(None)]:.6g}: a ray fails there, or the "
                            "frequency is beyond the cutoff")
        else:
            dense[field, azimuth] = _dense(positions, values)
            peak = _peak(where, dense[field, azimuth], threshold)
            row.update(best_focus=peak.pop("at"), best_modulation=peak.pop("height"), **peak)
        rows.append(row)

    def together(some: list[list[float]]) -> dict[str, Any]:
        peak = _peak(where, [min(values) for values in zip(*some)], threshold)
        return {"best_focus": peak.pop("at"), "lowest_modulation": peak.pop("height"), **peak}

    by_field = {f: [c for (g, _), c in dense.items() if g == f] for f in dict.fromkeys(f for f, _ in curves)}
    whole = {f: c for f, c in by_field.items() if len(c) == len(magnification.AZIMUTHS)}
    missing = [f for f in by_field if f not in whole]
    return {
        "frequency": frequency,
        "curves": rows,
        "fields": [{"field": f, **together(c)} for f, c in whole.items()],
        "all_fields": {**together([c for some in whole.values() for c in some]),
                       **({"fields_missing": missing} if missing else {})} if whole else None,
    }


def through_focus(engine: CodeVEngine, frequencies: list[float], **options: Any) -> dict:
    copy = snapshots.attempt_copy(engine, "before-focus")
    r = engine.with_ops(lambda ops: through_focus_in(ops, copy, frequencies, **options), BUDGET_S + engine.call_deadline_s)
    return snapshots.name_copy(r, copy)
