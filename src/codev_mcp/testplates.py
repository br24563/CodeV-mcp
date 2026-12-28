"""Fit a lens's radii to a list of test plates, with CODE V's own option (TES).

TES needs the records that a run of AUT leaves. It then puts one variable
radius after another on the plate nearest to it, and runs AUT in between with
what is still variable, under the constraints TES itself was given: those of
the AUT before it do not carry over. What it does without asking is kept from
it here (measured on 2025.03):

- It fits the base radius of an asphere, a zoomed radius at position 1 only,
  and coupled radii one by one. SKI leaves those out; they go on varying.
- It takes back a fit that raises the error function by more than a few per
  cent, does not come back to that surface, and ends without an error. So it
  is run again for what is left, and if it refuses every plate then, the one
  that costs least is taken all the same and reported (``codev_refused``).
- It keeps its working copy in a file named after the second it started
  (tes54170.len), so two sessions in one folder can bring back each other's
  lens. Whatever did not vary must therefore be the same afterwards.

Every radius is then read back and must be on a plate. The list comes from a
file; only its radii are passed on to CODE V.
"""

from __future__ import annotations

import csv
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codev_mcp import analyses, compliance, edits, optimize, shapes, snapshots, terms, thickness, variables, zooms
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.zooms import Key

UNITS = {"mm": ("M", 1.0), "cm": ("C", 10.0), "in": ("I", 25.4)}  # CODE V's letter, and millimetres in one
FRINGE_MM = 546.074e-6 / 2  # sag for one fringe at the mercury e line
ON_PLATE = 1e-7  # of the radius
_RAYS = re.compile(r"Total reflection|[Rr]ay|TIR|missed surface")  # trouble that a trial of TES can have and get over
FAR = 5.0  # per cent: a radius that moved more than this was not only fitted, the lens was optimized into another one
MAX_BYTES = 5_000_000  # the longest list that ships with CODE V has 0.7 MB
BUDGET_S = 480.0  # for all runs of AUT and TES; the double Gauss takes 15 s
RUN_S = 240  # for one of them
NOTE = ("Every radius in fitted was read back on its plate, and no longer varies. radius_before is the lens as it was: between two "
        "fits CODE V optimizes what is still variable, so a radius can end on another plate than the one nearest to it at first. "
        "change_fringes is how far that moved the surface at at_semi_diameter, in fringes of 546.1 nm (positive: its sag grew "
        "toward +z); it is not a tolerance. CODE V matches radii only: whether a plate covers the diameter, is still in "
        "the shop and exists for both the convex and the concave side is for the shop to confirm. Aspheres, zoomed, coupled and "
        "solved radii are not fitted (left_alone).")
_RADIUS_PICKUPS = ("RDY", "CUY", "PRO")
_UNIT_WORDS = {"m": "mm", "mm": "mm", "c": "cm", "cm": "cm", "i": "in", "in": "in"}


@dataclass
class Plate:
    radius: float
    label: str = ""


@dataclass
class PlateList:
    title: str = ""
    units: str | None = None
    plates: list[Plate] = field(default_factory=list)

    def nearest(self, radius: float, scale: float) -> Plate | None:
        """The plate that a radius in lens units is on, or None. ``scale`` is lens units in one unit of the list."""
        close = min(self.plates, key=lambda p: abs(p.radius * scale - abs(radius)))
        return close if abs(close.radius * scale - abs(radius)) <= ON_PLATE * abs(radius) else None


