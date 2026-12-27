"""The type, conic, aspheric coefficients and decenter of every surface, as CODE V has them.

Everything comes from the lens written out as commands (WRL), which has each
value with all its digits, at every zoom position, with its control code and
the pickup it may follow. Database items give one value at a time, and
nothing that says whether the value is zoomed or picked up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from codev_mcp import terms, variables
from codev_mcp.engine import CodeVError, Ops
from codev_mcp.terms import Place

_DECENTERS = set(terms.DECENTERS.values())
_CODE_ITEMS = {code: item for code, item in variables.ITEMS.items()}
# The shape data of the types without names here: anamorphic, cylinder, toroid, spline, special.
_OTHER = {*"ABCDEFGHJK", "CUF", "KY", "KX", "CUX", "AR", "BR", "CR", "DR", "AP", "BP", "CP", "DP", "SCO", "UCO",
          "SP0", "SP1", "SP2", "SP3", "SP4"}
_KINDS = ("DAR", "BEN", "REV", "ARR", "EAR")  # the last two start and end a lens array, which CODE V counts as decenters


@dataclass
class Surface:
    number: int
    kind: str = "SPH"  # (TYP SUR)
    decenter: str = ""  # (TYP DEC)
    return_to: int | None = None
    values: dict[Place, list[float]] = field(default_factory=dict)  # one, or one per zoom position
    codes: dict[Place, list[int]] = field(default_factory=dict)  # where not frozen everywhere
    pickups: dict[Place, str] = field(default_factory=dict)  # what follows another value, and CODE V's line for it

    def value(self, name: str) -> list[float]:
        where = terms.place(self.kind, name)
        return self.values.get(where, [0.0]) if where else [0.0]

    def pickup(self, name: str) -> str | None:
        """The pickup that sets this value. PRO follows a whole surface shape and DEC a whole decenter."""
        whole = "DEC" if name in terms.DECENTERS else "PRO"
        return self.pickups.get(terms.place(self.kind, name) or ("", "")) or self.pickups.get((whole, ""))

    def zoomed(self, name: str) -> bool:
        return len(self.value(name)) > 1

    def named(self) -> dict[str, list[float]]:
        """Every value of a known type that is not zero at every zoom position."""
        return {name: self.values[where] for name, where in terms.places(self.kind).items() if any(self.values.get(where, []))}

    def used(self, names: Any) -> list[str]:
        """Those of the named values that hold something: not zero, or a variable, or coupled, or picked up, or zoomed."""
        return [n for n in names if any(self.value(n)) or self.zoomed(n) or self.pickup(n) or terms.place(self.kind, n) in self.codes]


def read(ops: Ops, folder: str, text: str | None = None) -> list[Surface]:
    """Every surface of the lens. Raises CodeVError when the lens cannot be written or read.

    ``text`` is the lens as ``variables.write`` gives it, if the caller has it.
    """
    count = int(ops.cv.SurfaceCount)
    out = []
    for s in range(count):
        name = "SO" if s == 0 else "SI" if s == count - 1 else f"S{s}"
        out.append(Surface(s, " ".join(str(ops.eva(f"(TYP SUR {name})")).split())))
    for current, words, zoomed in variables.statements(variables.write(ops, folder) if text is None else text, count):
        item = words[0]
        if item == "PIK":
            _pickup(out, words)
        elif zoomed and len(words) > 2 and re.fullmatch(r"S\d+|SO|SI", words[1]):
            _value(out[int(variables.target_of(words[1], count)[1:])], [item, *words[2:]])
        elif not current or zoomed:
            continue
        elif item in _KINDS:
            out[int(current[1:])].decenter = item
        elif item == "RET" and len(words) == 2:
            out[int(current[1:])].decenter = item
            out[int(current[1:])].return_to = int(variables.target_of(words[1], count)[1:])
        else:
            _value(out[int(current[1:])], words)
    for surface in out:
        surface.codes = {k: v for k, v in surface.codes.items() if any(c != variables.FROZEN for c in v)}
    return out


def _value(surface: Surface, words: list[str]) -> None:
    item = words[0]
    code = _CODE_ITEMS.get(item)
    if (code or item) not in _OTHER and (code or item) not in _DECENTERS:
        return
    coefficient = ""
    rest = words[1:]
    if rest and re.fullmatch(r"C\d+|K|NRADIUS", rest[0]):
        coefficient, rest = terms.number(surface.kind, rest[0]), rest[1:]
    try:
        numbers = [float(w) for w in rest]
    except ValueError:
        return
    if not numbers:
        return
    if code:
        surface.codes[(code, coefficient)] = [int(n) for n in numbers]
        return
    surface.values[(item, coefficient)] = numbers
    if item in _DECENTERS and not surface.decenter:
        surface.decenter = "DDA"


def _pickup(surfaces: list[Surface], words: list[str]) -> None:
    """``PIK A S6 Z1 A S1 Z1 -1.0``, ``PIK SCO S6 Z1 C4 SCO S1 Z1 C4``, ``PIK DEC S5 S4``: the first surface follows."""
    count = len(surfaces)
    at = [i for i, w in enumerate(words) if re.fullmatch(r"S\d+|SO|SI", w)]
    if len(at) < 2:
        return
    surface = surfaces[int(variables.target_of(words[at[0]], count)[1:])]
    coefficient = next((w for w in words[at[0] + 1:at[1]] if re.fullmatch(r"C\d+", w)), "")
    surface.pickups[(words[1], coefficient)] = " ".join(words)


def _positions(values: dict[str, list[float]]) -> dict[str, list[float]]:
    return {name: v for name, v in values.items() if len(v) > 1}


def shape(surface: Surface) -> dict[str, Any]:
    """The surface's type and what is not zero in it, by name, at zoom position 1. ``zoomed`` has every position."""
    out: dict[str, Any] = {"type": terms.NAMES.get(surface.kind, "other"), "codev_type": surface.kind}
    if surface.kind not in terms.NAMES:
        every = {" ".join(w for w in where if w): v for where, v in surface.values.items()
                 if where[0] not in _DECENTERS and any(v)}
        out["values"] = {name: v[0] for name, v in every.items()}
    else:
        every = surface.named()
        if "conic" in terms.places(surface.kind):
            out["conic"] = surface.value("conic")[0]
        out.update({name: v[0] for name, v in every.items() if name != "conic" and not terms.is_coefficient(name)})
        if coefficients := {name: v[0] for name, v in every.items() if terms.is_coefficient(name)}:
            out["coefficients"] = coefficients
    if zoomed := _positions(every):
        out["zoomed"] = zoomed
    followed = [line for where, line in surface.pickups.items()
                if where[0] == "PRO" or where[0] in _OTHER]
    return {**out, **({"pickups": followed} if followed else {})}


def decenter(surface: Surface) -> dict[str, Any] | None:
    """The surface's decenter, or None if it has none."""
    if not surface.decenter:
        return None
    out: dict[str, Any] = {"kind": terms.KIND_NAMES.get(surface.decenter, "other"), "codev_kind": surface.decenter}
    if surface.decenter == "RET":
        out["return_to"] = surface.return_to
    every = {name: v for name in terms.DECENTERS if any(v := surface.value(name))}
    out.update({name: v[0] for name, v in every.items()})
    if zoomed := _positions(every):
        out["zoomed"] = zoomed
    followed = [line for where, line in surface.pickups.items() if where[0] == "DEC" or where[0] in _DECENTERS]
    return {**out, **({"pickups": followed} if followed else {})}


def about(surface: Surface) -> dict[str, Any]:
    """For the surface table: ``shape`` and ``decenter``, each only where the surface has one."""
    out: dict[str, Any] = {}
    if surface.kind != "SPH":
        out["shape"] = shape(surface)
    if placed := decenter(surface):
        out["decenter"] = placed
    return out


__all__ = ["Surface", "read", "shape", "decenter", "about", "CodeVError"]
