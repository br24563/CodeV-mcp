"""Off-the-shelf lenses from the vendor catalogs that ship with CODE V.

The catalogs are ``<CODE V>/lens/??cat.dat``: per part its number, comment
lines with type, focal length, diameter and glasses, and the lens as CODE V
commands. They are read where they are, without a CODE V session; nothing of
them is kept. CODE V's own macro ``CV_MACRO:catalog`` enters a part, clear and
edge apertures included, and ``FLY`` turns it round. Measured on 2025.03, the
macro overwrites as many surfaces as the part has, the next element included,
leaves the old thickness behind the part and deletes the paraxial image
solve; ``insert`` makes room for all of it first, puts
the solve back, and compares every surface with the catalog, and the rest of
the lens with what it was.

These tools send catalog data to Claude, so the server keeps them behind the
CODEV_REFERENCE_TOOLS setting.
"""

from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codev_mcp import apertures, edits, shapes, snapshots, thickness, variables, zooms
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.zooms import Key

NOTE = ("The data comes from the vendor catalogs that ship with CODE V, which can be out of date (see catalog for its date), and "
        "availability was not checked: compare the prescription and order number with the vendor's current page before relying on it.")
FORMS = ("plano-convex", "biconvex", "plano-concave", "biconcave", "meniscus", "cemented", "aspheric", "cylindrical", "other")
FLAT_SHARE = 1e-9  # curvature below this counts as flat (1/mm)
_FILE = re.compile(r"([a-z]{2})cat\.dat$", re.IGNORECASE)
_HEADER = re.compile(r"(TYPE|EFL|DIA|GLA)\s*=\s*([^;]*)", re.IGNORECASE)
_SHAPES = ("SPH", "CON", "ASP", "CYL", "YTO", "XTO", "SPS")
_COEFFICIENTS = {"K", *"ABCDEFGHJ"}
_LENGTHS = {"RDY": "radius", "THI": "thickness"}


@dataclass
class Part:
    number: str
    vendor: str
    vendor_name: str
    catalog: str
    description: str = ""
    header: dict[str, str] = field(default_factory=dict)
    commands: list[str] = field(default_factory=list)

    @property
    def efl(self) -> float | None:
        return _number(self.header.get("EFL"))

    @property
    def diameter(self) -> float | None:
        return _number(self.header.get("DIA"))

    def surfaces(self) -> list[dict[str, Any]]:
        """The prescription in millimetres. A flat side has a radius of None, an air space no glass."""
        rows: list[dict[str, Any]] = []
        for statement in variables._STATEMENT.findall("; ".join(self.commands)):
            words = statement.split()
            item = words[0].upper() if words else ""
            if item == "S":
                rows.append({"radius": None})
                for key, word in zip(("RDY", "THI", "GLA"), words[1:4]):
                    _set(rows[-1], key, word)
            elif rows and item in ("RDY", "CUY", "THI", "GLA"):
                _set(rows[-1], item, words[1] if len(words) > 1 else "")
            elif rows and item in ("CIR", "REX", "REY"):
                edge = len(words) > 1 and words[1].upper().startswith("EDG")
                name = {"CIR": "", "REX": "_half_width_x", "REY": "_half_width_y"}[item]
                rows[-1][("edge" if edge else "clear") + (name or "_aperture")] = _number(words[-1])
            elif rows and item in _SHAPES and item != "SPH":
                rows[-1].setdefault("shape", {})["type"] = " ".join(w.upper() for w in words[:2]) if item == "SPS" else item
            elif rows and "shape" in rows[-1] and item in _COEFFICIENTS | {"CUX", "RDX", "SCO"} and len(words) > 1:
                value = _number(words[-1])
                if value:
                    rows[-1]["shape"][" ".join([item, *(w.upper() for w in words[1:-1])])] = value
        if rows:
            rows[-1].pop("thickness", None)
            rows[-1].pop("glass", None)
        return rows

    def form(self) -> str:
        rows = self.surfaces()
        kinds = {r["shape"]["type"] for r in rows if "shape" in r}
        if kinds & {"CYL", "YTO", "XTO"}:
            return "cylindrical"
        if kinds:
            return "aspheric"
        if len(rows) > 2 and all(r.get("glass") for r in rows[:-1]):
            return "cemented"
        if len(rows) != 2:
            return "other"
        one, two = (0.0 if r["radius"] is None else 1 / r["radius"] for r in rows)
        front, back = _sign(one), -_sign(two)  # +1: convex, seen from outside
        return {(1, 1): "biconvex", (-1, -1): "biconcave", (0, 0): "other"}.get(
            (front, back), "meniscus" if front * back else "plano-convex" if front + back > 0 else "plano-concave")

    def about(self, whole: bool = False) -> dict[str, Any]:
        rows = self.surfaces()
        return {"part": self.number, "vendor": self.vendor, "vendor_name": self.vendor_name, "description": self.description,
                "type": self.header.get("TYPE", ""), "form": self.form(), "efl": self.efl, "diameter": self.diameter,
                "glasses": [r["glass"] for r in rows if r.get("glass")], "catalog": self.catalog, **({"surfaces": rows} if whole else {})}