# -- the list --------------------------------------------------------------------


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def parse(text: str) -> PlateList:
    """A list of radii: one per line with anything after it, a table with a column called radius, or CODE V's PLATES format.

    The sign of a radius is dropped, as a plate is a pair of one convex and
    one concave glass. Raises ValueError with the line that cannot be read.
    """
    out, column, by_radius = PlateList(), None, {}
    lines = text.lstrip("\ufeff").splitlines()
    delimiter = max("\t;,", key=lambda d: sum(d in line for line in lines))
    delimiter = delimiter if any(delimiter in line for line in lines) else None
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line or line[0] in "!#" or line.upper() == "END":
            continue
        if m := re.match(r"PLA\w*\s+(MM|CM|IN|M|C|I)\b\s*(.*)", line, re.IGNORECASE):
            out.units, out.title, delimiter = _UNIT_WORDS[m[1].lower()], m[2].strip().strip("'\""), None
            continue
        line, _, comment = line.partition("!")
        cells = [c.strip() for c in (next(csv.reader([line], delimiter=delimiter)) if delimiter else line.split(None, 1))]
        if column is None:
            named = next((i for i, c in enumerate(cells) if re.match(r"radius\b", c, re.IGNORECASE)), None)
            column = named if named is not None else 0
            if _number(cells[column]) is None:  # headings
                if unit := re.search(r"[(\[ ](mm|cm|in)\b", cells[column], re.IGNORECASE):
                    out.units = unit[1].lower()
                column = named
                continue
        radius = _number(cells[column]) if column < len(cells) else None
        if radius is None or radius == 0 or not math.isfinite(radius):
            raise ValueError(f"line {number} of the list, {line.strip()[:60]!r}, has no radius other than 0"
                             + (f" in column {column + 1}." if delimiter else " at its start."))
        words = " ".join(c for i, c in enumerate(cells) if i != column and c)
        label = " ".join(w for w in (words, comment.split("!")[0].strip()) if w)
        plate = by_radius.setdefault(abs(radius), Plate(abs(radius)))
        plate.label = " / ".join(dict.fromkeys(w for w in (plate.label, label) if w))
    out.plates = list(by_radius.values())
    if not out.plates:
        raise ValueError("the list has no radii.")
    return out


def shipped(name: str, install: Path | None) -> tuple[Path | None, list[str]]:
    """The file of a list that comes with CODE V, by its name, and the names there are."""
    folder = install / "plate" if install else None
    if folder is None or not folder.is_dir():
        return None, []
    names = {p.stem.lower(): p for p in folder.glob("*.seq")}
    return names.get(name.strip().lower()), sorted(names)


def is_shipped(path: Path, install: Path | None) -> bool:
    """Whether a file belongs to the CODE V install, however its path is written."""
    return install is not None and path.resolve().is_relative_to(install.resolve())


def load(path: Path) -> PlateList:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"the file is larger than {MAX_BYTES // 1_000_000} MB, too large for a list of test plates.")
    return parse(path.read_text(encoding="utf-8", errors="replace"))


# -- what can be fitted ------------------------------------------------------------


@dataclass
class _Plan:
    fit: list[int]
    placed: list[dict[str, Any]]  # on a plate already
    left: list[dict[str, Any]]
    followers: dict[int, str]  # surface -> CODE V's line for the pickup
    skip: list[int]  # vary, and must not be fitted
    others_vary: bool


class Refused(Exception):
    pass


def _plan(ops: Ops, folder: str, lens: thickness._Surfaces, wanted: list[int] | None, listed: PlateList, scale: float) -> _Plan:
    text = variables.write(ops, folder)
    codes = variables._control_codes(text, lens.last + 1)
    surfaces, zoomed = shapes.read(ops, folder, text), zooms.read(ops, folder, text)
    radius_code = {int(k[1][1:]): v[0] for k, v in codes.items() if k[0] == "CCY" and k[1][:1] == "S"}
    varies = {s for s, values in radius_code.items() if any(v != variables.FROZEN for v in values)}
    radii = {s: float(ops.eva(f"(RDY S{s})")) for s in range(1, lens.last)}
    plan = _Plan([], [], [], {}, [], any(v != variables.FROZEN for k, (values, _) in codes.items() if k[0] != "CCY" for v in values))
    if wanted is not None and (outside := [s for s in wanted if s not in radii]):
        raise Refused(f"There is no lens surface {outside[0]}: they go from 1 to {lens.last - 1}.")
    refused = []
    for s, radius in radii.items():
        line = next((x for (item, _), x in surfaces[s].pickups.items() if item in _RADIUS_PICKUPS), None)
        reason = _reason(ops, lens, surfaces[s], s, radius, zoomed, radius_code.get(s, []), line)
        if reason == "air":
            if s not in (wanted or []):
                plan.skip += [s] if s in varies else []
                continue
            reason = "it is a surface in air, no side of an element"
        if reason and line and surfaces[s].kind == "SPH":
            plan.followers[s] = line
        elif reason:
            plan.left.append({"surface": s, "radius": radius, "reason": reason})
        elif wanted is not None and s not in wanted:
            plan.left.append({"surface": s, "radius": radius, "reason": "not among the surfaces named"})
        elif plate := listed.nearest(radius, scale):
            plan.placed.append({"surface": s, "radius": radius, "plate": plate.label})
            continue
        else:
            plan.fit.append(s)
            continue
        plan.skip += [s] if s in varies else []
        if reason and s in (wanted or []):
            refused.append(f"surface {s}: {reason}")
    if refused:
        raise Refused("These radii cannot be fitted to a test plate: " + "; ".join(refused) + ".")
    for s in plan.fit:
        touching = s + 1 in plan.fit and math.isclose(radii[s], radii[s + 1], rel_tol=1e-6)
        if touching and abs(float(ops.eva(f"(THI S{s})"))) * thickness.UNITS_MM.get(lens._text("(DIM)"), 1.0) < thickness.CEMENT:
            raise Refused(f"surfaces {s} and {s + 1} touch and have one radius, as where two elements are cemented, and each would get a "
                          f"plate of its own. Have one follow the other first: PIK RDY S{s + 1} S{s}, with run_command.")
    if not plan.fit and not plan.placed:
        raise Refused("No radius of this lens can be fitted to a test plate. " + "; ".join(
            f"surface {x['surface']}: {x['reason']}" for x in plan.left) + ".")
    return plan


