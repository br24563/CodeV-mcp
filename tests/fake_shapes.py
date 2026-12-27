"""Aspheres and decenters for the stand-in CODE V, with what the real one accepts and silently changes:

- a plain command on a zoomed value sets it at every zoom position
- a value that follows a pickup keeps its value, whatever is entered; varying it deletes the pickup
- the decenters of a REV surface come back with rounding noise
- a change of surface type drops what the new type cannot hold, and the zoom positions of what it keeps
- entering a tilt on a surface that returns to another one replaces the return, and the other way round
- DEC is not a kind of decenter: it adds decenter tolerances to the surface
- on the object and image a decenter is always decenter-and-return

A surface keeps ``typ sur``, ``typ dec``, ``shape``, ``dec``, ``ret``, ``codes`` and ``zoomed``.
"""

from __future__ import annotations

import re
from typing import Any

EVEN = dict(zip("ABCDEFGHJ", range(4, 21, 2)))
DEC = ("XDE", "YDE", "ZDE", "ADE", "BDE", "CDE", "XOD", "YOD", "ZOD")
CODES = {"KC": "K", "CCF": "CUF", "SCC": "SCO", **{a + "C": a for a in EVEN},
         **{d[0] + ("DC" if d.endswith("DE") else "OC"): d for d in DEC}}
SPS_LIMIT = {"SPS ODD": 31, "SPS QBF": 17, "SPS QCN": 17}
RADIUS = {"SPS QBF": 1, "SPS QCN": 2}  # the coefficient that holds the normalization radius
DONE = "Command End:\r\n"


def kind_of(s: dict) -> str:
    return s.get("typ sur", "SPH")


def holds(s: dict, item: str, n: int) -> bool:
    kind = kind_of(s)
    if item in DEC:
        return True
    if item == "SCO":
        return kind in SPS_LIMIT and 1 <= n <= SPS_LIMIT[kind] and n != {"SPS QBF": 2, "SPS QCN": 3}.get(kind)
    return kind == "ASP" and (item in EVEN or item in ("K", "CUF")) or kind == "CON" and item == "K"


def _key(item: str, n: int) -> tuple:
    return (item, n)


def _follow(fake: Any) -> None:
    for item, n, to, source, m, origin, scale in fake.pickups:
        a, b = fake.surfaces[to], fake.surfaces[origin]
        store = "dec" if item in DEC else "shape"
        a.setdefault(store, {})[_key(item, n)] = scale * b.get(store, {}).get(_key(source, m), 0.0)


def _convert(fake: Any, k: int, new: str) -> None:
    s = fake.surfaces[k]
    old, shape = kind_of(s), s.get("shape", {})
    if any(p[2] == k and p[0] not in DEC for p in fake.pickups):
        fake._events.OnCodeVWarning(f"Warning: Cannot change the shape of surface {k} because it is picked up.")
        return
    conic_key = lambda t: ("SCO", 1) if t in ("SPS ODD", "SPS QCN") else ("K", 0)  # noqa: E731
    moves = {conic_key(old): conic_key(new)}
    if {old, new} == {"ASP", "SPS ODD"}:
        for letter, power in EVEN.items():
            pair = ((letter, 0), ("SCO", power + 1))
            moves[pair[0] if old == "ASP" else pair[1]] = pair[1] if old == "ASP" else pair[0]
    elif old == new:
        moves = {key: key for key in shape}
    s["typ sur"] = new
    for part in ("shape", "codes", "zoomed"):
        kept = {}
        for key, value in s.get(part, {}).items():
            if key[0] in DEC:
                kept[key] = value
            elif key in moves and holds(s, *moves[key]) and part != "zoomed":
                kept[moves[key]] = value
        s[part] = kept
    if new in RADIUS and old != new:
        s["shape"][("SCO", RADIUS[new])] = s["cir"] or s.get("sd", 5.0)
    fake.pickups = [p for p in fake.pickups if p[5] != k or p[0] in DEC or holds(s, p[3], p[4])]


def _undecenter(fake: Any, k: int) -> None:
    s = fake.surfaces[k]
    s["typ dec"], s["dec"] = "", {}
    s.pop("ret", None)
    for part in ("codes", "zoomed"):
        s[part] = {key: v for key, v in s.get(part, {}).items() if key[0] not in DEC}