def _sign(x: float) -> int:
    return 0 if abs(x) < FLAT_SHARE else 1 if x > 0 else -1


def _number(text: str | None) -> float | None:
    try:
        return float(text or "")
    except ValueError:
        return None


def _set(row: dict[str, Any], item: str, word: str) -> None:
    if item == "GLA":
        if (glass := word.strip("'\"")) and glass.upper() != "AIR":
            row["glass"] = glass
        return
    value = _number(word)
    if value is None:
        return
    if item == "THI":
        row["thickness"] = value
    else:
        row["radius"] = (1 / value if item == "CUY" else value) if value and abs(value) < edits.FLAT else None


# -- reading the catalogs -------------------------------------------------------------


@functools.lru_cache(maxsize=32)
def _read(path: Path, changed: float) -> list[Part]:
    """The parts of one catalog file. ``changed`` is its time stamp, so that a new file is read again."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    title = next((line.lstrip("! ").strip() for line in lines if line.startswith("!") and line.strip("! ")), path.stem)
    vendor = _FILE.search(path.name)[1].upper()
    name = re.sub(r"\s+(Corporation\s+)?(Lens\s+)?Catalog\b.*", "", title, flags=re.IGNORECASE).strip() or vendor
    parts: list[Part] = []
    current: Part | None = None
    for k, line in enumerate(lines):
        text = line.strip()
        if text and not line[0].isspace() and re.fullmatch(r"[^\s;!'\"]+", text) and k + 1 < len(lines) and lines[k + 1].lstrip().startswith("!"):
            current = Part(text, vendor, name, title)
            parts.append(current)
        elif current is None or not text:
            continue
        elif text[0] == "!":
            if found := dict((a.upper(), b.strip()) for a, b in _HEADER.findall(text)):
                current.header.update(found)
            elif not current.description:
                current.description = text.lstrip("! ").strip()
        else:
            current.commands.append(text.split("!")[0])
    return [p for p in parts if p.commands]


def catalogs(install: Path) -> dict[str, list[Part]]:
    """Every vendor's parts, by CODE V's two-letter code."""
    found = sorted(p for p in (install / "lens").glob("*cat.dat") if _FILE.search(p.name))
    return {_FILE.search(p.name)[1].upper(): _read(p, p.stat().st_mtime) for p in found}


def _chosen(install: Path | None, vendor: str | None) -> dict[str, list[Part]] | str:
    """The catalogs to look in, or why there are none."""
    every = catalogs(install) if install else {}
    if not every:
        return (f"There are no vendor catalogs in the CODE V install folder {install}." if install else
                "Could not find the CODE V install folder.") + " Set the CODE V install folder setting (CODEV_DIR)."
    if not vendor:
        return every
    want = vendor.strip().lower()
    chosen = {c: p for c, p in every.items() if p and (want == c.lower() or want in p[0].vendor_name.lower())}
    if chosen:
        return chosen
    return f"No catalog of a vendor {vendor!r}. There are: " + ", ".join(f"{c} ({p[0].vendor_name})" for c, p in every.items() if p) + "."


def _plain(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", number.upper())


def _matches(chosen: dict[str, list[Part]], number: str) -> list[Part]:
    """The parts of that number, as it is written if one is, else without hyphens, spaces and case."""
    every = [p for parts in chosen.values() for p in parts]
    return [p for p in every if p.number.upper() == number.strip().upper()] or [p for p in every if _plain(p.number) == _plain(number)]


def _unknown(chosen: dict[str, list[Part]], number: str) -> dict[str, Any]:
    want = _plain(number)

    def alike(p: Part) -> int:
        return next((n for n, (a, b) in enumerate(zip(want, _plain(p.number))) if a != b), min(len(want), len(_plain(p.number))))

    ranked = sorted((p for parts in chosen.values() for p in parts), key=lambda p: (-alike(p), abs(len(_plain(p.number)) - len(want))))
    return {"ok": False, "error_detail": f"No part {number!r} in {', '.join(p[0].vendor_name for p in chosen.values())}. The catalogs that ship "
            "with CODE V do not have every part a vendor sells, for instance no beamsplitter cubes. Search by efl and "
            "diameter, or enter the prescription from the vendor's page with insert_surface.",
            "similar": [p.about() for p in ranked[:5] if alike(p) >= min(3, len(want))]}


def find(install: Path | None, part: str | None, vendor: str | None, form: str | None, efl: float | None, diameter: float | None,
         tolerance_percent: float, limit: int) -> dict[str, Any]:
    if not part and efl is None and diameter is None:
        return {"ok": False, "error_detail": "Give a part number, or efl and/or diameter to search near."}
    if any(v is not None and (v == 0 or not math.isfinite(v)) for v in (efl, diameter)) or tolerance_percent <= 0:
        return {"ok": False, "error_detail": "efl, diameter and tolerance_percent must be numbers other than 0."}
    chosen = _chosen(install, vendor)
    if isinstance(chosen, str):
        return {"ok": False, "error_detail": chosen}
    if part:
        found = _matches(chosen, part)
        return {"parts": [p.about(whole=True) for p in found], "units": "mm", "note": NOTE} if found else _unknown(chosen, part)
    near = []
    for p in (p for parts in chosen.values() for p in parts):
        off = [abs(have / want - 1) if have is not None else math.inf for want, have in ((efl, p.efl), (diameter, p.diameter)) if want is not None]
        if max(off) * 100 <= tolerance_percent and (form is None or p.form() == form):
            near.append((sum(off), p.vendor, p.number, p))
    near.sort(key=lambda n: n[:3])
    out: dict[str, Any] = {"parts": [p.about() for *_, p in near[:max(1, min(limit, 50))]], "found": len(near), "units": "mm", "note": NOTE}
    if not near:
        out["hint"] = f"Nothing within {tolerance_percent:g}%. Raise tolerance_percent, or leave out form or vendor."
    return out


# -- inserting ------------------------------------------------------------------------


def _turned(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The prescription end for end: the other order, the other sign of every radius and coefficient, the glasses with their thicknesses."""
    out = []
    for k, row in enumerate(reversed(rows)):
        new = {key: v for key, v in row.items() if key not in ("thickness", "glass")}
        new["radius"] = None if row["radius"] is None else -row["radius"]
        if "shape" in row:
            new["shape"] = {key: v if key in ("type", "K") else -v for key, v in row["shape"].items()}
        if k < len(rows) - 1:
            behind = rows[len(rows) - 2 - k]
            new.update({key: behind[key] for key in ("thickness", "glass") if key in behind})
        out.append(new)
    return out


