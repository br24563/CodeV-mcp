"""What differs between the zoom positions of a lens, and the check that keeps other edits from overwriting it.

CODE V holds one number for a value that is the same at every zoom position and
one per position for a value that is zoomed. The lens written out as commands
(WRL) has every zoomed value as a ZOO statement, so nothing is missed, whatever
it is. A plain command such as ``THI S2 5`` on a zoomed value sets it at every
position without a word, and a list such as ``YAN 0 5 9`` drops the positions of
the fields. ``refusal`` is the one answer to that for all the tools that change
a value: they refuse, and name set_zoom.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, NamedTuple

from codev_mcp import terms, variables
from codev_mcp.engine import Ops

SYSTEM = {"epd": "EPD", "fno": "FNO", "na": "NA", "nao": "NAO", "reference_wavelength": "REF", "stop": "STO",
          "paraxial_image_solve": "PIM"}
APERTURES = ("epd", "fno", "na", "nao")
SURFACE = {"radius": "RDY", "thickness": "THI", "glass": "GLA", "clear_aperture": "CIR"}
VIGNETTING = ("vuy", "vly", "vux", "vlx")
FIELD = {"field_weight": "WTF", **{name: name.upper() for name in VIGNETTING}}  # field_x and field_y depend on the type
WAVELENGTH = {"wavelength_weight": "WTW"}
_NAMES = {item: name for group in (SYSTEM, SURFACE, FIELD, WAVELENGTH) for name, item in group.items()}
_NAMES.update({"CUY": "radius", "GL1": "glass"},  # as WRL writes them
              **{f"{axis}{kind}": f"field_{axis.lower()}" for axis in "XY" for kind in ("AN", "OB", "IM", "RI")})
_KINDS = {"S": "surface", "F": "field", "W": "wavelength"}
SOLVE_NOTE = ("The lens's paraxial image solve (PIM) acts at zoom position 1 only, so the image is refocused there and nowhere "
              "else. set_zoom with paraxial_image_solve true refocuses every position.")
NOTE = ("values lists every value that is zoomed, one per position; everything else is the same at all of them. differs false "
        "means that it is the same everywhere for now. CODE V has no weight for a position as a whole: field_weight and "
        "wavelength_weight are listed where they are zoomed, and optimize takes zoom_weights.")


class Key(NamedTuple):
    """A value that can be zoomed: ``("thickness", "surface", 2)``, ``("fno", "", 0)``."""

    parameter: str
    kind: str = ""  # surface, field or wavelength
    number: int = 0

    def __str__(self) -> str:
        return f"{self.parameter} of {self.kind} {self.number}" if self.kind else self.parameter


def _value(word: str) -> Any:
    try:
        return float(word)
    except ValueError:
        return word


def _qualifier(ops: Ops, surface: int) -> str:
    return "SO" if surface == 0 else "SI" if surface == int(ops.cv.SurfaceCount) - 1 else f"S{surface}"


def read(ops: Ops, folder: str, text: str | None = None) -> dict[Key, list]:
    """Every zoomed value with one entry per position; empty, and without asking CODE V, for a lens that is not zoomed.

    ``text`` is the lens as ``variables.write`` gives it, if the caller has it.
    A value with no name in the tools has CODE V's.
    """
    zooms, count = int(ops.cv.ZoomCount), int(ops.cv.SurfaceCount)
    if zooms < 2:
        return {}
    out: dict[Key, list] = {}
    types: dict[int, str] = {}
    for current, words, zoomed in variables.statements(variables.write(ops, folder) if text is None else text, count):
        item, rest = words[0], words[1:]
        glass = item == "GL1"
        if not zoomed or item.isdigit() or item == "TIT" or variables.is_code(item) or len(rest) < (1 if glass else zooms):
            continue
        qualifiers, values = (rest[:1], []) if glass else (rest[:-zooms], [_value(w) for w in rest[-zooms:]])
        named = next((variables.target_of(q, count) for q in qualifiers if re.fullmatch(r"[SFW]\d+|SO|SI", q)), "")
        coefficient = " ".join(q for q in qualifiers if variables.target_of(q, count) != named)
        kind, number = (_KINDS[named[0]], int(named[1:])) if named else ("", 0)
        name = _NAMES.get(item) if not coefficient else None
        if name is None and kind == "surface":
            if number not in types:
                types[number] = " ".join(str(ops.eva(f"(TYP SUR {_qualifier(ops, number)})")).split())
            name = terms.name_of(types[number], item, terms.number(types[number], coefficient))
        if name == "glass":
            values = [variables.glass_name(ops, f"{_qualifier(ops, number)} Z{z}") or "AIR" for z in range(1, zooms + 1)]
        elif name == "radius":
            values = [ops.eva(f"(RDY {_qualifier(ops, number)} Z{z})") for z in range(1, zooms + 1)]
        elif name == "paraxial_image_solve":
            values = [v == "YES" for v in values]
        elif name == "reference_wavelength":
            values = [int(v) for v in values]
        elif name == "stop":
            values = [int(str(v).lstrip("S")) for v in values]
        elif name is None and len(set(values)) == 1:
            continue  # CODE V zooms some along with others, such as the refract mode with a glass
        out[Key(name or f"{item} {coefficient}".strip(), kind, number)] = values
    return out


def where(key: Key) -> dict[str, Any]:
    return {"parameter": key.parameter, **({key.kind: key.number} if key.kind else {})}


def entry(key: Key, values: list) -> dict[str, Any]:
    return {**where(key), "values": values, **({} if any(v != values[0] for v in values) else {"differs": False})}


def shown(values: Iterable) -> str:
    return " / ".join(f"{v:.8g}" if isinstance(v, float) else str(v) for v in values)


def refusal(zoomed: dict[Key, list], keys: Iterable[Key]) -> str | None:
    """Why a tool that sets one value for the whole lens does not touch these, or None if none of them is zoomed."""
    hit = [key for key in keys if key in zoomed]
    if not hit:
        return None
    more = f" Also zoomed: {', '.join(str(k) for k in hit[1:6])}{' and more' if len(hit) > 6 else ''}." if len(hit) > 1 else ""
    return (f"{hit[0]} is zoomed ({shown(zoomed[hit[0]])}), and this would overwrite it at every zoom position.{more} Use "
            "set_zoom: position with value changes one position, values gives all of them, and value alone makes it the same "
            "everywhere.")


def solved(ops: Ops, zoomed: dict[Key, list], surface: int, solve: str) -> list[int]:
    """The zoom positions at which a solve holds a thickness. ``solve`` is what (TYP SOL THI Sk) gives, for position 1.

    A solve that is not zoomed acts at position 1 only. Of those that can be
    zoomed, PIM holds the last thickness and RED the object distance.
    """
    if surface == int(ops.cv.SurfaceCount) - 2 and (image := zoomed.get(Key("paraxial_image_solve"))):
        return [z for z, on in enumerate(image, 1) if on]
    if surface == 0 and (reduction := zoomed.get(Key("RED"))):
        return [z for z, v in enumerate(reduction, 1) if v != "NO"]
    return [1] if solve else []


def titles(ops: Ops, text: str | None) -> list[str] | None:
    """The title of each position, or None if they have only the lens's.

    Without the written lens, positions that all have the same title count as having none.
    """
    if text is not None and not re.search(r"^ZOO\s+TIT\b", text, re.MULTILINE):
        return None
    every = [str(ops.eva(f"(TIT Z{z})")) for z in range(1, int(ops.cv.ZoomCount) + 1)]
    return every if text is not None or len(set(every)) > 1 else None


def about(ops: Ops, folder: str, text: str | None = None) -> dict[str, Any] | None:
    """The zoom positions and all that is zoomed, or None for a lens that is not."""
    zooms = int(ops.cv.ZoomCount)
    if zooms < 2:
        return None
    text = variables.write(ops, folder) if text is None else text
    zoomed = read(ops, folder, text)
    out: dict[str, Any] = {"positions": zooms}
    if named := titles(ops, text):
        out["titles"] = named
    active = [float(ops.eva(f"(POS Z{z})")) != 0 for z in range(1, zooms + 1)]
    if not all(active):
        out["active"] = active
    out["values"] = [entry(key, values) for key, values in zoomed.items()]
    out["note"] = NOTE
    if note := solve_note(ops, zoomed):
        out["solve_note"] = note
    return out


def solve_note(ops: Ops, zoomed: dict[Key, list]) -> str | None:
    """What to say when the image is refocused at position 1 only, although the positions differ."""
    if int(ops.cv.ZoomCount) < 2 or Key("paraxial_image_solve") in zoomed:
        return None
    moves = any(k.parameter in ("thickness", "radius", "glass") and v != [v[0]] * len(v) for k, v in zoomed.items())
    solve = ops.soft(lambda: str(ops.eva(f"(TYP SOL THI S{int(ops.cv.SurfaceCount) - 2})")))[0]
    return SOLVE_NOTE if moves and solve == "PIM" else None


_FIRST_ORDER = {"efl": "EFL", "fno": "FNO", "epd": "EPD", "overall_length": "OAL", "image_distance": "IMD"}


def first_order(ops: Ops) -> list[dict[str, Any]]:
    """Focal length and the like at each zoom position; null where CODE V has no value."""
    rows = []
    for z in range(1, int(ops.cv.ZoomCount) + 1):
        row: dict[str, Any] = {"zoom": z}
        for name, item in _FIRST_ORDER.items():
            value, errors, _ = ops.soft(lambda: ops.eva(f"({item} Z{z})"))
            row[name] = None if errors else value
        rows.append(row)
    return rows
