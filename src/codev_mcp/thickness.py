"""Centre and edge thickness of every element, the air gaps between them, and where they are cemented.

CODE V's own (ET Sk), which AUT's minimum edge thickness MNE holds, runs from
the rim of one surface's ray footprint to the rim of the next one's. The two
rims are usually at different heights, and user apertures and edge apertures
do not count, so it is not the edge that is ground. The edge here is that of
the finished element, from CODE V's thicknesses and its SAGF function:

- The element is as wide as the larger of its two clear apertures (the user
  aperture if there is one, else the ray footprint, at the zoom position where
  it is largest), or as its edge aperture if that is larger still.
- A surface that falls away from the glass is carried out to that width,
  which thins the edge. One that rises (concave) is taken as flat outside its
  own clear aperture, as such a surface is ground. Its sphere may end there.

(ET Sk) is given beside it. Heights are along Y.

Two elements are cemented where they share a surface, where only a layer
thinner than CEMENT lies between them, or where two surfaces of the same shape
are in contact. Such a layer is no element and such a contact no air gap.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from codev_mcp import apertures
from codev_mcp.edits import glass_name
from codev_mcp.engine import Ops

UNITS_MM = {"M": 1.0, "C": 10.0, "I": 25.4}  # (DIM): millimetres in a lens unit
ROTATIONAL = ("SPH", "CON", "ASP", "SPS ODD", "SPS QBF", "SPS QCN")  # (TYP SUR) of the surfaces that are the same in every direction
CEMENT = 0.1  # mm: glass thinner than this between two others is their cement; real layers are about 0.01
TOUCH = 0.005  # mm: a gap this close to zero is contact, as where elements are spaced by their edges
STEPS = 10  # heights at which a conic or aspheric element is looked at between its centre and edge
_MODEL = re.compile(r"\d{1,6}\.\d{1,6}|[\d.+-]+:[\d.+-]+")  # a fictitious glass code, as glass_name gives it


class _Surfaces:
    """What is needed of each surface, read once."""

    def __init__(self, ops: Ops, zooms: list[int]) -> None:
        self.ops, self.zooms = ops, zooms
        self.last = int(ops.cv.SurfaceCount) - 1
        self.glass = [""] + [glass_name(ops, f"S{s}") for s in range(1, self.last)]
        self.reflects = [False] + [self._text(f"(RMD S{s} Z{zooms[0]})") != "REFR" for s in range(1, self.last)]
        self.used = apertures._read(ops, "(CA)") != 0  # CA NO: CODE V ignores user apertures
        self._clear: dict[int, tuple[float | None, str]] = {}
        self._sag: dict[tuple[int, float], float | None] = {}

    def _text(self, expression: str) -> str:
        return str(self.ops.soft(lambda: self.ops.eva(expression))[0] or "").strip()

    def number(self, expression: str) -> tuple[float | None, str]:
        """The value, or None and CODE V's reason."""
        value, errors, _ = self.ops.soft(lambda: float(self.ops.eva(expression)))
        return (None, " ".join(errors[0].split()).split(": ", 1)[-1]) if errors or value is None else (value, "")

    def solid(self, s: int) -> bool:
        return 0 < s < self.last and self.glass[s] not in ("", "AIR")

    def problem(self, s: int) -> str | None:
        """Why the shape of this surface cannot be judged, or None."""
        if self.reflects[s]:
            return f"surface {s} is a mirror or reflects by TIR"
        if self._text(f"(TYP DEC S{s})"):
            return f"surface {s} is tilted or decentered"
        kind = self._text(f"(TYP SUR S{s})")
        if kind not in ROTATIONAL:
            return f"surface {s} has the type {kind or 'unknown'}, which is not rotationally symmetric or not known here"
        if self.used and any(apertures._read(self.ops, f"({item} S{s})") for item in ("ADX", "ADY")):
            return f"surface {s} has an aperture off centre"
        size, reason = self.clear(s)
        return f"surface {s} has no clear aperture: {reason}" if size is None else None

    def clear(self, s: int) -> tuple[float | None, str]:
        """The clear semi-diameter, over all zoom positions, or None and the reason."""
        if s not in self._clear:
            sizes = [self.number(f"(MAP S{s} Z{z})") for z in self.zooms]
            failed = next((reason for size, reason in sizes if size is None), None)
            self._clear[s] = (None, failed) if failed is not None else (max(abs(size) for size, _ in sizes), "")
        return self._clear[s]

    def aperture_kind(self, s: int) -> str:
        entered = self.used and any(apertures._read(self.ops, f"({item} S{s})") for item in ("CIR", "REX", "ELX"))
        return "user aperture" if entered else "ray footprint"

    def edge_aperture(self, s: int) -> float:
        return apertures._read(self.ops, f"(CIR EDG S{s})") or 0.0

    def sag(self, s: int, height: float) -> float | None:
        key = (s, height)
        if key not in self._sag:
            self._sag[key] = self.number(f"SAGF({s},{self.zooms[0]},0,{height:.10f})")[0]
        return self._sag[key]

    def sign(self, s: int) -> float:
        """-1 where light runs backwards, after an odd number of mirrors: CODE V's thicknesses are negative there."""
        return -1.0 if sum(self.reflects[: s + 1]) % 2 else 1.0

    def axial(self, a: int, b: int) -> tuple[float, int]:
        """The smallest distance along the axis from surface a to b, and its zoom position."""
        sums = [(self.sign(a) * sum(self.number(f"(THI S{s} Z{z})")[0] or 0.0 for s in range(a, b)), z) for z in self.zooms]
        return min(sums)