def _surface(ops: Ops, s: int) -> dict[str, Any]:
    """A surface of the lens, as Part.surfaces gives one."""
    radius = float(ops.eva(f"(RDY S{s})"))
    row: dict[str, Any] = {"surface": s, "radius": None if abs(radius) >= edits.FLAT else radius, "thickness": float(ops.eva(f"(THI S{s})")),
                           "glass": edits.glass_name(ops, f"S{s}")}
    for name, item in (("clear_aperture", "CIR"), ("edge_aperture", "CIR EDG"), ("clear_half_width_x", "REX"), ("clear_half_width_y", "REY")):
        if value := apertures._read(ops, f"({item} S{s})"):
            row[name] = value
    return row


def _difference(want: dict[str, Any], got: dict[str, Any], scale: float, last: bool) -> str | None:
    """What of a surface does not read back as the catalog has it. ``scale``: lens units in a millimetre."""
    def same(a: float | None, b: float | None) -> bool:
        return a is b is None or None not in (a, b) and math.isclose(a * scale, b, rel_tol=1e-6)

    for name in ("radius", "clear_aperture", "edge_aperture", "clear_half_width_x", "clear_half_width_y", *(() if last else ("thickness",))):
        if (name in want or name in ("radius", "thickness")) and not same(want.get(name), got.get(name)):
            return f"{name.replace('_', ' ')} is {got.get(name)}, not {want.get(name)} mm"
    glass = want.get("glass", "")
    if not last and not edits._glass_matches(glass or "AIR", got["glass"]):
        return f"glass is {got['glass'] or 'air'}, not {glass or 'air'}"
    return None


