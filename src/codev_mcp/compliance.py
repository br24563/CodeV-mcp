"""Checking lenses against their spec sheet, and comparing versions of a lens on it.

Every value comes from the measurement the other tools report (analyses.py, the
database items of get_system_summary and get_system_data), one field and zoom
position at a time, so that a failure is known by its place. A value that could
not be measured, or that is flagged unreliable, is "not checked", with the
reason, and never counts towards a pass.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from codev_mcp import analyses, apertures, focus, requirements, snapshots, thickness
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.optimize import EQUALITY_TOLERANCE
from codev_mcp.requirements import QUANTITIES, SheetError
from codev_mcp.sysdata import INFINITE

CURRENT = "(current lens)"  # parentheses are not allowed in snapshot labels
NO_FINITE_VALUE = 1e17  # CODE V gives 1e18 for the focal length of a lens without power
# A lens is examined in one call to CODE V, and a call that outlasts its deadline ends CODE V and loses
# the lens. So an examination stops measuring by itself first. CODE V's sample lenses take a few seconds.
BUDGET_S = 600.0
# Warnings by which CODE V says that the value it has just given may be wrong. These, and the PSF grid's,
# which wavefront_error_in reports per field, are all that its sample lenses raise; others stay warnings.
_DOUBTS = re.compile(r"make the OPD data .* very sensitive|reference rays from field (?P<field>\d+) is deviated|"
                     r"rectilinear distortion is undefined")
NOTE = ("margin is how far the value is inside its limit, negative outside it, in the value's unit, at the worst field "
        "and zoom position (`worst`). at_limit marks a value that only just misses a min or max, within "
        f"{EQUALITY_TOLERANCE:g} of it, which optimize also counts as met. Image quality is nominal, polychromatic and "
        "at the lens's own focus. A requirement that is not_checked is not a pass.")

FOCUS_STEPS = 21  # over the first range; as close together over the wider ones
WIDER = (1, 2, 4)  # times that range, until the depth of focus ends inside it

Readings = Sequence[tuple[float, dict[str, Any], dict[str, Any]]]


class NotMeasured(Exception):
    """There is no value to judge, or not every value; the text says why. ``readings`` are those there are."""

    def __init__(self, reason: str, readings: Readings = ()) -> None:
        super().__init__(reason)
        self.readings = readings


class LensChanged(Exception):
    """The lens could not be put back after a measurement. ``result`` is for the caller, with where its copy is."""

    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__(result["error_detail"])
        self.result = result


def _doubted(warning: str, key: tuple) -> bool:
    """Whether a warning is a doubt about this step, whose key is (what, zoom, field, ...).

    CODE V warns about a field's reference rays whichever field is evaluated.
    """
    m = _DOUBTS.search(warning)
    if not m or m["field"] is None:
        return bool(m)
    return int(m["field"]) in (key[2] if isinstance(key[2], tuple) else (key[2],))


class _Lens:
    """The lens in the session while its requirements are checked. Measures each thing once.

    ``copy`` is where the lens is kept while a measurement changes it.
    """

    def __init__(self, ops: Ops, copy: Path) -> None:
        self.ops = ops
        self.copy = copy
        self.now = requirements.conditions(ops)
        self.warnings: list[str] = []
        self.until = time.monotonic() + BUDGET_S
        self._seen: dict[Any, tuple[bool, Any]] = {}
        self.zooms = self._active_zooms()

    def once(self, key: tuple, step: Callable[[], Any]) -> Any:
        """The step's result, or NotMeasured if CODE V reported an error while it ran, whatever it returned."""
        if key not in self._seen:
            if time.monotonic() > self.until:
                raise NotMeasured(f"the check ran out of time ({BUDGET_S:g} s) before this one")

            def run() -> Any:
                try:
                    return step()
                finally:
                    self.ops.held_warnings()

            value, errors, warnings = self.ops.soft(run)
            said = [" ".join(w.split()) for w in warnings]
            reasons = [" ".join(e.split()) for e in errors] or [
                "CODE V doubts this value: " + w.removeprefix("Warning: ") for w in said if _doubted(w, key)]
            # An error in a database item is there twice: as CODE V gave it, and with the item it is about.
            reasons = [r for r in reasons if not any(r != other and r in other for other in reasons)]
            # Where the reason for having no value says it already, a warning would only repeat it.
            declined = isinstance(value, dict) and value.get("not_applicable")
            self.warnings += [w for w in said if not declined and not _DOUBTS.search(w)
                              and not (key[0] == "wavefront" and "edge of the PSF grid" in w)]
            self._seen[key] = (False, "; ".join(dict.fromkeys(reasons))) if reasons else (True, value)
        ok, value = self._seen[key]
        if not ok:
            raise NotMeasured(value)
        return value

    def item(self, name: str, zoom: int) -> float:
        value = self.once((name, zoom), lambda: self.ops.eva(f"({name} Z{zoom})"))
        if not isinstance(value, (int, float)) or abs(value) >= NO_FINITE_VALUE:
            raise NotMeasured(f"CODE V gives no finite value for ({name})")
        return float(value)

    def _active_zooms(self) -> list[int]:
        return thickness.active_zooms(self.ops)

    def mirrors(self, zoom: int) -> list[int]:
        """Surfaces that turn the light back (REFL, TIR, TIRO)."""
        last = int(self.ops.cv.SurfaceCount) - 1
        return self.once(("mirrors", zoom), lambda: [
            s for s in range(1, last) if str(self.ops.eva(f"(RMD S{s} Z{zoom})")).strip() != "REFR"])

    def need_focal(self) -> None:
        if self.now["angle_unit"]:
            raise NotMeasured("the lens is afocal")

    def need_specified_beam(self, zoom: int) -> None:
        found = self.once(("stop", zoom), lambda: apertures.stop_override(self.ops, zoom))
        if found:
            raise NotMeasured(
                f"a user aperture on the stop (surface {found['stop']}), {found['kind']} than the beam that the "
                "aperture specification gives there, sets the beam instead, so this would not be for the specified "
                "beam. Remove that aperture or match the two")