def _reason(ops: Ops, lens: thickness._Surfaces, surface: shapes.Surface, s: int, radius: float, zoomed: dict, codes: list[int],
            pickup: str | None) -> str | None:
    """Why this radius gets no plate; "air" for a surface that is no side of an element."""
    if not (lens.solid(s) or lens.solid(s - 1) or lens.reflects[s]):
        return "air"
    if surface.kind != "SPH":
        return (f"it is not a sphere ({terms.NAMES.get(surface.kind, surface.kind).replace('_', ' ')}), so no plate tests it. "
                "Its base radius varies only if it did before")
    if Key("radius", "surface", s) in zoomed:
        return "its radius is zoomed, and CODE V fits the one at zoom position 1 only"
    if abs(radius) >= edits.FLAT:
        return "it is flat"
    if pickup:
        return f"it follows another surface ({pickup})"
    if solve := edits._solve(ops, "CUY", s):
        return f"its radius is held by a solve ({solve}), so it moves with the rest of the lens"
    if any(c not in (0, variables.FROZEN) for c in codes):
        return ("its radius is coupled to others, and CODE V would give each its own plate. To keep them alike, have one follow the "
                "other with a pickup instead")
    return None


# -- fitting -----------------------------------------------------------------------


def passes(listing: str) -> list[dict[str, Any]]:
    """What TES did, from its listing: each fit with the error function after it, and whether TES took it back."""
    out: list[dict[str, Any]] = []
    kept: float | None = None  # the error function of the lens as it was before a fit
    row = re.compile(r"^ +(\d+) +(-?\d+\.\d+)\s*$")
    before = None
    for line in listing.splitlines():
        if re.match(r"\s*PASS NUMBER\s+\d+", line):
            before = kept
        elif (m := row.match(line)) and not (out and out[-1]["surface"] == int(m[1]) and "error_function" not in out[-1]):
            out.append({"surface": int(m[1]), "radius": float(m[2]), "refused": False, "before": before})
        elif m := re.match(r"\s*ERROR FUNCTION =\s+([\d.]+)", line):
            kept = float(m[1])
            if out:
                out[-1].setdefault("error_function", kept)
        elif re.search(r"File tes\S*\.len has been restored", line) and out:
            out[-1]["refused"] = True
        elif m := re.match(r"\s*Error function:\s+([\d.]+E[+-]\d+)", line):
            kept = float(m[1])
            if out and out[-1]["refused"]:
                out[-1]["before"] = kept
    return out


