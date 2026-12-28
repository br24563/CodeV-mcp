"""The handoff report: what a manufacturer needs to know about the lens, on one page to print, and the prescription as a table.

One HTML file, which opens in any browser without a network and prints, with
the drawing inside it, and a CSV file beside it. Every number is one that a
tool of this server gives. What was not run is said to be so; nothing is
estimated. Tolerancing takes minutes, so the report does not run it: the
server remembers the last analysis and Monte Carlo of the running server
together with the lens they were for (``remember``), and the report shows
them only if the lens is still that one, statement for statement.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from codev_mcp import (__version__, analyses, compliance, manufacturability, plots, settings, snapshots, sysdata, terms, thickness, toldata,
                       variables, zooms)
from codev_mcp.edits import FLAT
from codev_mcp.engine import CodeVEngine, CodeVError, Ops, _is_lens_notice
from codev_mcp.sysdata import INFINITE

LABEL = "Design summary, not a certified drawing"
MARK = '<meta name="generator" content="codev-mcp'
PIXELS = 1800
SAGS = 5  # heights at which an asphere's sag is listed, for checking the equation against
ORDER = ("System", "Fields and wavelengths", "Layout", "Prescription", "Aspheres", "Decenters and tilts", "Zoom positions",
         "Elements and air gaps", "Tolerances", "Requirements", "Manufacturability", "Nominal image quality",
         "Expected as-built performance", "Monte Carlo yield")
_NOT_LENS = {"RDM", "LEN", "UID", "GO", "INI"}  # statements that say nothing about the lens itself
_APERTURES = {"REX", "REY", "ELX", "ELY", "ADX", "ADY", "ARO"}
SIGNS = ("The z axis runs along the light entering the lens, y is up in the drawing. A radius is positive when its centre of curvature lies "
         "toward +z of the surface. A thickness is the distance along z to the next surface; behind an odd number of mirrors the light runs "
         "toward -z and thicknesses are negative. The thickness of the image surface is a defocus: how far the image is taken from it. Clear diameters are twice the largest clear semi-diameter over all zoom positions.")
ASPHERE_SIGNS = ("Sag z at the radial height r, positive sag toward +z: z = c r^2 / (1 + sqrt(1 - (1 + K) c^2 r^2)) + the sum of the coefficients "
                 "times their powers of r, with c = 1 / radius and K the conic constant (0 sphere, -1 parabola). Coefficients are for r and z in "
                 "{units}, with every digit CODE V has. Forbes types (qbfs, qcon) use their normalization radius instead of powers of r. The sags "
                 "are CODE V's, to check a transfer of the coefficients against.")
TILT_SIGNS = ("Decenters come first, in {units}, then tilts in degrees, in the order alpha, beta, gamma. Positive alpha tilts the surface's +z axis "
              "toward +y, positive beta toward -x, positive gamma turns +x toward +y. basic: the surfaces behind follow. decenter and return: they do "
              "not. bend: they follow the reflected axis (a fold mirror). reverse: undoes a basic one. return: back in line with an earlier surface.")
NOT_COVERED = ("This summary holds what is in the CODE V lens and what was calculated from it. Not in it, and to be agreed with the manufacturer: "
               "coatings, surface quality (scratch and dig), surface roughness, glass grades (homogeneity, bubbles, striae), melt data, bevels and "
               "protective chamfers, cement, blackening, mounting, and test methods.")
TOLERANCE_NAMES = {
    "DLR": "radius", "DLF": "power, as fit to the test plate", "DLC": "curvature", "CYD": "cylindrical irregularity",
    "CYN": "cylindrical irregularity", "IRR": "irregularity", "DLT": "thickness or air space", "DLN": "refractive index", "DLV": "V-number",
    "TRX": "surface tilt, total indicated runout", "TRY": "surface tilt, total indicated runout", "TIR": "total indicated runout",
    "DLX": "surface displacement along x", "DLY": "surface displacement along y", "DLZ": "displacement along z", "DLA": "surface tilt alpha",
    "DLB": "surface tilt beta", "DLG": "surface tilt gamma", "DSX": "group decenter along x", "DSY": "group decenter along y",
    "DSZ": "group displacement along z", "BTX": "group tilt", "BTY": "group tilt", "BTI": "group tilt", "RLX": "group roll", "RLY": "group roll",
}


# -- what was run for this lens --------------------------------------------------------

_runs: dict[str, dict[str, Any]] = {}  # "tolerances" or "monte carlo" -> the lens, the time and the result


def state(ops: Ops, folder: str) -> str:
    """A fingerprint of everything that is in the lens but its control codes, tolerances included."""
    text = variables.write(ops, folder)
    kept = [f"{at} {' '.join(words)} {zoomed}" for at, words, zoomed in variables.statements(text, int(ops.cv.SurfaceCount))
            if words[0] not in _NOT_LENS and not variables.is_code(words[0])]
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()[:16]


def remember(engine: CodeVEngine, kind: str, result: dict[str, Any]) -> None:
    """Keep the result of a finished tolerancing run for a report, with the lens it is for. Never changes the result."""
    if not result.get("ok") or result.get("executing") or not result.get("fields") or result.get("mode") == "inverse":
        return
    r = engine.with_ops(lambda ops: {"state": ops.soft(lambda: state(ops, engine.start_dir))[0]})
    if r.get("state"):
        _runs[kind] = {"state": r["state"], "at": time.strftime("%Y-%m-%d %H:%M"), "result": result}


def forget() -> None:
    _runs.clear()


# -- measuring ---------------------------------------------------------------------------


class _Unwritten(Exception):
    pass


def _details(ops: Ops, folder: str) -> dict[str, Any]:
    """What the surface table does not have: clear diameters over all zoom positions, indices, sags, other apertures."""
    active = thickness.active_zooms(ops)
    lens = thickness._Surfaces(ops, active)
    text = variables.write(ops, folder)
    count, waves = int(ops.cv.SurfaceCount), int(ops.cv.WavelengthCount)
    others: dict[int, list[str]] = {}
    off_axis: dict[int, float] = {}
    for at, words, zoomed in variables.statements(text, count):
        words = [w for w in words if not w.startswith("L'")]  # a label, such as the one SET gives its apertures
        if at and not zoomed and (words[0] in _APERTURES or words[0] == "CIR" and len(words) > 2 and "EDG" not in words):
            size = _float(words[-1])
            others.setdefault(int(at[1:]), []).append(" ".join([*words[:-1], words[-1] if size is None else _n(size, 8)]))
            if words[0] in ("ADX", "ADY") and size is not None:
                off_axis[int(at[1:])] = math.hypot(off_axis.get(int(at[1:]), 0.0), size)
    rows = []
    for s in range(count):
        row: dict[str, Any] = {"other_apertures": others.get(s, [])}
        if 0 < s < count - 1:
            row["clear"], row["clear_problem"] = lens.clear(s)
            shaped = any(text.startswith(("REX", "REY", "ELX", "ELY")) for text in row["other_apertures"])
            row["clear_from"] = "other aperture" if shaped else lens.aperture_kind(s)
            row["edge_aperture"] = lens.edge_aperture(s) or None
            if lens.solid(s) and not lens.reflects[s]:
                row["indices"] = [lens.number(f"(IND S{s} W{w})")[0] for w in range(1, waves + 1)]
            if row["clear"] and lens._text(f"(TYP SUR S{s})") in thickness.ROTATIONAL[1:]:
                reach = row["clear"] + off_axis.get(s, 0.0)  # of the part in use, which can lie off the axis
                heights = [reach * k / SAGS for k in range(1, SAGS + 1)]
                row["sags"] = [(h, lens.sag(s, h)) for h in heights]
        rows.append(row)
    return {"surfaces": rows}


def _float(word: str) -> float | None:
    try:
        return float(word)
    except ValueError:
        return None


def _nominal(ops: Ops) -> list[dict[str, Any]]:
    rows = []
    for z in thickness.active_zooms(ops):
        spots = ops.soft(lambda: analyses.rms_spot_in(ops, z, None))[0] or {}
        waves = ops.soft(lambda: analyses.wavefront_error_in(ops, z, 0, 0, False, None, False))[0] or {}
        waves_of = {r["field"]: r for r in waves.get("results", [])}
        rows += [{"zoom": z, "field": r["field"], "spot": r.get("rms_spot_diameter"), "wavefront": waves_of.get(r["field"], {}).get("rms_waves")}
                 for r in spots.get("results", [])]
    return rows


def collect(engine: CodeVEngine, table: Callable[[], dict], limits: dict[str, float | None]) -> dict[str, Any]:
    """Everything the report shows, each part from the tool that gives it. Raises _Unwritten if there is no lens to report on."""
    def must(r: dict, what: str) -> dict:
        if not r.get("ok", True):
            raise _Unwritten(f"{what} could not be read: {r.get('error_detail') or r.get('exception') or '; '.join(r.get('errors', []))}")
        return r

    started = must(engine.start(), "CODE V")

    def look(ops: Ops) -> dict:
        found = thickness.quietly(ops, lambda: _details(ops, engine.start_dir))
        label = f"handoff-{time.strftime('%Y%m%d-%H%M%S')}"
        saved = snapshots.save_in(engine, ops, label, "the lens of a handoff report", True)
        if not saved.get("ok", True):
            return saved
        # CODE V says which glasses are discontinued when it loads a lens, so have it load the one it has.
        said = ops.soft(lambda: ops.cmd(f'res "{saved["path"]}"'))[2] + ops.soft(ops.held_warnings)[2]
        notices = list(dict.fromkeys(" ".join(w.split()).removeprefix("Warning: ") for w in said if _is_lens_notice(w)))
        return {**found, "notices": notices, "state": state(ops, engine.start_dir), "snapshot": label, "title": str(ops.eva("(TIT)")),
                "first_order": zooms.first_order(ops), "titles": zooms.titles(ops, None)}

    data = {"codev": str(started["version"]), "details": must(engine.with_ops(look), "The lens")}
    data["system"] = must(sysdata.get_system_data(engine), "The system data")
    data["table"] = must(table(), "The surface table")["surfaces"]
    data["layout"] = plots.render(engine, "layout", None, PIXELS)
    data["tolerances"] = toldata.list_tolerances(engine)
    data["requirements"] = compliance.check(engine)
    data["manufacturability"] = manufacturability.check(engine, limits)
    data["nominal"] = engine.with_ops(lambda ops: {"rows": _nominal(ops)}, compliance.BUDGET_S)
    again = must(engine.with_ops(lambda ops: {"state": state(ops, engine.start_dir)}), "The lens")
    if again["state"] != data["details"]["state"]:
        raise _Unwritten("The lens changed while the report was put together. Write it again")
    data["runs"] = {kind: {**run, "current": run["state"] == data["details"]["state"]} for kind, run in _runs.items()}
    return data


# -- numbers and tables ----------------------------------------------------------------------


def _n(value: Any, digits: int = 6) -> str:
    """A number for a reader. ``digits`` 0: every digit it has."""
    if value is None:
        return "-"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if not math.isfinite(value):
        return "-"
    return repr(float(value)) if not digits else f"{value:.{digits}g}"


def _radius(value: float | None) -> str:
    return "-" if value is None else "infinity" if abs(value) >= FLAT else f"{value:.11g}"


def _distance(value: float | None) -> str:
    return "-" if value is None else "infinity" if abs(value) >= INFINITE else f"{value:.11g}"


def _table(headings: Iterable[str], rows: Iterable[Iterable[Any]], text: Iterable[int] = (0,), kind: str = "") -> str:
    """``text`` names the columns that hold words; the others are lined up as numbers."""
    left = set(text)

    def cell(tag: str, i: int, value: Any) -> str:
        numbers = "" if i in left else ' class="n"'
        return f"<{tag}{numbers}>{html.escape(str(value))}</{tag}>"

    head = "".join(cell("th", i, h) for i, h in enumerate(headings))
    body = "".join("<tr>" + "".join(cell("td", i, v) for i, v in enumerate(row)) + "</tr>" for row in rows)
    return f'<div class="wide"><table{f" class={chr(34)}{kind}{chr(34)}" if kind else ""}><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _p(text: str, kind: str = "") -> str:
    return f'<p{f" class={chr(34)}{kind}{chr(34)}" if kind else ""}>{html.escape(text)}</p>'


# -- the sections ------------------------------------------------------------------------------
# Each returns (what became of it, its HTML).


class _Report:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.units = data["system"]["units"]
        self.table = data["table"]
        self.details = data["details"]
        self.zoomed = data["system"].get("zoom")
        self.many = len(self.details["first_order"]) > 1

    def sections(self) -> list[tuple[str, str, str]]:
        parts = {"System": self.system, "Fields and wavelengths": self.fields, "Layout": self.layout, "Prescription": self.prescription,
                 "Aspheres": self.aspheres, "Decenters and tilts": self.tilts, "Zoom positions": self.zooms,
                 "Elements and air gaps": self.elements, "Tolerances": self.tolerances, "Requirements": self.requirements,
                 "Manufacturability": self.manufacturability, "Nominal image quality": self.nominal,
                 "Expected as-built performance": self.as_built, "Monte Carlo yield": self.monte_carlo}
        return [(name, *parts[name]()) for name in ORDER]

    def _place(self, row: dict[str, Any]) -> list[Any]:
        return ([row["zoom"]] if self.many else []) + [row["field"]]

    def system(self) -> tuple[str, str]:
        system, pupil = self.data["system"], self.data["system"]["pupil"]
        rows = [["Object distance", "infinity" if system["object_at_infinity"] else f"{_distance(system['object_distance'])} {self.units}"],
                ["Aperture fixed by", {"epd": "entrance pupil diameter", "fno": "f-number", "na": "image NA", "nao": "object NA"}.get(
                    pupil["type"], pupil["type"] or "-")], ["Units", self.units],
                ["Surfaces", f"{len(self.table) - 2}, and the object (0) and image ({len(self.table) - 1})"]]
        if system["afocal"]:
            rows.append(["Image space", "afocal"])
        first = self.details["first_order"]
        names = {"efl": "Focal length", "fno": "F-number", "epd": "Entrance pupil diameter", "overall_length": "Length, first to last surface",
                 "image_distance": "Last surface to image"}
        head = ["", *([f"Zoom {r['zoom']}" + (f" ({self.details['titles'][r['zoom'] - 1]})" if self.details["titles"] else "") for r in first]
                      if self.many else ["Value"])]
        units = {"fno": ""}
        values = [[f"{label}{f' ({self.units})' if units.get(key, self.units) else ''}", *(
            "none (no power)" if key == "efl" and isinstance(r[key], float) and abs(r[key]) >= compliance.NO_FINITE_VALUE else _n(r[key], 8)
            for r in first)] for key, label in names.items()]
        note = "" if not any(r.get("mirror") for r in self.table) else _p(
            "The lens has mirrors: its length is the sum of its thicknesses with their signs, not a size, and the f-number and the "
            "distance to the image are negative where the light runs toward -z.", "note")
        return "included", _table(head, values) + "<dl>" + "".join(
            f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in rows) + "</dl>" + note

    def fields(self) -> tuple[str, str]:
        f, w = self.data["system"]["fields"], self.data["system"]["wavelengths"]
        unit = "degrees" if f["type"] == "angle" else self.units
        note = _p("Values are those of zoom position 1; what differs at the others is listed under Zoom positions.", "note") if self.many else ""
        return "included", _table(
            ["Field", f"x ({unit})", f"y ({unit})", "Weight", "Vignetting +y", "-y", "+x", "-x"],
            [[r["field"], _n(r["x"], 8), _n(r["y"], 8), _n(r["weight"]), *(_n(r["vignetting"][k], 5) for k in ("vuy", "vly", "vux", "vlx"))]
             for r in f["fields"]]) + _p(f"Fields are given as {f['type'].replace('_', ' ')}. Vignetting is the part of the pupil radius that is lost on "
                                        "each side; a negative one enlarges it.", "note") + _table(
            ["Wavelength", "nm", "Weight", ""], [[r["wavelength"], _n(r["nm"], 8), _n(r["weight"]), "reference" if r["wavelength"] == w["reference"]
                                                  else ""] for r in w["wavelengths"]], (0, 3)) + note

    def layout(self) -> tuple[str, str]:
        drawn = self.data["layout"]
        if not drawn.get("ok") or not drawn.get("images"):
            return "failed", _p(f"The layout could not be drawn: {drawn.get('error_detail', 'no image')}", "missing")
        several = ' class="several"' if len(drawn["images"]) > 1 else ""
        return "included", "".join(
            f'<figure{several}><img alt="Layout of the lens" src="data:image/png;base64,{base64.b64encode(image).decode()}"></figure>'
            for image, _ in drawn["images"]) + _p("Drawn by CODE V, with rays of every field. The bar gives its scale; take sizes from the tables, not "
                                                  "from the drawing.", "note")

    def _role(self, row: dict[str, Any]) -> str:
        s, mirror = row["surface"], row.get("mirror")
        ends = {0: "object", len(self.table) - 1: "image"}
        return ", ".join(w for w in (ends.get(s, ""), "stop" if row["is_stop"] else "", "mirror" if mirror is True else str(mirror or "")) if w)

    def prescription(self) -> tuple[str, str]:
        rows, others, unknown = [], [], []
        for row, more in zip(self.table, self.details["surfaces"]):
            s, clear = row["surface"], more.get("clear")
            marks = ", ".join(w for w in ("" if "shape" not in row else row["shape"]["type"].replace("_", " "),
                                          "tilted" if "decenter" in row else "", "zoomed" if "zoomed" in row else "") if w)
            rows.append([s, self._role(row), _radius(row["radius"]), _distance(row["thickness"]), row["glass"] or "",
                         "-" if clear is None else _n(2 * clear, 7), {"user aperture": "aperture", "ray footprint": "rays", "other aperture": "other"}.get(
                             more.get("clear_from") if clear is not None else "", ""),
                         _n(2 * more["edge_aperture"], 7) if more.get("edge_aperture") else "", marks])
            others += [f"surface {s}: {', '.join(more['other_apertures'])}"] if more["other_apertures"] else []
            if more.get("clear_problem"):
                unknown.append(f"surface {s}: {more['clear_problem']}")
        body = _table(["Surface", "", f"Radius ({self.units})", f"Thickness ({self.units})", "Glass", "Clear diameter", "from", "Full diameter", "Form"],
                      rows, (0, 1, 4, 6, 8), "prescription")
        body += _p(SIGNS, "note") + _p("A clear diameter from the aperture is one entered in the lens; from the rays, the largest beam that crosses "
                                       "the surface, without any allowance for mounting; from another aperture, the circle around it. The full "
                                       "diameter is that of the edge aperture, where one is entered.", "note")
        if others:
            body += _p(f"Other apertures, in {self.units} and in CODE V's words (REX and REY half widths of a rectangle, ELX and ELY of an "
                       "ellipse, ADX and ADY how far its centre is from the vertex, ARO its rotation; OBS an obscuration, HOL a hole): " + "; ".join(others) + ".", "note")
        if unknown:
            body += _p("No clear diameter could be measured for " + "; ".join(unknown) + ".", "missing")
        if self.details["notices"]:
            body += "<h3>What CODE V says about the glasses</h3><ul>" + "".join(f"<li>{html.escape(n)}</li>" for n in self.details["notices"]) + "</ul>"
        waves = [w["nm"] for w in self.data["system"]["wavelengths"]["wavelengths"]]
        glasses: dict[str, list[Any]] = {}
        for row, more in zip(self.table, self.details["surfaces"]):
            if more.get("indices"):
                entry = glasses.setdefault(row["glass"], [[], more["indices"]])
                entry[0].append(row["surface"])
        if glasses:
            body += "<h3>Refractive indices used in the design</h3>" + _table(
                ["Glass", "Surfaces", *(f"{_n(w, 7)} nm" for w in waves)],
                [[g, ", ".join(map(str, at)), *(_n(v, 7) for v in values)] for g, (at, values) in glasses.items()], (0, 1))
        return "included", body

    def aspheres(self) -> tuple[str, str]:
        shaped = [(r, m) for r, m in zip(self.table, self.details["surfaces"]) if "shape" in r]
        if not shaped:
            return "none in the lens", _p("Every surface is a sphere or a plane.")
        body = ""
        for row, more in shaped:
            shape = row["shape"]
            values = [["radius", _radius(row["radius"]), ""]]
            if "conic" in shape:
                values.append(["conic constant K", _n(shape["conic"], 0), ""])
            values += [[k.replace("_", " "), _n(shape[k], 0), ""] for k in ("normalization_radius", "fresnel_curvature") if k in shape]
            places = terms.places(shape["codev_type"])
            values += [[name, _n(v, 0), places[name][0] if shape["codev_type"] == "ASP" else places[name][1]]
                       for name, v in shape.get("coefficients", {}).items()]
            values += [[name, _n(v, 0), name] for name, v in shape.get("values", {}).items()]
            every = [f"{name}: {' / '.join(_n(v, 0) for v in vs)}" for name, vs in shape.get("zoomed", {}).items()]
            kind = shape["type"].replace("_", " ") if shape["type"] != "other" else f"type {shape['codev_type']} of CODE V, whose equation is not given here"
            body += f'<div class="keep"><h3>Surface {row["surface"]}: {html.escape(kind)}</h3>' + _table(["", "Value", "In CODE V"], values, (0, 2))
            if more.get("sags"):
                body += _table([f"Height r ({self.units})", *(_n(h, 7) for h, _ in more["sags"])],
                               [[f"Sag z ({self.units})", *(_n(z, 10) for _, z in more["sags"])]])
            if every:
                body += _p("Zoomed, at each position: " + "; ".join(every), "note")
            body += "</div>"
        return "included", _p(ASPHERE_SIGNS.format(units=self.units), "note") + body

    def tilts(self) -> tuple[str, str]:
        moved = [r for r in self.table if "decenter" in r]
        if not moved:
            return "none in the lens", _p("Every surface is centred on the axis.")
        names = [n for n in terms.DECENTERS if any(n in r["decenter"] for r in moved)]
        rows = [[r["surface"], r["decenter"]["kind"].replace("_", " ") + (f" to surface {r['decenter']['return_to']}" if "return_to" in r["decenter"] else ""),
                 *(_n(r["decenter"].get(n, 0.0), 11) for n in names)] for r in moved]
        zoomed = [f"surface {r['surface']} {n}: {' / '.join(_n(v, 11) for v in vs)}" for r in moved for n, vs in r["decenter"].get("zoomed", {}).items()]
        return "included", _table(["Surface", "Kind", *(n.replace("_", " ") for n in names)], rows, (0, 1)) + (
            _p("Zoomed, at each position: " + "; ".join(zoomed), "note") if zoomed else "") + _p(TILT_SIGNS.format(units=self.units), "note")

    def zooms(self) -> tuple[str, str]:
        if not self.zoomed:
            return "not zoomed", _p("The lens has one position.")
        def show(x: Any) -> str:
            return ("yes" if x else "no") if isinstance(x, bool) else _distance(x) if isinstance(x, float) else str(x)

        kinds = ("surface", "field", "wavelength")
        ordered = sorted(self.zoomed["values"], key=lambda v: next(((i, v[k]) for i, k in enumerate(kinds) if k in v), (len(kinds), 0)))
        rows = [[f"{v['parameter'].replace('_', ' ')}{next((f' of {k} {v[k]}' for k in kinds if k in v), '')}", *map(show, v["values"])]
                for v in ordered]
        titles = self.zoomed.get("titles") or [""] * self.zoomed["positions"]
        head = ["", *(f"Zoom {z}{f' ({t})' if t else ''}" for z, t in enumerate(titles, 1))]
        return "included", _p(f"Everything that differs between the zoom positions; lengths in {self.units}. The prescription above has position 1.") + _table(
            head, rows) + (_p(self.zoomed["solve_note"], "note") if "solve_note" in self.zoomed else "")

    def elements(self) -> tuple[str, str]:
        found = self.data["manufacturability"]
        if not found.get("ok"):
            return "failed", _p(f"The elements could not be measured: {found.get('error_detail')}", "missing")
        elements = [["{}-{}".format(*e["surfaces"]), e["glass"], _n(e["diameter"], 7), _n(e["center_thickness"], 7), _n(e["edge_thickness"], 6),
                     e.get("diameter_from", "")] for e in found["elements"]]
        gaps = [["{}-{}".format(*g["surfaces"]), _n(g["axial"], 7), _n(g["edge"], 6)] for g in found["air_gaps"]]
        body = _table(["Element at surfaces", "Glass", "Diameter", "Centre thickness", "Edge thickness", "Diameter from"], elements, (0, 1, 5)) if elements \
            else _p("The lens has no elements of glass.")
        if gaps:
            body += _table(["Air gap between surfaces", "On the axis", "At the edge"], gaps)
        return "included", body if not elements and not gaps else body + _p(
            f"In {self.units}. The edge is that of the finished element: both surfaces at its full diameter, a concave one flat outside its clear "
            "aperture, with nothing added for mounting. The edge of an air gap is at the smaller of the facing clear apertures. A dash: not "
            "measured, see Manufacturability.", "note")

    def tolerances(self) -> tuple[str, str]:
        found = self.data["tolerances"]
        if not found.get("ok"):
            return "failed", _p(f"The tolerances could not be read: {found.get('error_detail') or found.get('errors')}", "missing")
        if not found["tolerances"]:
            return "none in the lens", _p("The lens has no tolerances. Set them (set_tolerances) before it is quoted or made.", "missing")

        def rows(entries: list[dict]) -> list[list[Any]]:
            return [[e["type"] + (f" {e['qualifiers']}" if e.get("qualifiers") else ""), TOLERANCE_NAMES.get(e["type"], "see CODE V"),
                     f"{e['surface']}" + (f"-{e['end_surface']}" if "end_surface" in e else ""), _n(e["value"], 7),
                     e["units"].replace("lens units", self.units)] for e in entries]

        head = ["Type", "Meaning", "Surfaces", "Plus or minus", "Unit"]
        body = _table(head, rows(found["tolerances"]), (0, 1, 2, 4))
        if found["compensators"]:
            body += "<h3>Compensators</h3>" + _p("What may be adjusted in assembly, and how far.") + _table(head, rows(found["compensators"]), (0, 1, 2, 4))
        return "included", body

    def requirements(self) -> tuple[str, str]:
        found = self.data["requirements"]
        if not found.get("ok") or "requirements" not in found:
            none = "No requirements" in str(found.get("error_detail")) or "no title" in str(found.get("error_detail"))
            return ("not recorded", _p("No requirements are recorded for this lens, so nothing here says what it has to achieve.", "missing")) if none else (
                "failed", _p(f"The requirements could not be checked: {found.get('error_detail')}", "missing"))
        rows = []
        for r in found["requirements"]:
            where = ", ".join(f"{k} {v}" for k, v in r.get("worst", {}).items())
            why = "; ".join(dict.fromkeys(m["reason"] for m in r.get("not_checked", [])))
            rows.append([r["id"], r["limit"], _n(r.get("value")), _n(r.get("margin"), 4), r["status"].replace("_", " "), "; ".join(
                w for w in (where, why, r.get("note", "")) if w)])
        words = {"pass": "Every requirement is met.", "fail": "At least one requirement is not met.",
                 "incomplete": "What was checked is met, but not everything could be checked."}[found["verdict"]]
        return "included", _p(f"Verdict: {found['verdict']}. {words}", f"verdict {found['verdict']}") + _table(
            ["Requirement", "Limit", "Value", "Margin", "Status", "Where, and notes"], rows, (0, 1, 4, 5)) + _p(
            "Nominal values of the design, not of a built lens. The margin is how far a value is inside its limit, at the worst field and zoom "
            "position.", "note")

    def manufacturability(self) -> tuple[str, str]:
        found = self.data["manufacturability"]
        if not found.get("ok"):
            return "failed", _p(f"The check failed: {found.get('error_detail')}", "missing")
        verdict = found["verdict"].replace("_", " ")
        body = _p(f"Verdict: {verdict}. {found['summary']}", f"verdict {found['verdict']}")
        if found["findings"]:
            body += _table(["Surfaces", "Finding", "Value", "Limit", "Limit is"], [
                [", ".join(map(str, f["surfaces"])), f["message"], _n(f["value"]), _n(f["limit"]), f["limit_from"]] for f in found["findings"]], (0, 1, 4))
        return "included", body + _p("Judged on thicknesses, diameters, air gaps and matching cemented radii only. Limits marked as a rule of thumb are "
                                     "common shop values, not this manufacturer's.", "note")

    def nominal(self) -> tuple[str, str]:
        found = self.data["nominal"]
        if not found.get("rows"):
            return "failed", _p(f"The image quality could not be measured: {found.get('error_detail') or found.get('exception') or 'no fields'}", "missing")
        unit = "mrad or arcmin, afocal" if self.data["system"]["afocal"] else self.units
        head = [*(["Zoom"] if self.many else []), "Field", f"RMS spot diameter ({unit})", "RMS wavefront error (waves)"]
        return "included", _table(head, [[*self._place(r), _n(r["spot"], 5), _n(r["wavefront"], 4)] for r in found["rows"]]) + _p(
            "Of the design as it is, without tolerances: over all wavelengths, at the lens's own focus.", "note")

    def _run(self, kind: str, missing: str) -> dict[str, Any] | tuple[str, str]:
        run = self.data["runs"].get(kind)
        if run is None:
            return "not run", _p(missing, "missing")
        if not run["current"]:
            return "out of date", _p(f"{missing.split(' was')[0]} was run on {run['at']}, but the lens has changed since, so its result is not shown.",
                                     "missing")
        return run

    def as_built(self) -> tuple[str, str]:
        run = self._run("tolerances", "Tolerance analysis was not run for this lens.")
        if isinstance(run, tuple):
            return run
        r = run["result"]
        what = "RMS wavefront error, waves" if r["criterion"] == "rms" else f"MTF at {_n(r['fields'][0].get('frequency'))} cycles/mm"
        rows = [[*([f.get("zoom")] if self.many else []), ", ".join(_n(v) for v in f.get("field_value", [])) + f" {f.get('field_units', '')}",
                 _n(f.get("nominal")), _n(f.get("probable_change")), _n(f.get("with_tolerances_97_7"))] for f in r["fields"]]
        top: dict[str, float] = {}
        for f in r["fields"]:
            for t in f.get("top_sensitivities", []):
                size = max(abs(t["change_plus"]), abs(t["change_minus"]))
                top[t["tolerance"]] = max(size, top.get(t["tolerance"], 0.0))
        first = 1 if self.many else 0
        body = _p(f"From CODE V's tolerance analysis (TOR) of {run['at']}, with {r.get('tolerances_used', 'the tolerances of the lens')}. {what}.") + _table(
            [*(["Zoom"] if self.many else []), "Field (x, y)", "Design", "Probable change", "97.7% of lenses at least this good"], rows, (first,))
        if "default set" in r.get("tolerances_used", ""):
            body += _p("These are not tolerances of this lens, which has none.", "missing")
        if top:
            ranked = sorted(top.items(), key=lambda x: -x[1])[:8]
            body += "<h3>Tolerances that matter most</h3>" + _table(["Tolerance", "Largest change it causes alone"], [[k, _n(v, 4)] for k, v in ranked])
        if r.get("compensators"):
            body += _p("Compensated with: " + ", ".join(map(_compensator, r["compensators"])) + ".", "note")
        return "included", body

    def monte_carlo(self) -> tuple[str, str]:
        run = self._run("monte carlo", "Monte Carlo was not run for this lens.")
        if isinstance(run, tuple):
            return run
        r = run["result"]
        limit, what = r.get("threshold"), r["units"].replace("lens units", self.units)
        if "frequency" in r:
            what += f" at {_n(r['frequency'])} cycles/mm, {'tangential' if r['azimuth'] == 'tan' else 'radial'} azimuth"
        elif "percent" in r:
            what = what.replace("the given energy", f"{_n(r['percent'])}% of the energy")
        side = "at most" if r.get("larger_is_worse", True) else "at least"
        body = _p(f"From CODE V's TOLMONTE of {run['at']}: {r['trials']} random builds with all {r.get('tolerances', '')} tolerances of the lens at once. "
                  f"The figures are the {what}.")
        if limit is not None:
            body = _p(f"Yield: {100 * r['yield_all_fields']:.4g}% of the builds reach {side} {_n(limit)} on every field ({what}).", "verdict") + body
        else:
            body += _p("No threshold was given, so there is no yield.", "missing")
        rows = [[*self._place(f), _n(f["nominal"]), _n(f["mean"]), *(_n(f["builds_at_least_this_good"][k]) for k in ("50%", "84.1%", "97.7%")),
                 _n(f["worst"]), *([f"{100 * f['yield']:.4g}%"] if "yield" in f else [])] for f in r["fields"]]
        return "included", body + _table([*(["Zoom"] if self.many else []), "Field", "Nominal, refocused", "Mean", "50% of builds", "84.1%", "97.7%", "Worst",
                                          *(["Yield"] if limit is not None else [])], rows) + (
            _p("Refocused in each build with: " + ", ".join(map(_compensator, r["compensators"])) + ".", "note") if r.get("compensators") else "")


def _compensator(entry: Any) -> str:
    return " ".join(str(v) for v in entry.values()) if isinstance(entry, dict) else str(entry)


# -- the two files --------------------------------------------------------------------------------

STYLE = """
:root{--ink:#1a1d21;--soft:#5b636d;--rule:#c9ced5;--tint:#f3f5f7;--bad:#a3261c;--ok:#1f6b3a;--odd:#8a5a00}
*{box-sizing:border-box}
body{font:10pt/1.45 "Segoe UI",Helvetica,Arial,sans-serif;color:var(--ink);background:#fff;margin:0 auto;padding:12mm;max-width:210mm}
header{border-bottom:2px solid var(--ink);padding-bottom:3mm;margin-bottom:5mm}
h1{font-size:19pt;line-height:1.2;margin:0 0 1mm;overflow-wrap:anywhere}
.label{font-weight:600;color:var(--bad);margin:0 0 3mm}
h2{font-size:12.5pt;margin:7mm 0 2mm;padding-top:2mm;border-top:1px solid var(--rule);break-after:avoid}
h3{font-size:10pt;margin:4mm 0 1mm;break-after:avoid}
p{margin:1.5mm 0;break-inside:avoid}
.note{color:var(--soft);font-size:8.5pt}
.missing{color:var(--odd);font-weight:600}
.verdict{font-weight:600}.verdict.fail{color:var(--bad)}.verdict.pass{color:var(--ok)}
.wide{overflow-x:auto}
table{border-collapse:collapse;margin:2mm 0;font-size:8.8pt;font-variant-numeric:tabular-nums}
th,td{padding:.7mm 2.2mm;text-align:left;vertical-align:top;border-bottom:1px solid var(--rule)}
th{background:var(--tint);font-weight:600}
td.n,th.n{text-align:right;white-space:nowrap}
table.prescription{width:100%}
thead{display:table-header-group}tr{break-inside:avoid}
figure{margin:2mm 0;break-inside:avoid}figure.several img{width:158mm}img{max-width:100%;border:1px solid var(--rule)}
.keep{break-inside:avoid}
ul{margin:1mm 0;padding-left:5mm;font-size:9pt}
dl{display:grid;grid-template-columns:max-content 1fr;gap:.5mm 4mm;margin:0;font-size:9pt}dt{color:var(--soft)}dd{margin:0;overflow-wrap:anywhere}
@page{size:A4;margin:14mm 12mm 16mm;@bottom-left{content:"Design summary, not a certified drawing";font:8pt "Segoe UI",sans-serif;color:#5b636d}
@bottom-right{content:"Page " counter(page) " of " counter(pages);font:8pt "Segoe UI",sans-serif;color:#5b636d}}
@media print{body{padding:0;max-width:none}.wide{overflow:visible}}
"""


def page(data: dict[str, Any], note: str | None, table_name: str) -> tuple[str, list[dict[str, str]]]:
    """The report as HTML, and what became of each section."""
    details = data["details"]
    parts = _Report(data).sections()
    about = [("Date", time.strftime("%Y-%m-%d %H:%M")), ("Lens version", f"fingerprint {details['state']}, kept as snapshot {details['snapshot']}"),
             ("Calculated with", f"CODE V {data['codev']}"), ("Written by", f"codev-mcp {__version__}"), ("Prescription as data", table_name)]
    if note:
        about.append(("Note", note))
    title = html.escape(details["title"].strip() or "Untitled lens")
    head = (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">{MARK} {__version__}">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
            f"<title>{title}: design summary</title><style>{STYLE}</style></head><body>")
    body = [f'<header><h1>{title}</h1><p class="label">{LABEL}</p><dl>'
            + "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in about) + "</dl></header>"]
    body += [f"<section><h2>{html.escape(name)}</h2>{content}</section>" for name, _, content in parts]
    body.append(f"<section><h2>What is not covered</h2>{_p(NOT_COVERED)}</section></body></html>\n")
    return head + "\n".join(body), [{"section": name, "status": status} for name, status, _ in parts]


def prescription_csv(data: dict[str, Any]) -> str:
    """The prescription, one row per surface, every value with all its digits."""
    units = data["system"]["units"]
    shapes = [r.get("shape", {}) for r in data["table"]]
    terms_used = sorted({name for s in shapes for name in (s.get("coefficients", {}) | s.get("values", {}))},
                        key=lambda n: (n[:1], int(re.sub(r"\D", "", n) or 0), n))
    decenters = [n for n in terms.DECENTERS if any(n in r.get("decenter", {}) for r in data["table"])]
    zoomed: dict[str, dict[int, list]] = {}
    for v in (data["system"].get("zoom") or {}).get("values", []):
        if "surface" in v:
            name = {"radius": f"radius_{units}", "thickness": f"thickness_{units}", "clear_aperture": f"clear_semi_diameter_{units}"}.get(
                v["parameter"], v["parameter"])
            zoomed.setdefault(name, {})[v["surface"]] = v["values"]
    head = ["surface", "role", "shape", f"radius_{units}", f"thickness_{units}", "glass", f"clear_diameter_{units}", "clear_diameter_from",
            f"full_diameter_{units}", "conic", "normalization_radius", *terms_used, "decenter_kind", "return_to", *decenters]
    head += [f"{name} Z{z}" for name in zoomed for z in range(2, len(next(iter(zoomed[name].values()))) + 1)]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(head)
    report = _Report(data)

    def number(value: Any, flat: float = math.inf) -> str:
        return "" if value is None else str(value) if not isinstance(value, float) else "Infinity" if abs(value) >= flat else repr(value)

    for row, more in zip(data["table"], data["details"]["surfaces"]):
        shape, placed = row.get("shape", {}), row.get("decenter", {})
        values = shape.get("coefficients", {}) | shape.get("values", {})
        clear, edge = more.get("clear"), more.get("edge_aperture")
        cells = [row["surface"], report._role(row), shape.get("type", "sphere"), number(row["radius"], FLAT), number(row["thickness"], INFINITE),
                 row["glass"] or "", "" if clear is None else number(2.0 * clear), more.get("clear_from", "") if clear is not None else "",
                 "" if not edge else number(2.0 * edge), number(shape.get("conic")), number(shape.get("normalization_radius")),
                 *(number(values.get(n)) for n in terms_used), placed.get("kind", ""), placed.get("return_to", ""),
                 *(number(placed.get(n)) for n in decenters)]
        for name, by_surface in zoomed.items():
            count = len(next(iter(by_surface.values())))
            cells += [number(v, FLAT if name.startswith("radius") else INFINITE) for v in by_surface.get(row["surface"], [None] * count)[1:]]
        writer.writerow(cells)
    return out.getvalue()


def _paths(given: str | None, title: str) -> tuple[Path, Path]:
    if given:
        path = Path(given.strip().strip('"')).expanduser()
        if path.suffix.lower() not in (".html", ".htm"):
            raise _Unwritten(f"The report is a web page: give a path that ends in .html, not {path.name!r}. To get a PDF, print it from the browser")
        if not path.is_absolute():
            raise _Unwritten("Give an absolute path, or leave out path to use the reports folder in the data folder")
        if not path.parent.is_dir():
            raise _Unwritten(f"The folder {path.parent} does not exist")
        return path, path.with_suffix(".csv")
    folder = settings.data_dir() / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    stem = (re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-") or "lens")[:50] + time.strftime("-%Y%m%d-%H%M%S")
    path, k = folder / f"{stem}.html", 2
    while path.exists() or path.with_suffix(".csv").exists():
        path, k = folder / f"{stem}-{k}.html", k + 1
    return path, path.with_suffix(".csv")


def _refuse_existing(report: Path, table: Path, overwrite: bool) -> None:
    """Never lose a file: without ``overwrite`` none is replaced, and with it only a report of codev-mcp's own."""
    present = [p for p in (report, table) if p.exists()]
    if not present:
        return
    names = " and ".join(p.name for p in present)
    if not overwrite:
        raise _Unwritten(f"{names} in {report.parent} would be overwritten. Give another path, or pass overwrite if the user wants that")

    def begins(path: Path, *marks: str) -> bool:
        with path.open(encoding="utf-8-sig", errors="replace") as fh:
            start = fh.read(2000)
        return any(m in start for m in marks)

    if report.exists() and not begins(report, MARK) or table.exists() and not begins(table, "surface,role,shape,radius_"):
        raise _Unwritten(f"{names} in {report.parent} was not written by codev-mcp, so it is not overwritten. Give another path")


def _write(path: Path, text: str, encoding: str) -> None:
    """In one step, so that a file is never left half written."""
    aside = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        aside.write_text(text, encoding=encoding, newline="")
        aside.replace(path)
    finally:
        aside.unlink(missing_ok=True)


def write(engine: CodeVEngine, table: Callable[[], dict], path: str | None, note: str | None, overwrite: bool,
          limits: dict[str, float | None]) -> dict[str, Any]:
    try:
        if path:
            _refuse_existing(*_paths(path, ""), overwrite)  # before minutes of measuring
        data = collect(engine, table, limits)
        report, prescription = _paths(path, data["details"]["title"])
        text, sections = page(data, note, prescription.name)
        rows = prescription_csv(data)
        _refuse_existing(report, prescription, overwrite)
        _write(prescription, rows, "utf-8-sig")  # with a mark, so that Excel reads it as UTF-8
        _write(report, text, "utf-8")
    except (_Unwritten, CodeVError) as exc:
        return {"ok": False, "error_detail": f"{exc}. No report was written."}
    except OSError as exc:
        return {"ok": False, "error_detail": f"The report could not be written: {exc}."}
    missing = {s["section"]: s["status"] for s in sections if s["status"] in ("not run", "out of date", "failed", "not recorded")}
    if "none in the lens" == next(s["status"] for s in sections if s["section"] == "Tolerances"):
        missing["Tolerances"] = "none in the lens"
    todo = {"Expected as-built performance": "tolerance_analysis", "Monte Carlo yield": "monte_carlo with a threshold",
            "Requirements": "set_requirements", "Tolerances": "set_tolerances"}
    steps = [todo[name] for name in ("Requirements", "Tolerances", "Expected as-built performance", "Monte Carlo yield") if name in missing]
    verdicts = {"requirements": data["requirements"].get("verdict"), "manufacturability": data["manufacturability"].get("verdict")}
    return {"ok": True, "report": str(report), "prescription": str(prescription), "sections": sections, "complete": not missing,
            "verdicts": verdicts, **({"glass_notices": data["details"]["notices"]} if data["details"]["notices"] else {}), "lens_version": {"fingerprint": data["details"]["state"], "snapshot": data["details"]["snapshot"]},
            **({"hint": "The report says that these are missing: " + ", ".join(f"{k} ({v})" for k, v in missing.items()) + "."
                + (f" Run {', '.join(steps)}, then write it again." if steps else "")} if missing else {}),
            "note": "The page opens in any browser and prints to paper or PDF. It is a design summary, not a certified drawing. Tell the user what "
                    "is missing and every verdict that is not a pass."}