def command(fake: Any, up: str) -> str | None:
    """Carry out a command about shapes or decenters; None for any other."""
    end = len(fake.surfaces) - 1
    if m := re.fullmatch(r"(SPH|CON|ASP|SPS (?:ODD|QBF|QCN)) (S\w+)", up):
        _convert(fake, fake._surface(m.group(2)), m.group(1))
        return DONE
    if m := re.fullmatch(r"(DEC|DAR|BEN|REV) (S\w+)", up):
        k, kind = fake._surface(m.group(2)), m.group(1)
        s = fake.surfaces[k]
        if k in (0, end) and kind in ("BEN", "REV"):
            fake._events.OnCodeVError(f"Error: {kind} is not valid on the image surface")
        elif kind == "DEC":
            fake.tolerances += [f"DLX S{k}", f"DLY S{k}"]
        else:
            s.pop("ret", None)
            s["typ dec"] = kind
        return DONE
    if m := re.fullmatch(r"DEL (DDA|DAR|BEN|REV) (S\w+)", up):
        k = fake._surface(m.group(2))
        if m.group(1) == "DDA":
            _undecenter(fake, k)
            fake.pickups = [p for p in fake.pickups if not (p[0] in DEC and k in (p[2], p[5]))]
        elif fake.surfaces[k].get("typ dec") == m.group(1):
            fake.surfaces[k]["typ dec"] = "DDA"
        return DONE
    if m := re.fullmatch(r"RET (S\w+) (S\w+)", up):
        k, to = fake._surface(m.group(1)), fake._surface(m.group(2))
        if to >= k:
            fake._events.OnCodeVError("Error: Surface returned to must precede the RET surface")
            return DONE
        _undecenter(fake, k)
        fake.surfaces[k].update({"typ dec": "RET", "ret": to})
        return DONE
    m = re.fullmatch(r"([A-Z]{1,3}) (S\w+)(?: C(\d+))? (\S+)", up)
    if not m or not (m.group(1) in CODES or m.group(1) in DEC or m.group(1) in EVEN or m.group(1) in ("K", "CUF", "SCO")):
        return None
    word, k, n, value = m.group(1), fake._surface(m.group(2)), int(m.group(3) or 0), float(m.group(4))
    item, code, s = CODES.get(word, word), word in CODES, fake.surfaces[k]
    if not holds(s, item, n):
        fake._events.OnCodeVError(f"Error: Surface   {k} is wrong type for code   {word}")
        return DONE
    if item in DEC and s.get("typ dec", "") in ("", "RET"):
        _undecenter(fake, k)
        s["typ dec"] = "DDA" if 0 < k < end else "DAR"
    followed = next((p for p in fake.pickups if (p[2], p[0], p[1]) == (k, item, n)), None)
    if code:
        if followed:
            fake.pickups.remove(followed)
            fake._events.OnCodeVWarning(f"Warning: (PIK {item} S{k}) has been deleted.")
        s.setdefault("codes", {})[_key(item, n)] = int(value)
    elif not followed:
        if _key(item, n) in s.get("zoomed", {}):
            s["zoomed"][_key(item, n)] = [value] * fake.ZoomCount
        s.setdefault("dec" if item in DEC else "shape", {})[_key(item, n)] = value
        dec = s.get("dec", {})
        if s.get("typ dec") == "REV" and dec.get(("YDE", 0)) and dec.get(("ADE", 0)) and not dec.get(("ZDE", 0)):
            dec[("ZDE", 0)] = 4.440892098500626e-16  # CODE V keeps the inverse, and turns it back to show it
    _follow(fake)
    return DONE


def _coefficient(kind: str, n: int) -> str:
    if n == 1 and kind != "SPS QBF":
        return "K"
    return "NRADIUS" if RADIUS.get(kind) == n else f"C{n}"


def written(fake: Any) -> str:
    """The lens as WRL writes it."""
    end = len(fake.surfaces) - 1
    lines = ['RDM;LEN       "VERSION: 1"', f"TITLE '{fake.title}'", "DIM   M"]
    for k, s in enumerate(fake.surfaces):
        lines.append(f"{'SO' if k == 0 else 'SI' if k == end else 'S '}    {s['rdy'] if s['rdy'] < 1e10 else 0.0} {s['thi']} {s['gla']}")
        kind, shape, codes = kind_of(s), s.get("shape", {}), s.get("codes", {})
        if kind.startswith("SPS"):
            lines.append(f"  {kind} {shape.get(('SCO', RADIUS.get(kind)), 0.0)}")
            for _, n in sorted(set(shape) | {key for key in codes if key[0] == "SCO"}):
                name = _coefficient(kind, n)
                lines.append(f"  SCO {name} {shape.get(('SCO', n), 0.0)!r}; SCC {name} {codes.get(('SCO', n), 100)}")
        elif kind != "SPH":
            lines.append(f"  {kind}")
            lines.append(f"  K   {shape.get(('K', 0), 0.0)!r}")
            if kind == "ASP":
                lines += [f"  CUF {shape.get(('CUF', 0), 0.0)!r}",
                          "  " + "; ".join(f"{a} {shape.get((a, 0), 0.0)!r}" for a in EVEN)]
            lines += [f"  {a}C {v}" for (a, _), v in codes.items() if a not in DEC and v != 100]
        if s.get("typ dec") in ("ARR", "EAR"):
            lines.append(f"  {s['typ dec']}" + " 1.0 1.0 0.0 1.5 1.5" * (s["typ dec"] == "ARR"))
        elif s.get("typ dec") == "RET":
            lines.append(f"  RET S{s['ret']}")
        elif s.get("typ dec"):
            if s["typ dec"] != "DDA":
                lines.append(f"  {s['typ dec']}")
            values = s.get("dec", {})
            lines.append("  " + "; ".join(f"{d} {values.get((d, 0), 0.0)!r}" for d in DEC))
            code = {v: c for c, v in CODES.items()}
            lines += [f"  {code[d]} {v}" for (d, _), v in codes.items() if d in DEC and v != 100]
    if fake.ZoomCount > 1:
        lines.append(f"ZOO   {fake.ZoomCount}")
        for k, s in enumerate(fake.surfaces):
            for (item, n), values in s.get("zoomed", {}).items():
                target = f"S{k}" + (f" C{n}" if n else "")
                lines.append(f"ZOO   {item} {target} " + " ".join(repr(v) for v in values))
    for item, n, to, source, m, origin, scale in fake.pickups:
        lines.append(f"PIK   {item} S{to} Z1{f' C{n}' if n else ''} {source} S{origin} Z1{f' C{m}' if m else ''} {scale}")
    return "\n".join([*lines, "GO", ""])
