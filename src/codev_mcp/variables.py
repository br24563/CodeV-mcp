"""Every value that optimization may move, read from the lens written out as commands.

The surface table of the lens listing shows radius, thickness and glass at the
first zoom position, and some kinds of variable are nowhere in the listing (the
blaze depth of an ideal grating). The database items (VAR Ik) go stale once a
control code is changed. ``WRL`` writes every control code there is: 0 is
variable, 1 to 99 with either sign is a coupling group, 100 is frozen and
mostly left out. The file is deleted once it is read.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

from codev_mcp import snapshots, terms
from codev_mcp.engine import CodeVError, Ops

FROZEN = 100
# The control codes with typed names in the tools, and the database item of each name.
PARAMETER_CODES = {"radius": "CCY", "thickness": "THC", "glass": "GLC"}
_PARAMETERS = {code: name for name, code in PARAMETER_CODES.items()}
_PARAMETER_ITEMS = {"radius": "RDY", "thickness": "THI", "glass": "GLA"}
# Every other control code CODE V has, and the item it controls, which names it.
ITEMS = {
    # aspheres: conic, polynomial, Fresnel base, splines
    "KC": "K", "AC": "A", "BC": "B", "CC": "C", "DC": "D", "EC": "E", "FC": "F", "GC": "G", "HC": "H", "JC": "J",
    "CCF": "CUF", "SC0": "SP0", "SC1": "SP1", "SC2": "SP2", "SC3": "SP3", "SC4": "SP4",
    # anamorphic surfaces
    "CCX": "CUX", "KYC": "KY", "KXC": "KX", "ARC": "AR", "BRC": "BR", "CRC": "CR", "DRC": "DR",
    "APC": "AP", "BPC": "BP", "CPC": "CP", "DPC": "DP",
    # holograms and gratings
    "CX1": "HX1", "CY1": "HY1", "CZ1": "HZ1", "CI1": "HI1", "CX2": "HX2", "CY2": "HY2", "CZ2": "HZ2", "CI2": "HI2",
    "HCC": "HCO", "ROC": "GRO", "RSC": "GSP", "RXC": "GRX", "RYC": "GRY", "RZC": "GRZ", "BLC": "BLD",
    # decenters and tilts
    "XDC": "XDE", "YDC": "YDE", "ZDC": "ZDE", "XOC": "XOD", "YOC": "YOD", "ZOC": "ZOD",
    "ADC": "ADE", "BDC": "BDE", "CDC": "CDE",
    # special and user-defined surfaces, modules
    "SCC": "SCO", "UCC": "UCO", "UMC": "UMO", "MCC": "MCO", "FLC": "MFL", "RDC": "MRD", "FFC": "MFF", "BFC": "MBF",
    "EPC": "MEN", "FDC": "MFD", "EDC": "MED",
    # glasses across a surface, gradient index, accommodation (per field)
    "GC1": "GL1", "GC2": "GL2", "GRC": "GRN", "CCM": "ACM",
}
_STATEMENT = re.compile(r"""(?:[^;"']|"[^"]*"|'[^']*')+""")
_SURFACE = re.compile(r"(SO|SI|S|N)\s")  # N: in a non-sequential range
_INTEGER = re.compile(r"[+-]?\d{1,3}")


def write(ops: Ops, folder: str) -> str:
    """The lens as commands, by way of a file in CODE V's starting directory, where it can write."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    path = snapshots.work_copy(Path(folder), "variables").with_suffix(".seq")
    try:
        r = ops.cmd(f'wrl "{path}"')
        if r["errors"] or not path.is_file():
            raise CodeVError("CODE V could not write the lens as commands. " + "; ".join(r["errors"]))
        return path.read_text(encoding="utf-8", errors="replace")
    finally:
        path.unlink(missing_ok=True)


def statements(text: str, surfaces: int) -> Iterator[tuple[str, list[str], bool]]:
    """Each statement of a written lens: the surface it stands under (``S3``, or ``""``), its words, and whether it
    gives one value per zoom position. Raises CodeVError when the text does not have the lens's surfaces.
    """
    count = 0
    for line in text.replace("&\n", " ").splitlines():
        if starts := _SURFACE.match(line):  # surfaces in order; what belongs to one is indented under it
            count += 1
        current = f"S{count - 1}" if count and (starts or line[:1].isspace()) else ""
        for statement in _STATEMENT.findall(line):
            words = statement.split()
            if zoomed := words[:1] == ["ZOO"]:
                words = words[1:]
            if words:
                yield current, words, zoomed
    if count != surfaces:
        raise CodeVError(f"The lens written as commands has {count} surfaces, not {surfaces}.")


def target_of(word: str, surfaces: int) -> str:
    return {"SO": "S0", "SI": f"S{surfaces - 1}"}.get(word, word)


def _control_codes(text: str, surfaces: int) -> dict[tuple, tuple[list[int], bool]]:
    """(code, target, coefficient) -> its values, and whether they are one per zoom position.

    The target is a surface (``S3``) or a field (``F1``).
    """
    found: dict[tuple, tuple[list[int], bool]] = {}
    kinds: dict[str, str] = {}  # of the special surfaces
    for current, words, zoomed in statements(text, surfaces):
        if words[0] == "SPS":
            kinds[current] = " ".join(words[:2])
        if words[0] not in _PARAMETERS and words[0] not in ITEMS:
            continue
        end = len(words)
        while end > 1 and _INTEGER.fullmatch(words[end - 1]):
            end -= 1
        values = [int(v) for v in words[end:]]
        if not values:
            continue
        code, qualifiers = words[0], words[1:end]
        named = next((q for q in qualifiers if re.fullmatch(r"[SF]\d+|SO|SI", q)), "")
        target = target_of(named, surfaces)
        coefficient = " ".join(q for q in qualifiers if q != named)
        if code == "SCC" and zoomed:  # by number here, though by name under the surface
            coefficient = next((name for name in ("K", "NRADIUS") if (code, target, name) in found
                                and terms.number(kinds.get(target, ""), name) == coefficient), coefficient)
        position = re.fullmatch(r"Z(\d+)", coefficient)
        if code == "GC1" and position:  # a zoomed glass: one statement per position
            key = ("GLC", target or current, "")
            zoomed_glass = found[key][0] if key in found and found[key][1] else []
            found[key] = (zoomed_glass + values, True)
        elif code == "CCM" and not target:  # one per field
            found.update({(code, f"F{k}", coefficient): ([v], False) for k, v in enumerate(values, start=1)})
        else:
            found[(code, target or current, coefficient)] = (values, zoomed)
    return found


def is_code(word: str) -> bool:
    """Whether a statement gives control codes rather than values."""
    return word in _PARAMETERS or word in ITEMS


def glass_name(ops: Ops, n: str) -> str:
    """The glass after a surface as set_surface accepts it: NAME_CATALOG, since a name can be in several catalogs.

    ``n`` is a surface qualifier, with a zoom position (``S3 Z2``) if it matters. Air, glass codes in no catalog, model
    glasses and private glasses (defined in the lens itself) have the name CODE V gives alone.
    """
    name = str(ops.eva(f"(GLA {n})"))
    if name in ("", "AIR"):
        return name
    catalog, _, _ = ops.soft(lambda: str(ops.eva(f"(GLA CAT {n})")))
    return f"{name}_{catalog}" if catalog and catalog != "PRIVATE" else name


def _qualifier(target: str) -> str:
    return "SO" if target == "S0" else target


def read(ops: Ops, folder: str) -> dict[str, list[dict]]:
    """The lens's variables and coupled values.

    Each entry has ``surface`` (or ``field``) and ``parameter``: radius,
    thickness, glass, or CODE V's name with ``code``, its control code, and
    ``name``, what it is called in ``set_variables`` if that covers it.
    ``zooms`` is given for a value that is zoomed, whose code can differ by
    position. Raises CodeVError when the lens cannot be written or read.
    """
    out: dict[str, list[dict]] = {"variables": [], "coupled": []}
    found = _control_codes(write(ops, folder), int(ops.cv.SurfaceCount))
    # By surface, radius to glass first; what belongs to no surface comes last.
    order = sorted(found, key=lambda k: (k[1][:1] != "S", int(k[1][1:] or 0), k[0] not in _PARAMETERS))
    kinds: dict[str, str] = {}
    for key in order:
        code, target, coefficient = key
        values, zoomed = found[key]
        entry: dict[str, Any] = {{"S": "surface", "F": "field"}[target[0]]: int(target[1:])} if target else {}
        if code in _PARAMETERS:
            entry["parameter"] = _PARAMETERS[code]
        else:
            entry["parameter"] = f"{ITEMS[code]} {coefficient}".strip()
            if target[:1] == "S" and target not in kinds:
                kinds[target] = str(ops.soft(lambda: ops.eva(f"(TYP SUR {_qualifier(target)})"))[0] or "")
            number = terms.number(kinds.get(target, ""), coefficient)
            entry["code"] = " ".join(w for w in (code, _qualifier(target), number) if w)
            if name := terms.name_of(kinds.get(target, ""), ITEMS[code], number):
                entry["name"] = name
        for value in dict.fromkeys(values):
            if value == FROZEN:
                continue
            row = dict(entry)
            if zoomed:
                row["zooms"] = [z for z, v in enumerate(values, start=1) if v == value]
            if value == 0:
                out["variables"].append(row)
            else:
                out["coupled"].append({**row, "group": value})
    return out


def value_items(entry: dict) -> dict[str, str]:
    """Label -> database item of a variable's value: one, or one per zoom position it varies at."""
    target = f"S{entry['surface']}" if "surface" in entry else f"F{entry['field']}" if "field" in entry else ""
    item, _, coefficient = entry["parameter"].partition(" ")
    if item == "SCO":
        coefficient = entry["code"].split()[-1]  # CODE V writes some by name (K, NRADIUS) but reads them by number only
    words = [_PARAMETER_ITEMS.get(item, item), _qualifier(target), coefficient]
    label = f"{target} {entry['parameter']}".strip()
    zooms = entry.get("zooms")
    if zooms is None:
        return {label: f"({' '.join(w for w in words if w)})"}
    return {f"{label} Z{z}": f"({' '.join(w for w in (*words, f'Z{z}') if w)})" for z in zooms}
