"""Names for the numbers that shape and place a surface, and where CODE V keeps each.

CODE V's letters are easy to misread (its A is the coefficient of r^4), and the
special surfaces number their coefficients instead (C5 of an odd asphere is
r^4 too). The tools name a coefficient by its power of the radial height r, or
by the order of its Q polynomial. What each is on each type of surface was
measured in CODE V, by the sag that a coefficient adds.

A place is (item, coefficient): ("A", "") for (A Sk), ("SCO", "C5") for (SCO Sk C5).
"""

from __future__ import annotations

import re

# The types the tools edit, and CODE V's (TYP SUR) of each.
TYPES = {"sphere": "SPH", "conic": "CON", "even_asphere": "ASP", "odd_asphere": "SPS ODD", "qbfs": "SPS QBF",
         "qcon": "SPS QCN"}
NAMES = {code: name for name, code in TYPES.items()}
KINDS = {"basic": "DDA", "decenter_and_return": "DAR", "bend": "BEN", "reverse": "REV", "return": "RET"}
KIND_NAMES = {code: name for name, code in KINDS.items()}
DECENTERS = {"decenter_x": "XDE", "decenter_y": "YDE", "decenter_z": "ZDE", "tilt_alpha": "ADE", "tilt_beta": "BDE",
             "tilt_gamma": "CDE", "offset_x": "XOD", "offset_y": "YOD", "offset_z": "ZOD"}
_DECENTER_NAMES = {item: name for name, item in DECENTERS.items()}
Place = tuple[str, str]

_POLYNOMIAL = {f"r^{power}": (letter, "") for letter, power in zip("ABCDEFGHJ", range(4, 21, 2))}
_PLACES: dict[str, dict[str, Place]] = {
    "SPH": {},
    "CON": {"conic": ("K", "")},
    "ASP": {"conic": ("K", ""), **_POLYNOMIAL, "fresnel_curvature": ("CUF", "")},
    "SPS ODD": {"conic": ("SCO", "C1"), **{f"r^{n}": ("SCO", f"C{n + 1}") for n in range(1, 31)}},
    # C2 of a Qbfs surface and C3 of a Qcon one are the number of terms, which CODE V sets.
    "SPS QBF": {"normalization_radius": ("SCO", "C1"), **{f"Q{n}": ("SCO", f"C{n + 3}") for n in range(15)}},
    "SPS QCN": {"conic": ("SCO", "C1"), "normalization_radius": ("SCO", "C2"),
                **{f"Q{n}": ("SCO", f"C{n + 4}") for n in range(14)}},
}
RANGES = {"SPH": "nothing beside its radius", "CON": "a conic constant",
          "ASP": "a conic constant and r^4, r^6, ... r^20 (even powers)", "SPS ODD": "a conic constant and r^1 to r^30",
          "SPS QBF": "Q0 to Q14 on a sphere, without a conic constant", "SPS QCN": "a conic constant and Q0 to Q13"}


def places(kind: str) -> dict[str, Place]:
    """Every value a surface of this (TYP SUR) has, by name. Empty for a type that is not known here."""
    return _PLACES.get(kind, {})


def place(kind: str, name: str) -> Place | None:
    """Where a surface of this type keeps the value; decenters are the same on every type."""
    return (DECENTERS[name], "") if name in DECENTERS else places(kind).get(name)


def name_of(kind: str, item: str, coefficient: str = "") -> str | None:
    if item in _DECENTER_NAMES:
        return _DECENTER_NAMES[item]
    return next((name for name, where in places(kind).items() if where == (item, coefficient)), None)


def number(kind: str, coefficient: str) -> str:
    """Cn of an SPS coefficient that CODE V writes by name, and cannot read back by it."""
    if coefficient == "K":
        return "C1"
    if coefficient == "NRADIUS":
        return "C1" if kind == "SPS QBF" else "C2"
    return coefficient


def normal(text: str) -> str:
    """``4``, ``r4`` and ``R^4`` as ``r^4``, and ``q0`` as ``Q0``; anything else unchanged."""
    stripped = text.strip()
    if m := re.fullmatch(r"(?:[rR]\^?)?0*(\d+)", stripped):
        return f"r^{m.group(1)}"
    if m := re.fullmatch(r"[qQ]0*(\d+)", stripped):
        return f"Q{m.group(1)}"
    return stripped


def is_coefficient(name: str) -> bool:
    return re.fullmatch(r"r\^\d+|Q\d+", name) is not None