class _Fitting:
    """Runs AUT and TES until every radius of the plan is on a plate."""

    def __init__(self, ops: Ops, file: Path, plan: _Plan, listed: PlateList, scale: float, command: str) -> None:
        self.ops, self.plan, self.listed, self.scale, self.command = ops, plan, listed, scale, command
        self.file = file
        self.until = time.monotonic() + BUDGET_S
        self.refused: dict[int, dict[str, Any]] = {}
        self.trouble: list[str] = []

    def _run(self, text: str) -> str:
        left = self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"The fitting took more than {BUDGET_S:g} s. Fit fewer surfaces at a time, or allow fewer cycles.")

        def run() -> str:
            try:
                return self.ops.cmd(text, timeout_s=min(RUN_S, left + 1))["output"]
            finally:
                self.ops.held_warnings()

        listing, errors, warnings = self.ops.soft(run)
        errors = list(dict.fromkeys(" ".join(e.split()) for e in errors))
        for w in dict.fromkeys(warnings):
            self.ops.warn(w)
        if listing is None or not all(_RAYS.search(e) for e in errors):
            raise RuntimeError(f"CODE V reported an error during {text[:3]}: " + "; ".join(errors) + ".")
        self.trouble += [e.removeprefix("Error: ") for e in errors if e.removeprefix("Error: ") not in self.trouble]
        return listing

    def run(self) -> None:
        for s in self.plan.fit:
            self.ops.cmd(f"CCY S{s} 0")
        for row in self.plan.placed:
            self.ops.cmd(f"CCY S{row['surface']} 100")
        settings = self.command.removeprefix("AUT; ").removesuffix("; GO")
        skip = "".join(f"SKI S{s}; " for s in self.plan.skip)
        left = list(self.plan.fit)
        while left:
            self._run(self.command)
            tried = passes(self._run(f'TES; {skip}{settings}; IN "{self.file}"; GO'))
            accepted = {t["surface"] for t in tried if not t["refused"]}
            still = [s for s in left if s not in accepted]
            if len(still) == len(left):
                offers = [t for t in tried if t["surface"] in still and "error_function" in t]
                if not offers:
                    raise RuntimeError(f"CODE V found no plate for the radius of surface {still[0]}.")
                best = min(offers, key=lambda t: t["error_function"])
                s = best["surface"]
                size = min((p.radius * self.scale for p in self.listed.plates), key=lambda r: abs(r - abs(best["radius"])))
                self.ops.cmd(f"RDY S{s} {math.copysign(size, best['radius']):.15g}")
                self.ops.cmd(f"CCY S{s} 100")
                self.refused[s] = {"error_function": {"without": best["before"], "with": best["error_function"]}}
                still.remove(s)
                if not still and (self.plan.others_vary or self.plan.skip):
                    self._run(self.command)
            left = still
        for s in self.plan.fit:
            self.ops.cmd(f"CCY S{s} 100")


def _spots(ops: Ops, active: list[int]) -> list[dict[str, Any]]:
    """Focal length and RMS spot diameters at each zoom position; None where CODE V has none."""
    rows = []
    for z in active:
        found, _, _ = ops.soft(lambda: analyses.rms_spot_in(ops, z, None))
        rows.append({**({"zoom": z} if ops.cv.ZoomCount > 1 else {}), "efl": ops.soft(lambda: ops.eva(f"(EFL Z{z})"))[0],
                     "rms_spot_diameter": [r.get("rms_spot_diameter") for r in (found or {}).get("results", [])]})
    return rows


def _growth(before: list[dict], after: list[dict]) -> float | None:
    """How much the largest spot of all fields and zoom positions grew, in per cent."""
    largest = []
    for rows in (before, after):
        spots = [v for row in rows for v in row["rms_spot_diameter"]]
        if not spots or None in spots:
            return None
        largest.append(max(spots))
    return round(100 * (largest[1] / largest[0] - 1), 4) if largest[0] else None


def _fringes(lens: thickness._Surfaces, s: int) -> tuple[float | None, float | None]:
    """The clear semi-diameter of a surface, and its sag there in fringes."""
    height, _ = lens.clear(s)
    sag = lens.sag(s, height) if height else None
    return height, None if sag is None else sag * thickness.UNITS_MM.get(lens._text("(DIM)"), 1.0) / FRINGE_MM