def _shape_difference(want: dict[str, Any], surface: shapes.Surface, scale: float) -> str | None:
    kind = want.get("shape", {}).get("type", "SPH")
    if not surface.kind.startswith(kind[:3]):
        return f"its type is {surface.kind}, not {kind}"
    if kind in ("ASP", "CON"):
        for name in sorted(_COEFFICIENTS):
            power = 0 if name == "K" else 3 + 2 * "ABCDEFGHJ".index(name)
            value, have = want["shape"].get(name, 0.0) / scale ** power, surface.values.get((name, ""), [0.0])[0]
            if not math.isclose(value, have, rel_tol=1e-6, abs_tol=1e-300):
                return f"its coefficient {name} is {have}, not {value}"
    return None


def _orientation(rows: list[dict[str, Any]], turned: bool) -> dict[str, Any]:
    first, last = rows[0], rows[-1]
    steep = [0.0 if r["radius"] is None else abs(1 / r["radius"]) for r in (first, last)]
    side = "flat" if not steep[0] else "one of two equal sides" if math.isclose(*steep, rel_tol=1e-6) else (
        "steeper side" if steep[0] > steep[1] else "flatter side")
    what = "a flat surface" if first["radius"] is None else f"radius {first['radius']:.6g}"
    glass = f" of the {first['glass']} element" if len(rows) > 2 else ""
    return {"reversed": turned, "faces_object": f"the {side.removesuffix(' side')} side{glass} ({what})" if "equal" not in side else
            f"either side, as both have the same radius{glass} ({what})",
            "note": ("turned round from" if turned else "the way round it is listed in") + " the vendor catalog. The other way round gives "
            "other aberrations and another focus: compare both, since the image distance of an achromat can change by millimetres."}