def measure(ops: Ops, zooms: list[int]) -> dict[str, Any]:
    """Every element and air gap, with what could not be measured and why.

    ``elements`` have ``edge_thickness`` None where ``unmeasured`` says why;
    ``not_judged`` is what no thickness can say (the substrate of a mirror).
    ``cemented`` is where two elements are bonded. ``clear`` holds the clear
    semi-diameters.
    """
    lens = _Surfaces(ops, zooms)
    mm = UNITS_MM.get(lens._text("(DIM)"), 1.0)
    pieces = _runs(lens)
    layers = {run for before, run, after in zip(pieces, pieces[1:], pieces[2:]) if _is_layer(lens, before, run, after, mm)}
    runs = [run for run in pieces if run not in layers]
    elements = [_element(lens, a, b) for a, b in runs]
    inside = {s for a, b in runs for s in (a, b)}
    not_judged = [{"surfaces": [s], "reason": "a mirror: the thickness of its substrate is not in the lens"}
                  for s in range(1, lens.last) if lens.reflects[s] and s not in inside]
    gaps, cemented = [], []
    for k, ((_, b), (c, _)) in enumerate(zip(runs, runs[1:])):
        if any(lens.reflects[s] for s in range(b, c + 1)):
            continue  # b == c is then one glass, passed twice, with a mirror on its back
        if b == c or (b, c) in layers:
            cemented.append(_interface(lens, b, c))
        else:
            gap = _gap(lens, b, c)
            contact = c == b + 1 and gap["axial"] is not None and abs(gap["axial"]) < 1e-9 and "unmeasured" not in gap
            if contact and abs(gap["edge"]) * mm < CEMENT:
                cemented.append(_interface(lens, b, c))
            else:
                gaps.append(gap)
                continue
        cemented[-1]["diameters"] = [elements[k]["diameter"], elements[k + 1]["diameter"]]
    return {"elements": elements, "air_gaps": gaps, "cemented": cemented, "not_judged": not_judged,
            "clear": {s: lens.clear(s)[0] for s in sorted(inside) if s < lens.last}, "glass": lens.glass}


def _runs(lens: _Surfaces) -> list[tuple[int, int]]:
    """(first, last) surface of each piece of glass. A surface inside one glass, such as a stop, does not end it."""
    runs, s = [], 1
    while s < lens.last:
        if not lens.solid(s):
            s += 1
            continue
        end = s + 1
        while end < lens.last and lens.glass[end] == lens.glass[s] and not lens.reflects[end]:
            end += 1
        runs.append((s, end))
        s = end
    return runs


def _is_layer(lens: _Surfaces, before: tuple[int, int], run: tuple[int, int], after: tuple[int, int], mm: float) -> bool:
    """Whether this piece of glass is the cement between the two beside it."""
    a, b = run
    if before[1] != a or after[0] != b or b != a + 1 or lens.reflects[a] or lens.reflects[b]:
        return False
    return 0 <= lens.axial(a, b)[0] * mm < CEMENT


def _interface(lens: _Surfaces, b: int, c: int) -> dict[str, Any]:
    """Where two elements are cemented: how far the two surfaces are from having the same shape."""
    out: dict[str, Any] = {"surfaces": [b] if b == c else [b, c], "form": "one shared surface", "diameters": None}
    if b != c:
        thick = lens.axial(b, c)[0]
        out.update(form="a thin layer between two surfaces" if lens.solid(b) else "two surfaces in contact", thickness=thick)
    if why := next(filter(None, (lens.problem(s) for s in (b, c))), None):
        return {**out, "unmeasured": why}
    if b == c:
        return out
    height = min(lens.clear(b)[0], lens.clear(c)[0])
    apart = [(lens.sag(b, height * k / STEPS), lens.sag(c, height * k / STEPS)) for k in range(1, STEPS + 1)]
    if any(one is None or two is None for one, two in apart):
        return {**out, "unmeasured": f"CODE V gives no sag for surface {b} or {c} within {height:.6g}"}
    differences = [lens.sign(b) * (two - one) for one, two in apart]
    return {**out, "at_semi_diameter": height, "radii_mismatch": max(differences, key=abs), "thinnest": thick + min(0.0, *differences)}