# -- measurements ----------------------------------------------------------------
# Each returns [(value, where, extra)] for one zoom position and field: `where` adds
# to the place reported if this is the worst value, `extra` to the requirement's row.


def _efl(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    lens.need_focal()
    return [(lens.item("EFL", zoom), {}, {})]


def _aperture(item: str) -> Callable[..., Readings]:
    def measure(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
        if item != "EPD":
            lens.need_focal()
        lens.need_specified_beam(zoom)
        return [(abs(lens.item(item, zoom)), {}, {})]  # negative after an odd number of mirrors

    return measure


def _back_focus(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    lens.need_focal()
    # CODE V counts distances backwards after an odd number of mirrors.
    sign = -1.0 if len(lens.mirrors(zoom)) % 2 else 1.0
    return [(sign * lens.item("IMD", zoom), {}, {})]


def _length(item: str) -> Callable[..., Readings]:
    def measure(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
        if mirrors := lens.mirrors(zoom):
            # Thicknesses count backwards there: OAL is 0 or negative for some of CODE V's mirror systems.
            raise NotMeasured(f"the lens has mirrors (surface {', '.join(map(str, mirrors))}), so CODE V's (OAL), the "
                              "sum of its thicknesses, is not its length")
        return [(lens.item(item, zoom), {}, {})]

    return measure


def _lens_diameter(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    """The clear diameter of each surface of glass or mirror; dummy surfaces in air are not part of the lens."""
    def glasses() -> list[str]:
        return [str(lens.ops.eva(f"(GLA S{s})")) if s else "" for s in range(int(lens.ops.cv.SurfaceCount) - 1)]

    names = lens.once(("glasses",), glasses)
    mirrors = lens.mirrors(zoom)
    solid = [s for s in range(1, len(names)) if s in mirrors or any(names[k] not in ("", "AIR") for k in (s - 1, s))]
    if not solid:
        raise NotMeasured("the lens has no surfaces of glass or mirrors")
    return [(2 * abs(lens.item(f"SD S{s}", zoom)), {"surface": s}, {}) for s in solid]


def _element(key: str) -> Callable[..., Readings]:
    """A thickness of every element, as check_manufacturability gives it. It is one element at every zoom position."""
    def measure(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
        elements = lens.once(("thickness", 0, None), lambda: thickness.quietly(
            lens.ops, lambda: thickness.measure(lens.ops, lens.zooms)))["elements"]
        if not elements:
            raise NotMeasured("the lens has no elements of glass")
        readings = [(e[key], {"surfaces": e["surfaces"]}, {}) for e in elements if e[key] is not None]
        if missing := ["the element at surfaces {}-{}: {}".format(*e["surfaces"], e.get("unmeasured"))
                       for e in elements if e[key] is None]:
            raise NotMeasured("; ".join(missing), readings)
        return readings

    return measure


def _magnification(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    if lens.now["object_at_infinity"] or lens.item("THI SO", zoom) >= INFINITE:
        raise NotMeasured("the object is at infinity, so there is no magnification")
    return [(abs(lens.item("RED", zoom)), {}, {})]


def _results(lens: _Lens, key: tuple, step: Callable[[], dict]) -> dict:
    """What an analysis returns, unless it says that it does not cover this lens."""
    r = lens.once(key, step)
    if "copy" in r:
        raise LensChanged(r)
    if "results" not in r:
        raise NotMeasured(r["error_detail"])
    return r


def _row(lens: _Lens, key: str, zoom: int, step: Callable[[], dict]) -> dict:
    """One field's row from an analysis of analyses.py."""
    lens.need_specified_beam(zoom)
    row = _results(lens, key, step)["results"][0]
    if "error" in row:
        raise NotMeasured(row["error"])
    return row


def _mtf(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    frequency, space = entry["frequency"], lens.copy if "frequency_space" in entry else None
    try:
        row = _row(lens, ("mtf", zoom, field, frequency, bool(space)), zoom,
                   lambda: analyses.mtf_in(lens.ops, [frequency], zoom, [field], True, 0, space))
    except NotMeasured as exc:
        cutoff = "; the frequency may be beyond the lens's cutoff" if "calculation failed" in str(exc) else ""
        raise NotMeasured(f"{exc}{cutoff if 'cutoff' not in str(exc) else ''}") from None
    wanted = [entry["azimuth"]] if "azimuth" in entry else ["tan", "rad"]
    cells = {a: row[{"tan": "azimuth_90", "rad": "azimuth_0"}[a]] for a in wanted}
    return [(c["modulation"], {"azimuth": a}, {"image_frequency": c["image_frequency"]} if space else {}) for a, c in cells.items()]


def _depth_of_focus(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    """The range of image positions that keeps every named field above the threshold, in both azimuths."""
    lens.need_focal()
    lens.need_specified_beam(zoom)
    fields = entry.get("fields") or list(range(1, len(lens.now["fields"]) + 1))
    frequency, threshold, object_space = entry["frequency"], entry["threshold"], "frequency_space" in entry
    for times in WIDER:
        def through_focus() -> dict:
            half = focus.half_range(lens.ops, zoom, "image", [frequency], object_space) * times
            return focus.through_focus_in(
                lens.ops, lens.copy, [frequency], zoom, fields, focus_range=[-half, half], threshold=threshold,
                steps=(FOCUS_STEPS - 1) * times + 1, object_space=object_space, until=lens.until)

        block = _results(lens, ("focus", zoom, tuple(fields), frequency, threshold, object_space, times), through_focus)["results"][0]
        if failed := next((c for c in block["curves"] if "error" in c), None):
            raise NotMeasured(f"field {failed['field']}: {failed['error']}")
        best = block["all_fields"]
        depth = best["depth"]
        if "at_range_end" not in best and "beyond_range" not in (depth or {}):
            return [(depth["width"] if depth else 0.0, {}, {k: best[k] for k in ("best_focus", "lowest_modulation")})]
    raise NotMeasured("it does not end within the range of image positions that was looked at. Look with "
                      "get_mtf_through_focus and a wider focus_range")


def _rms_spot(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    row = _row(lens, ("spot", zoom, field), zoom, lambda: analyses.rms_spot_in(lens.ops, zoom, [field]))
    return [(row["rms_spot_diameter"], {}, {})]


def _wavefront_row(lens: _Lens, entry: dict, zoom: int, field: int | None, psf: bool) -> dict:
    wavelength = entry.get("wavelength", 0)
    return _row(lens, ("wavefront", zoom, field, wavelength, psf), zoom,
                lambda: analyses.wavefront_error_in(lens.ops, zoom, wavelength, 0, False, [field], psf))


def _rms_wavefront(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    row = _wavefront_row(lens, entry, zoom, field, False)
    return [(row["rms_waves"], {}, {"wavelength_nm": row["wavelength_nm"]})]


def _strehl(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    row = _wavefront_row(lens, entry, zoom, field, True)
    if row.get("strehl_psf") is None or not row.get("strehl_psf_reliable"):
        raise NotMeasured(row.get("strehl_psf_note", "no Strehl ratio from the PSF"))
    return [(row["strehl_psf"], {}, {})]


def _distortion(lens: _Lens, entry: dict, zoom: int, field: int | None) -> Readings:
    r = lens.once(("fie", zoom), lambda: analyses.field_aberrations_in(lens.ops, zoom))
    if not r.get("ok", True):
        if "rotationally symmetric" in r["error_detail"]:
            raise NotMeasured("CODE V's field curves (FIE) do not cover it: the lens is not rotationally symmetric, "
                              "or its fields do not start on the axis and run along Y")
        raise NotMeasured(r["error_detail"])
    worst = r["max_distortion"]
    return [(abs(worst["percent"]), {"relative_field": worst["relative_field"], "signed": worst["percent"]}, {})]


MEASURES: dict[str, Callable[[_Lens, dict, int, int | None], Readings]] = {
    "efl": _efl,
    "fno": _aperture("FNO"),
    "na": _aperture("NA"),
    "epd": _aperture("EPD"),
    "back_focus": _back_focus,
    "overall_length": _length("OAL"),
    "total_track": _length("OAL S1..I"),
    "lens_diameter": _lens_diameter,
    "edge_thickness": _element("edge_thickness"),
    "center_thickness": _element("center_thickness"),
    "magnification": _magnification,
    "mtf": _mtf,
    "depth_of_focus": _depth_of_focus,
    "rms_spot_diameter": _rms_spot,
    "rms_wavefront": _rms_wavefront,
    "strehl": _strehl,
    "distortion": _distortion,
}


# -- judging ---------------------------------------------------------------------


def judge(entry: dict[str, Any], value: float) -> tuple[bool, float]:
    """(met, margin). A min or max is met within the residual optimize's constraints are solved to."""
    if "target" in entry:
        margin = entry["tolerance"] - abs(value - entry["target"])
        return margin >= -1e-9 * max(abs(entry["target"]), entry["tolerance"]), margin
    sides = [(value - entry["min"], entry["min"])] if "min" in entry else []
    sides += [(entry["max"] - value, entry["max"])] if "max" in entry else []
    return all(m >= -EQUALITY_TOLERANCE * abs(limit) for m, limit in sides), min(m for m, _ in sides)


def _out_of_date(entry: dict[str, Any], now: dict[str, Any]) -> str | None:
    """Why the requirement cannot be applied to the lens as it is set up now, or None."""
    then = entry["conditions"]
    again = "Record the requirement again if it still applies"
    old, new = (requirements.unit_of(entry["quantity"], c) for c in (then, now))
    if old != new:
        return f"its limit is in {old or 'other units'} and the lens is now in {new or 'other units'}. {again}"
    if "frequency" in entry and then.get("angle_unit") != now["angle_unit"]:
        return f"its frequency was given for {'an afocal' if then.get('angle_unit') else 'a focal'} lens. {again}"
    for f in entry.get("fields", []):
        there = then["fields"][f - 1:f], now["fields"][f - 1:f]
        if not there[1]:
            return f"the lens no longer has a field {f}. {again}"
        if not requirements.same(*there) or then["field_type"] != now["field_type"]:
            return f"field {f} was {_point(then, f)} and is now {_point(now, f)}. {again}"
    if "zooms" in entry and then["zooms"] != now["zooms"]:
        return f"the lens had {then['zooms']} zoom position(s) and now has {now['zooms']}. {again}"
    if "wavelength" in entry:
        w = entry["wavelength"]
        if not requirements.same(then["wavelengths"][w - 1:w], now["wavelengths"][w - 1:w]):
            return f"wavelength {w} is not the one it was recorded for. {again}"
    return None


def _point(cond: dict[str, Any], field: int) -> str:
    x, y = cond["fields"][field - 1]
    return f"({x:g}, {y:g}) {cond['field_type']}"


def _changes(entry: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """What else has changed since the requirement was recorded, and bears on its value."""
    then, out = entry["conditions"], []

    def note(what: str, *keys: str, show: Callable[[dict], str]) -> None:
        if not all(requirements.same(then.get(k), now[k]) for k in keys):
            out.append(f"the {what} changed from {show(then)} to {show(now)}")

    if QUANTITIES[entry["quantity"]].image:
        note("fields", "fields", "field_type",
             show=lambda c: " ".join(f"({x:g}, {y:g})" for x, y in c["fields"]) + f" {c['field_type']}")
    if QUANTITIES[entry["quantity"]].image and then.get("aperture") and now["aperture"]:
        note("aperture", "aperture", show=lambda c: f"{c['aperture'][0].upper()} {c['aperture'][1]:g}")
    note("wavelengths or their weights", "wavelengths", "wavelength_weights", "reference",
         show=lambda c: " ".join(f"{w:g}x{k:g}" for w, k in zip(c["wavelengths"], c["wavelength_weights"]))
         + f" nm (reference {c['reference']})")
    note("number of zoom positions", "zooms", show=lambda c: str(c["zooms"]))
    note("object", "object_at_infinity", show=lambda c: "infinity" if c["object_at_infinity"] else "a finite distance")
    return out


def _measured(lens: _Lens, entry: dict[str, Any]) -> tuple[list[tuple[float, dict, dict]], list[dict]]:
    """Every reading as (value, place, extra), and the places that could not be measured, each with its reason."""
    kind = QUANTITIES[entry["quantity"]]
    zoomed = lens.now["zooms"] > 1
    fields = (entry.get("fields") or range(1, len(lens.now["fields"]) + 1)) if kind.per_field else [None]
    found, missing = [], []
    for z in entry.get("zooms") or lens.zooms:
        for f in fields:
            place = {**({"zoom": z} if zoomed else {}), **({"field": f} if f else {})}
            try:
                readings = MEASURES[entry["quantity"]](lens, entry, z, f)
            except NotMeasured as exc:
                missing.append({**place, "reason": str(exc)})
                readings = exc.readings
            found += [(value, {**place, **where}, extra) for value, where, extra in readings]
    if len(missing) > 1 and not found and len({m["reason"] for m in missing}) == 1:
        missing = [{"reason": missing[0]["reason"]}]  # nothing to do with the field or zoom position
    return found, missing


def measure(ops: Ops, wanted: list[dict[str, Any]], copy: Path) -> dict[str, Any]:
    """The readings of quantities without limits, as (id, readings, missing) in ``rows``, for a ranking (ranking.py).

    Each of ``wanted`` is as in ``set_requirements``, without limits. What the lens has no such field for is missing too.
    """
    lens = _Lens(ops, copy)
    rows = []
    for given in wanted:
        try:
            entry = requirements.entry_from({**given, "max": 1.0}, lens.now)  # a limit has to be there, and is not looked at
        except ValueError as exc:
            rows.append((given["quantity"], [], [{"reason": str(exc)}]))
            continue
        rows.append((entry["id"], *_measured(lens, entry)))
    return {"rows": rows, "warnings": list(dict.fromkeys(lens.warnings))}


def _judge_entry(lens: _Lens, entry: dict[str, Any]) -> dict[str, Any]:
    name = entry["quantity"]
    row: dict[str, Any] = {"id": entry["id"], "quantity": name, "limit": requirements.limit_text(entry)}
    if "note" in entry:
        row["note"] = entry["note"]
    kind = QUANTITIES.get(name)
    if kind is None:
        return _unchecked(row, f"this version of codev-mcp cannot measure {name!r}")
    if reason := _out_of_date(entry, lens.now):
        return _unchecked(row, reason)
    found, missing = _measured(lens, entry)
    judged = [(*judge(entry, value), value, where, extra) for value, where, extra in found]
    met, margin, value, where, extra = min(judged, key=lambda j: j[:2], default=(True, 0.0, 0.0, {}, {}))
    if met and missing:
        return {**row, "status": "not_checked", "not_checked": missing}
    row.update(status="pass" if met else "fail", value=value, margin=float(f"{margin:.6g}"), **extra)
    if where:
        row["worst"] = where
    if met and margin < 0:
        row["at_limit"] = True
    if missing:
        row["not_checked"] = missing
    return row


def _unchecked(row: dict[str, Any], reason: str) -> dict[str, Any]:
    return {**row, "status": "not_checked", "not_checked": [{"reason": reason}]}


def _verdict(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {s: sum(r["status"] == s for r in rows) for s in ("pass", "fail", "not_checked")}
    return {"verdict": "fail" if counts["fail"] else "incomplete" if counts["not_checked"] else "pass", "counts": counts}


def examine(ops: Ops, sheet: dict[str, Any], copy: Path) -> dict[str, Any]:
    """The lens in the session against a spec sheet, with what there is to say about it in ``remarks``."""
    lens = _Lens(ops, copy)
    entries = sheet["requirements"]
    rows = [_judge_entry(lens, e) for e in entries]
    title = requirements.title_of(ops)
    remarks = []
    if title != sheet["lens"]:
        remarks.append(f"This lens is titled {title!r}, and the requirements were recorded for {sheet['lens']!r}.")
    changes = dict.fromkeys(c for e in entries if e["quantity"] in QUANTITIES for c in _changes(e, lens.now))
    if changes:
        remarks.append("Since the requirements were recorded, " + "; ".join(changes) + ". The values are for the lens "
                       "as it is now. If it is another lens with the same title, these are not its requirements.")
    remarks += dict.fromkeys(lens.warnings)
    efl, errors, _ = ops.soft(lambda: ops.eva("(EFL)"))
    about = {"title": title, "surfaces": int(ops.cv.SurfaceCount), "efl": None if errors else efl}
    return {"lens": about, **_verdict(rows), "requirements": rows, "remarks": remarks}


def examine_own(engine: CodeVEngine, ops: Ops, copy: Path) -> dict[str, Any] | None:
    """The session's lens against the spec sheet of its own title, inside an existing COM call; None if it has none."""
    try:
        sheet = requirements.sheet_of(engine, requirements.title_of(ops))
    except SheetError:
        return None
    if not sheet["requirements"]:
        return None
    try:
        return {"spec_sheet": sheet["lens"], **examine(ops, sheet, copy)}
    except LensChanged as exc:
        raise RuntimeError(exc.result["error_detail"]) from None


# -- the tools -------------------------------------------------------------------


def check(engine: CodeVEngine, lens: str | None = None) -> dict:
    copy = snapshots.attempt_copy(engine, "before-check")

    def fn(ops: Ops) -> dict:
        try:
            sheet = requirements.sheet_of(engine, lens if lens is not None else requirements.title_of(ops))
        except SheetError as exc:
            return {"ok": False, "error_detail": str(exc)}
        try:
            out = examine(ops, sheet, copy)
        except LensChanged as exc:
            return exc.result
        for text in out.pop("remarks"):
            ops.warn(text)
        return {"spec_sheet": sheet["lens"], **out, "note": NOTE}

    return snapshots.name_copy(engine.with_ops(fn, _deadline(engine)), copy)


def _deadline(engine: CodeVEngine) -> float:
    return BUDGET_S + engine.call_deadline_s


def compare(engine: CodeVEngine, labels: list[str], include_current: bool = True, lens: str | None = None) -> dict:
    """The same requirements on several versions of a lens. The session's lens is put back after each one."""
    try:
        listed = snapshots.titles(engine, labels)
    except (snapshots.IndexUnreadable, ValueError) as exc:
        return {"ok": False, "error_detail": str(exc)}
    if len(listed) + include_current < 2:
        return {"ok": False, "error_detail": "A comparison needs at least two versions: name snapshots (see "
                "list_snapshots), with or without the current lens. For one version use check_requirements."}
    titles = dict(listed)
    if include_current:
        r = engine.with_ops(lambda ops: {"title": requirements.title_of(ops)})
        if not r["ok"]:
            return r
        titles[CURRENT] = r["title"]
    known = {t for t in titles.values() if t is not None}
    if lens is None and len(known) != 1:
        return {"ok": False, "error_detail": "These versions do not have one title, so they may be different lenses: "
                + "; ".join(f"{k} is {v!r}" for k, v in titles.items()) + ". Ask the user; if they are versions of one "
                "lens, name in `lens` the title its requirements are recorded under."}
    try:
        sheet = requirements.sheet_of(engine, lens if lens is not None else known.pop())
    except SheetError as exc:
        return {"ok": False, "error_detail": str(exc)}

    copy = snapshots.attempt_copy(engine, "before-check")

    def examine_current(ops: Ops) -> dict:
        try:
            return examine(ops, sheet, copy)
        except LensChanged as exc:
            return exc.result

    results: dict[str, dict] = {}
    for version in ([CURRENT] if include_current else []) + list(listed):
        if version == CURRENT:
            r = snapshots.name_copy(engine.with_ops(examine_current, _deadline(engine)), copy)
        else:
            r = on_snapshot(engine, version, lambda ops: _examine_version(ops, sheet, copy, strict=lens is None))
            copy.unlink(missing_ok=True)  # of a snapshot, which is still there
        if not r["ok"]:
            return {**r, "error_detail": f"{version}: {r.get('error_detail') or r.get('exception') or r['errors']}"}
        results[version] = {**_failed_version(sheet, r["failed"]), "warnings": r["warnings"]} if "failed" in r else r
    return {"ok": True, "spec_sheet": sheet["lens"], **_side_by_side(sheet, results), "note": NOTE,
            "warnings": [f"{v}: {t}" for v, r in results.items() for t in dict.fromkeys(r["remarks"] + r["warnings"])]}


def _examine_version(ops: Ops, sheet: dict[str, Any], copy: Path, strict: bool) -> dict[str, Any]:
    title = requirements.title_of(ops)
    if strict and title != sheet["lens"]:  # not known before: the snapshot index had lost it
        return {"failed": f"the snapshot holds a lens titled {title!r}, not {sheet['lens']!r}"}
    return examine(ops, sheet, copy)


def _failed_version(sheet: dict[str, Any], reason: str) -> dict[str, Any]:
    rows = [_unchecked({"id": e["id"], "quantity": e["quantity"], "limit": requirements.limit_text(e)}, reason)
            for e in sheet["requirements"]]
    return {"lens": None, **_verdict(rows), "requirements": rows, "remarks": [], "error": reason}


def on_snapshot(engine: CodeVEngine, label: str, examine: Callable[[Ops], dict]) -> dict:
    """Run ``examine`` with a snapshot in the session, then put the session's own lens back, in one COM call."""
    folder = requirements.folder(engine)
    folder.mkdir(parents=True, exist_ok=True)
    copy = snapshots.work_copy(folder, "before-compare")

    def fn(ops: Ops) -> dict:
        own = snapshots.fingerprint(ops)
        r = ops.cmd(f'sav "{copy}"')
        if r["errors"] or not copy.is_file():
            return {"ok": False, "error_detail": "Could not save a copy of the current lens, so nothing was changed."}
        try:
            restored, errors, warnings = ops.soft(lambda: snapshots.restore_in(engine, ops, label))
            for text in warnings:
                ops.warn(text)
            if errors or not restored.get("ok", True):
                reason = (restored or {}).get("error_detail") or "; ".join(errors)
                out = {"failed": f"the snapshot could not be restored as it was saved: {reason}"}
            else:
                out = examine(ops)
        except Exception as exc:
            out = {"failed": f"it could not be checked: {type(exc).__name__}: {exc}"}
        try:
            problem = snapshots.put_back(ops, copy, own)
        except Exception as exc:
            problem = {"errors": [f"{type(exc).__name__}: {exc}"]}
        if problem:
            return {"ok": False, "error_detail": "The lens you had could not be put back after looking at this snapshot. "
                    f"A copy of it is in {copy}: open it with open_lens.", **problem, "copy": str(copy)}
        copy.unlink(missing_ok=True)
        return out

    r = engine.with_ops(fn, _deadline(engine))
    if not r["ok"] and copy.is_file():
        r.setdefault("copy", str(copy))  # also when CODE V hung or stopped, and the lens went with it
    return r


def _side_by_side(sheet: dict[str, Any], results: dict[str, dict]) -> dict[str, Any]:
    versions = []
    for version, r in results.items():
        about = r["lens"] or {"title": None}
        versions.append({"version": version, "title": about["title"], "verdict": r["verdict"], "counts": r["counts"],
                         **({"error": r["error"]} if "error" in r else {})})
    rows = []
    for i, entry in enumerate(sheet["requirements"]):
        cells = {v: {k: x for k, x in r["requirements"][i].items() if k not in ("id", "quantity", "limit", "note")}
                 for v, r in results.items()}
        row = {k: x for k, x in requirements.public(entry).items() if k in ("id", "quantity", "limit", "note")}
        rows.append({**row, "results": cells, "best": _best(cells)})
    return {"versions": versions, "requirements": rows}


def _best(cells: dict[str, dict]) -> str | None:
    """The version with the largest margin; None if fewer than two were measured, or on a tie."""
    ranked = sorted(((c["margin"], v) for v, c in cells.items() if "margin" in c), reverse=True)
    if len(ranked) < 2 or requirements.same(ranked[0][0], ranked[1][0]):
        return None
    return ranked[0][1]