def fit(engine: CodeVEngine, listed: PlateList, about: dict[str, Any], units: str | None, surfaces: list[int] | None,
        aut: dict[str, Any], max_spot_growth_percent: float | None, keep_requirements: bool) -> dict:
    """See the tool. ``about`` says where the list is from, ``aut`` holds the arguments of optimize.build_command."""
    if units and listed.units and units != listed.units:
        return {"ok": False, "error_detail": f"The list says that its radii are in {listed.units}, not {units}."}
    if max_spot_growth_percent is not None and not 0 <= max_spot_growth_percent < math.inf:
        return {"ok": False, "error_detail": "max_spot_growth_percent must be 0 or more."}
    try:
        command, constraints = optimize.build_command(**aut)
    except ValueError as exc:
        return {"ok": False, "error_detail": str(exc)}
    copy, measured = snapshots.attempt_copy(engine, "before-plates"), snapshots.attempt_copy(engine, "before-check")
    file = snapshots.work_copy(Path(engine.start_dir), "plates").with_suffix(".seq")

    def fn(ops: Ops) -> dict:
        active = thickness.active_zooms(ops)
        lens = thickness._Surfaces(ops, active)
        lens_unit = lens._text("(DIM)")
        unit = units or listed.units or next((u for u, (letter, _) in UNITS.items() if letter == lens_unit), "mm")
        scale = UNITS[unit][1] / thickness.UNITS_MM.get(lens_unit, 1.0)
        about.update(units=unit, count=len(listed.plates))
        if not units and not listed.units:
            about["units_from"] = "the lens, as the list does not say"
        try:
            plan = thickness.quietly(ops, lambda: _catch(lambda: _plan(ops, engine.start_dir, lens, surfaces, listed, scale)))
        except RuntimeError as exc:
            return {"ok": False, "error_detail": str(exc)}
        if isinstance(plan, Refused):
            return {"ok": False, "error_detail": f"{plan} Nothing was changed."}
        out: dict[str, Any] = {"plates": about, "fitted": [], "followers": [], "already_on_a_plate": plan.placed, "left_alone": plan.left}
        if not plan.fit:
            return {**out, "note": "Every radius that can be fitted is on a plate of this list already. Nothing was changed."}
        radii = {s: float(ops.eva(f"(RDY S{s})")) for s in (*plan.fit, *plan.followers)}
        varying = variables.read(ops, engine.start_dir)
        others = {label: item for v in varying["variables"] + varying["coupled"] if (v["parameter"], v.get("surface")) not in
                  {("radius", s) for s in plan.fit} for label, item in variables.value_items(v).items()}
        values = {label: ops.soft(lambda: ops.eva(item))[0] for label, item in others.items()}
        held = _held(ops, others)
        sags = thickness.quietly(ops, lambda: {s: _fringes(lens, s) for s in plan.fit})
        spots = _spots(ops, active)
        sheet = compliance.examine_own(engine, ops, measured)
        snap = snapshots.save_in(engine, ops, snapshots.auto_label(), "before fit_test_plates", True)
        if not snap.get("ok", True):
            return {"ok": False, "error_detail": "The snapshot failed, so nothing was changed.", "snapshot": snap}

        def change() -> dict:
            letter = UNITS[unit][0]
            file.write_text(f"PLATES {letter * 2 if letter == 'M' else letter} 'codev-mcp'\n"
                            + "".join(f"{p.radius:.12g}\n" for p in listed.plates) + "END\n", encoding="ascii")
            fitting = _Fitting(ops, file, plan, listed, scale, command)
            try:
                fitting.run()
            finally:
                file.unlink(missing_ok=True)
            return report(fitting)

        def report(fitting: _Fitting) -> dict:
            if mixed := [k for k, v in _held(ops, others).items() if v != held.get(k)] or held.keys() - _held(ops, others).keys():
                return {**out, "ok": False, "error_detail": f"{', '.join(sorted(mixed)[:5])} changed, though nothing should have moved "
                        "it. Another CODE V session that fits test plates in the same folder at the same moment can do that: try again."}
            if fitting.trouble:
                ops.warn("CODE V met this while it tried plates, and went on from the lens before it: " + "; ".join(fitting.trouble) + ".")
            now = thickness._Surfaces(ops, active)
            for s in plan.fit:
                radius = float(ops.eva(f"(RDY S{s})"))
                plate = listed.nearest(radius, scale)
                if plate is None:
                    return {**out, "ok": False, "error_detail": f"The radius of surface {s} reads back as {radius}, which is no plate "
                            "of the list."}
                height, there = sags[s]
                here = thickness.quietly(ops, lambda: {"sag": now.sag(s, height) if height else None})["sag"]
                change = None if there is None or here is None else round(
                    here * thickness.UNITS_MM.get(lens_unit, 1.0) / FRINGE_MM - there, 3)
                out["fitted"].append({
                    "surface": s, "radius_before": radii[s], "radius": radius, "change_percent": round(100 * (radius / radii[s] - 1), 4),
                    "change_fringes": change, "at_semi_diameter": height, "plate": plate.label,
                    **({"codev_refused": fitting.refused[s]} if s in fitting.refused else {})})
            for s, line in plan.followers.items():
                radius = float(ops.eva(f"(RDY S{s})"))
                plate = listed.nearest(radius, scale) if abs(radius) < edits.FLAT else None
                out["followers"].append({"surface": s, "radius_before": radii[s], "radius": radius,
                                         "plate": plate.label if plate else None, "follows": line})
                if plate is None:
                    ops.warn(f"The radius of surface {s} follows another one ({line}) and is on no plate of the list.")
            now_at = {label: ops.soft(lambda: ops.eva(item))[0] for label, item in others.items()}
            out["also_changed"] = [{"value": k, "before": v, "after": now_at[k]} for k, v in values.items() if v != now_at[k]]
            if far := [f["surface"] for f in out["fitted"] if abs(f["change_percent"]) > FAR]:
                ops.warn(f"The radius of surface {', '.join(map(str, far))} moved by more than {FAR:g}%, far from what fitting to a plate "
                         "takes. The lens was not at the optimum for this error function and these constraints, so optimizing between the "
                         "fits changed the design itself. Run optimize with the same settings first, and compare from there.")
            for row in out["left_alone"]:
                row["radius"] = float(ops.eva(f"(RDY S{row['surface']})"))
            if fitting.refused:
                names = ", ".join(map(str, sorted(fitting.refused)))
                ops.warn(f"CODE V refused every plate for surface{'s' if len(fitting.refused) > 1 else ''} {names}, because the error "
                         "function rose too much, and the plate that cost least was taken all the same. Compare the performance "
                         "before and after, or try a list with plates that lie closer together.")
            return judge()

        def judge() -> dict:
            after = _spots(ops, active)
            growth = _growth(spots, after)
            out["performance"] = {"before": spots, "after": after, "spot_growth_percent": growth}
            if constraints:
                out["constraints"] = optimize._constraint_values(ops, constraints)
                if unmet := [c for c in out["constraints"] if c.get("status") != "met"]:
                    ops.warn(f"{len(unmet)} constraint(s) not met or not readable once the radii are fixed: "
                             + ", ".join(f"{c['quantity']} {c['qualifiers']}".strip() for c in unmet) + ".")
            lost = []
            if sheet:
                now = compliance.examine_own(engine, ops, measured)
                passed = {r["id"] for r in sheet["requirements"] if r["status"] == "pass"}
                lost = [r["id"] for r in now["requirements"] if r["id"] in passed and r["status"] != "pass"]
                out["requirements"] = {"before": sheet, "after": now, "no_longer_met": lost}
            reasons = []
            if growth is None and None not in [v for row in spots for v in row["rms_spot_diameter"]]:
                return {**out, "ok": False, "error_detail": "CODE V cannot give a spot size for every field any more, though it could "
                        "before the fit: rays fail in the fitted lens."}
            if max_spot_growth_percent is not None:
                if growth is None:
                    reasons.append("the spot sizes before and after could not both be measured, so the limit on them cannot be judged")
                elif growth > max_spot_growth_percent:
                    reasons.append(f"the largest RMS spot grew by {growth:.4g}%, more than the {max_spot_growth_percent:g}% allowed")
            if keep_requirements and lost:
                reasons.append("these requirements were met and no longer are: " + ", ".join(lost))
            if reasons:
                return {**out, "ok": False, "error_detail": "The fitted lens is worse than allowed: " + "; ".join(reasons) + "."}
            return {**out, "snapshot": snap["label"], "note": NOTE + f" Undo with restore_snapshot('{snap['label']}')."}

        return snapshots.attempt(ops, copy, change)

    return snapshots.name_copy(engine.with_ops(fn, BUDGET_S + RUN_S + 2 * compliance.BUDGET_S), copy)


def _held(ops: Ops, varying: dict[str, str]) -> dict[str, Any]:
    """The title, glasses and thicknesses that no optimization should move. ``varying`` has the variables by label."""
    names = {" ".join(label.split()[:2]) for label in varying}
    solve = f"S{int(ops.cv.SurfaceCount) - 2} thickness"  # follows the paraxial image, if anything
    out = {"the title": str(ops.eva("(TIT)")), "the number of surfaces": int(ops.cv.SurfaceCount)}
    for s in range(1, int(ops.cv.SurfaceCount) - 1):
        for what, item in (("thickness", f"(THI S{s})"), ("glass", f"(GLA S{s})")):
            if (label := f"S{s} {what}") not in names and label != solve and not (what == "thickness" and edits._solve(ops, "THI", s)):
                out[label] = ops.eva(item)
    return out


def _catch(step: Any) -> Any:
    """The step's result, or the refusal it raised, as what runs it keeps only the text of an exception."""
    try:
        return step()
    except Refused as exc:
        return exc