def insert(engine: CodeVEngine, install: Path | None, number: str, at: int, vendor: str | None, turned: bool,
           space_before: float | None, space_after: float | None) -> dict[str, Any]:
    chosen = _chosen(install, vendor)
    if isinstance(chosen, str):
        return {"ok": False, "error_detail": chosen}
    found = _matches(chosen, number)
    if not found:
        return _unknown(chosen, number)
    if len(found) > 1:
        return {"ok": False, "error_detail": f"More than one part {number!r}: " + ", ".join(
            f"{p.number} of {p.vendor_name} ({p.vendor}), {p.description}" for p in found) + ". Name the vendor."}
    part = found[0]
    want = _turned(part.surfaces()) if turned else part.surfaces()
    if len(want) < 2 or not re.fullmatch(r"[\w.+/-]+", part.number):
        return {"ok": False, "error_detail": f"The catalog entry of {part.number} cannot be read as a lens."}
    if any(v is not None and not math.isfinite(v) for v in (space_before, space_after)):
        return {"ok": False, "error_detail": "space_before and space_after must be numbers."}
    copy, last = snapshots.attempt_copy(engine, "before-catalog-lens"), at + len(want) - 1

    def fn(ops: Ops) -> dict:
        image = int(ops.cv.SurfaceCount) - 1
        if not 1 <= at <= image:
            return {"ok": False, "error_detail": f"The lens goes before a surface from 1..{image}, not {at}."}
        if at > 1 and edits.glass_name(ops, f"S{at - 1}") not in ("", "AIR") and str(ops.eva(f"(RMD S{at - 1})")).strip() == "REFR":
            return {"ok": False, "error_detail": f"Surface {at - 1} has a glass behind it, so surface {at} is inside an element. Insert before "
                    f"surface {at - 1} or {at + 1}."}
        gap = at - 1
        zoomed = zooms.read(ops, engine.start_dir)
        solves = {s: edits._solve(ops, "THI", s) for s in range(0, image)}
        focused = zoomed.get(Key("paraxial_image_solve")) or [solves[image - 1] == "PIM"]
        # An image distance that differs between the positions only because the solve holds it at each is no zoomed space.
        solved = gap == image - 1 and Key("paraxial_image_solve") in zoomed and all(focused) and Key("thickness", "surface", gap) in zoomed
        if space_before is not None:
            if not solved and (problem := zooms.refusal(zoomed, [Key("thickness", "surface", gap)])):
                return {"ok": False, "error_detail": problem + " Nothing was changed."}
        elif at == image and gap:
            return {"ok": False, "error_detail": f"Give space_before, the distance from surface {gap} to the lens: the thickness there now is the "
                    "image distance."}
        if space_before is not None and solves[gap] not in ("", "PIM"):
            return {"ok": False, "error_detail": f"The thickness after surface {gap} is held by the solve {solves[gap]}. Remove it first, or leave "
                    "out space_before."}
        others = [_surface(ops, s) for s in range(1, image)]
        stop = int(ops.eva("(STO)"))
        first_order = ops.soft(lambda: edits._first_order(ops))[0]

        def change() -> dict:
            command = f"in CV_MACRO:catalog '{part.vendor}' '{part.number}' {at}"
            for text in (*[f"INS S{at}"] * len(want), command, *([f"FLY S{at}..{last}"] if turned else [])):
                r, errors, warnings = ops.soft(lambda: (ops.cmd(text), ops.held_warnings()))
                if errors:
                    return {"ok": False, "error_detail": "CODE V: " + "; ".join(dict.fromkeys(" ".join(e.split()) for e in errors)) + "."}
                for w in warnings:
                    if "PIM solve deleted" not in w:  # put back below
                        ops.warn(w)
            if int(ops.cv.SurfaceCount) != image + 1 + len(want):
                return {"ok": False, "error_detail": f"The lens went from {image + 1} to {int(ops.cv.SurfaceCount)} surfaces, not by the "
                        f"{len(want)} of this part."}
            if space_before is not None:
                ops.cmd(f"THI {'SO' if gap == 0 else f'S{gap}'} {space_before:.15g}")
                if solved:
                    ops.cmd(f"DEZ THI S{gap}")
            if any(focused):
                ops.cmd("ZOO PIM " + " ".join("YES" if on else "NO" for on in focused) if len(focused) > 1 else "PIM")
            if space_after is not None:
                ops.cmd(f"THI S{last} {space_after:.15g}")
            return check()

        def check() -> dict:
            scale = 1 / thickness.UNITS_MM.get(str(ops.eva("(DIM)")).strip(), 1.0)
            got = [_surface(ops, s) for s in range(at, last + 1)]
            read = shapes.read(ops, engine.start_dir)
            for k, (a, b) in enumerate(zip(want, got)):
                if wrong := _difference(a, b, scale, k == len(want) - 1) or _shape_difference(a, read[at + k], scale):
                    return {"ok": False, "error_detail": f"Surface {at + k} does not read back as the catalog has it: its {wrong}."}
            if space_after is not None and not edits._close(got[-1]["thickness"], space_after):
                return {"ok": False, "error_detail": f"The thickness after the lens reads back as {got[-1]['thickness']}, not {space_after}"
                        + (": the paraxial image solve holds it. Leave out space_after." if last == image + len(want) - 1 and any(focused) else ".")}
            for s in range(1, image):
                now = _surface(ops, s if s < at else s + len(want))
                same = {k: v for k, v in others[s - 1].items() if k != "surface"}
                if s in (gap, image - 1):  # the space that was set, and the one the solve holds
                    same.pop("thickness")
                # In a lens in inches the macro turns everything to millimetres and back, which rounds the last digit.
                if any(not edits._close(now[k], v) if isinstance(v, float) and now.get(k) is not None else now.get(k) != v
                       for k, v in same.items()):
                    return {"ok": False, "error_detail": f"Surface {s} of the lens changed too."}
            if gap and space_before is not None and not edits._close(float(ops.eva(f"(THI S{gap})")), space_before):
                return {"ok": False, "error_detail": f"The thickness after surface {gap} reads back as {ops.eva(f'(THI S{gap})')}."}
            for z in range(1, int(ops.cv.ZoomCount) + 1):
                apertures.warn_stop_aperture(ops, z)
            for row in got:
                row["glass"] = row["glass"] or None
            return {"part": part.about(), "surfaces": {"first": at, "last": last}, "inserted": [
                {k: v for k, v in row.items() if v is not None or k == "radius"} for row in got],
                "orientation": _orientation(want, turned), "stop_surface": {"before": stop, "after": int(ops.eva("(STO)"))},
                "first_order": {"before": first_order, "after": ops.soft(lambda: edits._first_order(ops))[0]},
                **({"refocused": "The paraxial image solve was kept, so the image distance follows."} if any(focused) else {}),
                "note": NOTE + " Surfaces behind the lens are renumbered."}

        return snapshots.attempt(ops, copy, change)

    return snapshots.name_copy(engine.with_ops(fn), copy)