def _glass_problem(lens: _Surfaces, s: int) -> str | None:
    if lens._text(f"(TYP GRN S{s})"):
        return "gradient-index glass"
    if lens.glass[s].startswith("'"):
        return f"{lens.glass[s]} is a private glass, defined in the lens itself: whether it can be bought is not known here"
    if _MODEL.fullmatch(lens.glass[s]):
        return f"{lens.glass[s]} is a model glass (an index and a V-number), not one that can be bought"
    return None


def _element(lens: _Surfaces, a: int, b: int) -> dict[str, Any]:
    out: dict[str, Any] = {"surfaces": [a, b], "glass": lens.glass[a], "diameter": None, "center_thickness": None,
                           "edge_thickness": None}
    if b == lens.last:
        why = "it ends at the image surface"
    elif gone := next((s for s in range(a, b) if lens.number(f"(THI S{s} Z{lens.zooms[0]})")[0] is None), None):
        why = f"surface {gone} has no thickness"
    else:
        why = next(filter(None, (lens.problem(s) for s in range(a, b + 1))), None)
    if material := _glass_problem(lens, a):
        out["glass_not_judged"] = material
    if why:
        return {**out, "unmeasured": why}
    heights = lens.clear(a)[0], lens.clear(b)[0]
    clear, edge = max(heights), max(lens.edge_aperture(a), lens.edge_aperture(b))
    full = max(clear, edge)
    center, _ = lens.axial(a, b)
    own = lens.sag(a, heights[0]), lens.sag(b, heights[1])
    out.update(diameter=2 * full, center_thickness=center, sag=list(own), clear_semi_diameter=list(heights),
               diameter_from="edge aperture" if edge > clear else lens.aperture_kind(a if heights[0] == clear else b))
    if b == a + 1:
        ets = [v for z in lens.zooms if (v := lens.number(f"(ET S{a} Z{z})")[0]) is not None]
        out["codev_edge_thickness"] = min(ets, default=None)

    thickness, sign = center, lens.sign(a)
    for s, height, side in ((a, heights[0], -sign), (b, heights[1], sign)):
        there, far = lens.sag(s, height), lens.sag(s, full)
        # Without a sag at the full width, a concave surface is flat there already; a convex one has ended.
        if there is None or (far is None and side * there < 0):
            return {**out, "unmeasured": f"surface {s} curves back before the element's full diameter ({2 * full:.6g}), so "
                    "it has no edge there. Check its radius and clear aperture"}
        thickness += min(side * there, side * far if far is not None else side * there)
    out["edge_thickness"] = thickness
    if any(lens._text(f"(TYP SUR S{s})") != "SPH" for s in (a, b)):
        thinnest = _thinnest(lens, a, b, center, sign, min(heights))
        if thinnest is not None and thinnest < min(center, thickness) - 1e-9:
            out["thinnest"] = thinnest
    return out


def _thinnest(lens: _Surfaces, a: int, b: int, center: float, sign: float, height: float) -> float | None:
    found = []
    for k in range(1, STEPS + 1):
        one, two = lens.sag(a, height * k / STEPS), lens.sag(b, height * k / STEPS)
        if one is not None and two is not None:
            found.append(center + sign * (two - one))
    return min(found, default=None)


def _gap(lens: _Surfaces, b: int, c: int) -> dict[str, Any]:
    """Between two elements: on the axis, and at the smaller of the facing clear apertures, where both surfaces exist."""
    out: dict[str, Any] = {"surfaces": [b, c], "axial": None, "edge": None}
    if why := next(filter(None, (lens.problem(s) for s in (b, c))), None):
        return {**out, "unmeasured": why}
    if tilted := next((s for s in range(b + 1, c) if lens._text(f"(TYP DEC S{s})")), None):
        return {**out, "unmeasured": f"surface {tilted} between them is tilted or decentered"}
    height = min(lens.clear(b)[0], lens.clear(c)[0])
    axial, zoom = lens.axial(b, c)
    one, two = lens.sag(b, height), lens.sag(c, height)
    out.update(axial=axial, at_semi_diameter=height, **({"zoom": zoom} if len(lens.zooms) > 1 else {}))
    if one is None or two is None:
        return {**out, "unmeasured": f"CODE V gives no sag for surface {b if one is None else c} at {height:.6g}"}
    out["edge"] = axial + lens.sign(b) * (two - one)
    return out


def active_zooms(ops: Ops) -> list[int]:
    every = list(range(1, int(ops.cv.ZoomCount) + 1))
    return [z for z in every if ops.soft(lambda z=z: float(ops.eva(f"(POS Z{z})")))[0] == 1.0] or every


def quietly(ops: Ops, step: Callable[[], Any]) -> Any:
    """Run a step whose warnings about undefined apertures are its own doing; its exceptions still count."""
    def run() -> Any:
        try:
            return step()
        finally:
            ops.held_warnings()

    value, errors, _ = ops.soft(run)
    if value is None:
        raise RuntimeError("; ".join(errors) or "CODE V gave no thicknesses")
    return value
