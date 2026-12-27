"""Reverse a system end for end, with CODE V's own macro, and prove that it was reversed.

``CV_MACRO:reverse_system`` turns the surfaces round: shapes, glasses,
apertures, control codes and tolerances. It leaves work to do. It drops solves
and pickups without a word, makes every default aperture a real one, sets a
numerical aperture for a paraxial beam that is not the lens's, and stops or
ends CODE V for some lenses unless their fields and vignetting are out of the way.

So the lens is prepared for it, then given the aperture, fields and vignetting
that send the same light back, and then compared with what it was:

- every statement of the lens written as commands (WRL) must be there again,
  on the surface or in the space it now belongs to, and nothing else;
- the reference rays of every field and zoom position, sent back from where
  they reached the image, must pass every surface at the points they did.

Surface k of n becomes n - k, and the space behind surface k the one behind
n - k - 1. If anything does not agree, the lens is put back as it was.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from codev_mcp import edits, snapshots, sysdata, terms, variables
from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.sysdata import INFINITE

MACRO = "in CV_MACRO:reverse_system"
# Decenters stay local to their surfaces, which is right for all but some, such as fold mirrors with an offset.
# The other way places every surface in global coordinates.
LOCAL, GLOBAL = "L", "G"
DONE = "System has been reversed"
DEADLINE_S = 240.0  # the sample lenses take a few seconds
RAYS = {1: "chief", 2: "+Y", 3: "-Y", 4: "+X", 5: "-X"}
POINT_TOLERANCE = 2e-5  # of a ray's position on a surface, as a part of the beam's size there
CHIEF_TOLERANCE = 1e-3  # for CODE V's own chief rays, which it aims at the stop less closely
PER_LINE = 30  # values asked for in one command
AIM = 1e-7  # how close a ray must come to its point in the stop, as a part of the beam there
UNVIGNETTED = 1e-6
NOTE = ("Surface k is now surface n - k, n being the image. Every statement of the lens was found again on its surface or in "
        "its space, and the reference rays of every field and zoom position, sent back from the image, pass every surface "
        "where they did before. The old image distance and defocus together are the new object distance. The new fields "
        "are the points (or, for an image at infinity, the angles) at which the chief rays reached the image; the "
        "aperture is the numerical aperture, or the beam diameter, that the lens had at its image, and vignetting has "
        "the edge rays meet the stop where they did. Thicknesses, "
        "radii and aspheric terms have the signs that the new direction of the light gives them.")
TURNED_NOTES = {"Y": " The lens was turned about the Y axis: its X axis, and X of its fields, point the other way.",
                "X": " The lens was turned about the X axis: its Y axis, and Y of its fields, point the other way."}
PLACED_NOTE = (" The decenters of this lens cannot be taken the other way as they are, so CODE V placed every surface in global "
               "coordinates (GLB); spaces and decenters have other values than before.")

FAILING_NOTE = (" The rays in rays_failing do not get through from the new fields: a field is now the one point that its chief ray "
                "reached, and the lens's aberrations sent its edge rays to others.")

# -- the lens as statements -------------------------------------------------------

_GAP_ITEMS = {"THI", "THC", "GLA", "GLC", "GCH", "GL2", "DLT", "DLN", "DLV", "HOM"}  # of the space behind a surface
_REPLACED = {"RDM", "LEN", "UID", "GO", "EPD", "FNO", "NA", "NAO", "XAN", "YAN", "XOB", "YOB", "XIM", "YIM", "XRI", "YRI",
             "VUX", "VLX", "VUY", "VLY", "AFC", "ACM", "CCM", "ADM"}  # set anew for the reversed lens, or no part of it
_SOLVES = {"PIM", "RED", "CUY", "THI"}  # as statements of their own under a surface, these are solves
_RULES = {"TEL": "telecentric object space", "WID": "wide-angle ray aiming"}  # about the old object space
_REFUSED = {
    "AFI": "The lens is afocal with CODE V's perfect lens behind it (AFI), which has no counterpart in front of the reversed "
           "one. Make the image space afocal (AFC YES) on a copy of the lens and reverse that",
    "ZOO +AFC": "The lens is afocal at some zoom positions only. Reverse a copy that has only one kind",
    "FOC": "The image is on another surface at another zoom position (FOC), so the lens has no one end to start from",
}
_DECENTER_WORDS = {*terms.DECENTERS.values(), "DAR", "REV", "BEN", "RET", "XOD", "YOD", "ZOD"}
_APERTURES = {"CIR", "REX", "REY", "ELX", "ELY", "ADX", "ADY", "ARO"}
_SURFACES = re.compile(r"S(\d+)(?:\.\.(\d+))?$")


def _plain(word: str, sign: int = 0) -> str:
    """A number without its sign, which reversing changes for some and the rays check; or times ``sign``."""
    try:
        return f"{float(word) * sign + 0.0 if sign else abs(float(word)):.9g}"
    except ValueError:
        return word


def _statements(text: str, count: int, turn: bool, placed: bool = False, flip: tuple[int, int] = (1, 1)) -> Counter:
    """Every statement with the surface or space it is about, by its number in the reversed lens (``turn``) or its own.

    The object distance, image distance and defocus are left out: they are
    not the same distances afterwards. The rays check them. ``placed`` leaves
    out all distances and decenters, for surfaces in global coordinates.
    ``flip`` has the signs that X and Y get. Only apertures need them: a ray
    does not show on which side of a surface its aperture is.
    """
    signs = {"ADX": flip[0], "ADY": flip[1], "ARO": flip[0] * flip[1]}
    last = count - 1

    def place(number: int, gap: bool) -> int:
        return (last - number - gap) if turn else number

    out: Counter = Counter()
    medium, ends = "AIR", {0, last - 1, last}
    for current, words, zoomed in variables.statements(text, count):
        item = words[0]
        here = int(current[1:]) if current else -1
        if current and item in ("S", "SO", "SI", "N") and not zoomed:
            glass = words[3] if len(words) > 3 else "AIR"
            mirror = glass == "REFL"
            if mirror:
                out[f"S{place(here, False)} REFL"] += 1
            else:
                medium = glass  # light stays in the same one after a mirror
            out[f"S{place(here, False)} radius {_plain(words[1])}"] += 1
            if here < last:
                out[f"S{place(here, True)} medium {medium}"] += 1
            if here not in ends and not placed:
                out[f"S{place(here, True)} thickness {_plain(words[2])}"] += 1
            continue
        if not current and item in _REPLACED or zoomed and (item in _REPLACED or item.isdigit()):
            continue
        said, about, name = [], here, item
        for word in words:
            if word in ("SO", "SI"):
                word = f"S{0 if word == 'SO' else last}"
            if m := _SURFACES.match(word):
                a = int(m[1])
                b = int(m[2] or a)
                gap = name in _GAP_ITEMS
                a, b = sorted((place(a, gap), place(b, gap)))
                about = int(m[1]) if about < 0 else about
                said.append(f"S{a}" + (f"..{b}" if m[2] else ""))
            else:
                name = word if word.isalpha() else name
                said.append(_plain(word, signs.get(item, 0)))
        if current and not zoomed:
            said.insert(0, f"S{place(here, item in _GAP_ITEMS)}")
        values = said[-(len(said) - 1):]
        if item in ("THI", "THC") and (placed or about in ends):
            continue
        if item == "GLB" or placed and (item in _DECENTER_WORDS or variables.ITEMS.get(item) in _DECENTER_WORDS):
            continue
        if item in ("ADX", "ADY") and values == ["0"]:
            continue  # an aperture that is not offset
        if item in _DECENTER_WORDS and (item not in terms.DECENTERS.values() or all(v in ("0", "100") for v in values if v[:1].isdigit())):
            continue  # how a decenter is said changes when it is taken the other way; what it does, the rays check
        if all(v == "100" for v in values if v[:1].isdigit()) and item in variables.ITEMS:
            continue  # frozen, as without the statement
        out[("ZOO " if zoomed else "") + " ".join(said)] += 1
    return out


def _dependent(text: str, count: int) -> list[str]:
    """What cannot be taken over: solves and pickups, whose meaning follows the light, and rules for the old object space."""
    out = []
    for current, words, zoomed in variables.statements(text, count):
        item = words[0]
        if current and not zoomed and item in _SOLVES:
            out.append(f"the solve {' '.join(words)} on surface {'SI' if int(current[1:]) == count - 1 else current[1:]}")
        elif item == "PIK":
            out.append("the pickup " + " ".join(words[1:]))
        elif not current and item in _RULES:
            out.append(f"{_RULES[item]} ({item})")
    return out


# -- the light --------------------------------------------------------------------

Point = tuple[float, float]


@dataclass
class _Ray:
    zoom: int
    field: int
    ray: int
    points: list[Point]  # on every surface, object and image included, to 6 digits
    stop: Point  # these with all digits
    image: tuple[float, float, float]
    enters: Point  # slopes in object space and in image space
    leaves: Point


@dataclass
class _Light:
    """The beams of a lens at one zoom position."""

    infinite_object: bool
    infinite_image: bool
    object_distance: float
    image_distance: float  # from the last surface to the image surface, with the defocus
    apertures: dict[str, float]
    width: float  # of the paraxial beam at the image, its diameter for an image at infinity
    reference: int


def _values(ops: Ops, items: list[str], fine: bool = False) -> list[float]:
    """Many database items by a few WRI commands, where reading each by itself takes ten times as long.

    CODE V writes 6 digits, or 8 with ``fine``. Raises CodeVError if one of them has no value.
    """
    out: list[float] = []
    for start in range(0, len(items), PER_LINE):
        some = items[start:start + PER_LINE]
        r = ops.cmd("WRI " + " ".join(f"num_to_str(({i}))" if fine else f"({i})" for i in some))
        said = [w for line in str(r.get("output", "")).splitlines() if not line.startswith("Command End") for w in line.split()]
        try:
            numbers = [float(w) for w in said]
        except ValueError:
            numbers = []
        if r["errors"] or len(numbers) != len(some):
            raise CodeVError("; ".join(r["errors"]) or f"CODE V gave no values for {' '.join(some[:3])}...")
        out += numbers
    return out


def _pairs(values: list[float]) -> list[Point]:
    return list(zip(values[::2], values[1::2]))


def _number(ops: Ops, item: str) -> float:
    return float(ops.eva(f"({item})"))


def _slopes(ops: Ops, what: str) -> Point:
    l, m, n = (_number(ops, f"{c} {what}") for c in "LMN")
    return l / n, m / n


def _light(ops: Ops, zoom: int, last: int) -> _Light:
    at = f"Z{zoom}"
    return _Light(
        infinite_object=abs(_number(ops, f"THI S0 {at}")) >= INFINITE,
        infinite_image=_number(ops, "AFC") == 1.0,
        object_distance=_number(ops, f"THI S0 {at}"),
        image_distance=_number(ops, f"THI S{last - 1} {at}") + _number(ops, f"THI S{last} {at}"),
        apertures={k: abs(_number(ops, f"{k} {at}")) for k in ("NA", "NAO")},
        width=2 * abs(_number(ops, f"HMY S{last} {at}")),
        reference=int(_number(ops, f"REF {at}")),
    )


def _settle(ops: Ops) -> None:
    """After a ray: CODE V can hand over what it has to say with the call after it, which must not be one that matters."""
    ops.soft(lambda: ops.eva("(STO)"))


def _rays(ops: Ops, zooms: int, last: int, stop: int) -> list[_Ray]:
    """The reference rays. One that fails is left out, but every chief ray is needed."""
    out = []
    for z in range(1, zooms + 1):
        for f in range(1, int(ops.cv.FieldCount) + 1):
            for r in RAYS:
                def trace() -> _Ray:
                    at = f"R{r} F{f}"
                    points = _pairs(_values(ops, [f"{c} {at} S{s} Z{z}" for s in range(last + 1) for c in "XY"]))
                    there = _number(ops, f"X {at} S{stop} Z{z}"), _number(ops, f"Y {at} S{stop} Z{z}")
                    image = tuple(_number(ops, f"{c} {at} S{last} Z{z}") for c in "XYZ")
                    return _Ray(z, f, r, points, there, image, _slopes(ops, f"{at} S0 Z{z}"), _slopes(ops, f"{at} S{last} Z{z}"))

                ray, errors, _ = ops.soft(trace)
                if ray and not errors:
                    out.append(ray)
                    continue
                _settle(ops)
                if r == 1:
                    raise CodeVError(f"The chief ray of field {f} does not get through the lens as it is, so the field "
                                     f"of the reversed lens is not known: {'; '.join(dict.fromkeys(errors))}")
    return out


def _run(ops: Ops, text: str) -> None:
    if errors := ops.soft(lambda: ops.cmd(text))[1]:
        raise CodeVError(f"CODE V did not accept {text}: " + "; ".join(errors))


def _set_fields(ops: Ops, points: list[list[Point]], infinite: bool) -> None:
    """Fields at ``points[zoom - 1][field - 1]``: object heights, or angles for an object at infinity."""
    names = ("XAN", "YAN") if infinite else ("XOB", "YOB")
    if infinite:
        points = [[tuple(math.degrees(math.atan(c)) for c in p) for p in zoom] for zoom in points]
    for i in (1, 0):  # Y first: entering it can set X to 0
        _run(ops, f"{names[i]} " + " ".join(f"{p[i]:.15g}" for p in points[0]))
    for i in (0, 1):
        for f in range(len(points[0])):
            values = [zoom[f][i] for zoom in points]
            if any(not math.isclose(v, values[0], rel_tol=1e-12, abs_tol=1e-12) for v in values):
                _run(ops, f"ZOO {names[i]} F{f + 1} " + " ".join(f"{v:.15g}" for v in values))


def _trace(ops: Ops, zoom: int, reference: int, field: int, pupil: Point, surface: int) -> Point | None:
    """Where the ray at these pupil coordinates meets a surface; None if it does not get through."""
    def trace() -> Point | None:
        if float(ops.cv.RAYRSI(zoom, reference, field, 0, [*pupil, 0.0, 0.0])):
            return None
        x, y = _values(ops, [f"X S{surface}", f"Y S{surface}"], fine=True)
        return x, y

    point, errors, _ = ops.soft(trace)
    if errors or point is None:
        _settle(ops)
        return None
    return point


def _aim(ops: Ops, zoom: int, reference: int, field: int, target: Point, surface: int, size: float,
         start: Point = (0.0, 0.0), near: bool = False) -> Point | None:
    """The pupil coordinates of the ray that meets a surface at ``target``, to a small part of the beam's ``size`` there.

    Newton's method, with the slopes measured once and corrected by every step
    (Broyden). ``start`` is where to look first: with aberrations, two rays
    from one point can meet the stop at the same place. With ``near``, a ray
    that does not get through is given by the slopes alone.
    """
    def miss(pupil: Point) -> Point | None:
        at = _trace(ops, zoom, reference, field, pupil, surface)
        return at and (at[0] - target[0], at[1] - target[1])

    pupil, off = start, miss(start)
    if off is None or math.hypot(*off) <= AIM * size:
        return pupil if off else None
    slopes = []
    for x, y in ((1, 0), (0, 1)):
        for step in (0.1, -0.1, 0.01, -0.01, 0.001, -0.001):
            if side := miss((pupil[0] + x * step, pupil[1] + y * step)):
                slopes.append([(side[i] - off[i]) / step for i in (0, 1)])
                break
        else:
            return None
    (a, c), (b, d) = slopes
    guess = None
    for _ in range(40):
        if not (det := a * d - b * c):
            break
        move = ((b * off[1] - d * off[0]) / det, (c * off[0] - a * off[1]) / det)
        guess = guess or (pupil[0] + move[0], pupil[1] + move[1])
        while (there := miss((pupil[0] + move[0], pupil[1] + move[1]))) is None:
            move = move[0] / 2, move[1] / 2  # out of the lens
            if math.hypot(*move) < 1e-9:
                return guess if near else None
        pupil = pupil[0] + move[0], pupil[1] + move[1]
        if math.hypot(*there) <= AIM * size:
            return pupil
        length = move[0] ** 2 + move[1] ** 2
        wrong = [there[i] - off[i] - row[0] * move[0] - row[1] * move[1] for i, row in enumerate(((a, b), (c, d)))]
        a, b = a + wrong[0] * move[0] / length, b + wrong[0] * move[1] / length
        c, d = c + wrong[1] * move[0] / length, d + wrong[1] * move[1] / length
        off = there
    return guess if near else None


# -- the steps ----------------------------------------------------------------------


@dataclass
class _Lens:
    """What there is to know of the lens before it is reversed."""

    text: str
    count: int
    zooms: int
    stop: int
    pupil: str  # EPD, FNO, NA or NAO
    light: list[_Light]  # per zoom position
    rays: list[_Ray]
    vignetting: dict[str, bool]  # whether X, and Y, has any
    mirrors: int

    @property
    def last(self) -> int:
        return self.count - 1

    def turned(self, mode: str) -> tuple[int, int, int]:
        """The signs of X, Y and Z of a point of this lens in the reversed one.

        Light starts along +Z. After an even number of mirrors it still goes
        that way, so the lens has to be turned round, by half a turn about Y
        (LOCAL) or X (GLOBAL); after an odd number it stays as it is. The
        macro's global way gives the mirror image instead of a lens without a
        plane of symmetry, which these signs do not allow.
        """
        if self.mirrors % 2:
            return 1, 1, 1
        return (-1, 1, -1) if mode == LOCAL else (1, -1, -1)


def _look(ops: Ops, text: str) -> _Lens:
    count, zooms, stop = int(ops.cv.SurfaceCount), int(ops.cv.ZoomCount), int(_number(ops, "STO"))
    vignetted = {
        c: any(abs(v) > UNVIGNETTED for v in _values(ops, [
            f"{side}{c} F{f} Z{z}" for side in ("VU", "VL") for f in range(1, int(ops.cv.FieldCount) + 1)
            for z in range(1, zooms + 1)])) for c in "XY"}
    return _Lens(text, count, zooms, stop, sysdata.pupil_type(ops) or "",
                 [_light(ops, z, count - 1) for z in range(1, zooms + 1)], _rays(ops, zooms, count - 1, stop), vignetted,
                 sum(str(ops.eva(f"(RMD S{s})")).strip() != "REFR" for s in range(1, count - 1)))


def _prepare(ops: Ops, was: _Lens) -> None:
    """Leave only what the macro can turn round."""
    codes = variables._control_codes(was.text, was.count)
    for s in range(was.last):
        for kind in ("CUY", "THI"):
            if solve := edits._solve(ops, kind, s):
                ops.soft(lambda: edits._release(ops, kind, s, solve))
                code = "CCY" if kind == "CUY" else "THC"
                if (code, f"S{s}", "") not in codes:  # releasing a solve can make the value a variable
                    _run(ops, f"{code} S{s} {variables.FROZEN}")
    # An angle would move the chief ray of a finite object, which some lenses do not let through.
    fields = ("YAN 0", "XAN 0") if was.light[0].infinite_object else ("YOB 0", "XOB 0")
    for text in ("TEL NO", "WID NO", *fields, "VUX 0", "VLX 0", "VUY 0", "VLY 0"):
        ops.soft(lambda: ops.cmd(text))


def _turn(ops: Ops, mode: str) -> None:
    out, errors, _ = ops.soft(lambda: ops.cmd(f"{MACRO} {mode}"))
    said = " ".join(line.strip() for line in str((out or {}).get("output", "")).splitlines()
                    if line.strip() and not line.startswith(("CODE V>", "Command End")))
    said = re.sub(r"CODE V>\s*(out \w+)?", "", said)
    if DONE not in said:
        raise CodeVError("CODE V's macro does not reverse this lens: " + (" ".join(said.split()) or "; ".join(errors)))


def _codes(text: str, count: int, surface: int) -> list[int] | None:
    """The control codes of the thickness behind a surface, one per zoom position if it is zoomed; None if frozen."""
    values, _ = variables._control_codes(text, count).get(("THC", f"S{surface}", ""), ([variables.FROZEN], False))
    return None if all(v == variables.FROZEN for v in values) else values


def _set_codes(ops: Ops, surface: str, codes: list[int] | None) -> None:
    if codes and len(codes) > 1:
        _run(ops, f"ZOO THC {surface} " + " ".join(map(str, codes)))
    else:
        _run(ops, f"THC {surface} {codes[0] if codes else variables.FROZEN}")


def _position_variables(text: str, count: int) -> dict[str, str]:
    """The variable or coupled spaces and decenters: the command that freezes each, and its name."""
    out = {}
    for (code, target, _), (values, _) in variables._control_codes(text, count).items():
        if (code == "THC" or variables.ITEMS.get(code) in _DECENTER_WORDS) and any(v != variables.FROZEN for v in values):
            out[f"{code} {target} {variables.FROZEN}"] = f"{variables.ITEMS.get(code, 'THI')} {target}"
    return out


def _clear_apertures(text: str, count: int) -> set[int]:
    """The surfaces with a clear aperture of their own; edges, obscurations and holes are other apertures."""
    return {int(current[1:]) for current, words, _ in variables.statements(text, count)
            if current and words[0] in ("CIR", "REX", "ELX") and words[1] not in ("EDG", "OBS", "HOL")}


def _repair(ops: Ops, was: _Lens, folder: str, mode: str) -> None:
    """Take back what the macro adds, and put what it leaves behind at the object and the image in its place."""
    now = variables.write(ops, folder)
    had = {was.last - s for s in _clear_apertures(was.text, was.count)}
    for s in _clear_apertures(now, was.count) - had:
        _run(ops, f"DEL APE S{s} CLR")
    old = list(variables.statements(was.text, was.count))
    flip = dict(zip(("ADX", "ADY"), was.turned(mode)))
    for end, new in ((0, "SI"), (was.last, "S0")):  # it leaves those of the object and the image where they were
        ops.soft(lambda: ops.cmd(f"DEL APE {new}"))
        for current, words, zoomed in old:
            if current == f"S{end}" and words[0] in _APERTURES and not zoomed:
                value = float(words[-1]) * flip.get(words[0], 1)
                _run(ops, f"{' '.join(words[:-1])} {new} {value:.15g}")
    for current, words, zoomed in old:
        if current and words[0] == "GLM" and not zoomed:  # what a mirror is made of; it goes to the space before the mirror
            mirror = was.last - int(current[1:])
            ops.soft(lambda: ops.cmd(f"GP2 S{mirror - 1} AIR"))
            _run(ops, f"GLM S{mirror} {words[1]}")
    if mode == GLOBAL:
        for freeze in _position_variables(now, was.count):
            _run(ops, freeze)
        return
    shifts = {words[0]: float(words[1]) for current, words, zoomed in variables.statements(was.text, was.count)
              if current == f"S{was.last}" and words[0] in ("XDE", "YDE", "ZDE") and not zoomed}
    if shifts:  # the macro takes the tilt of a decentered image surface to the object, but not its shift
        for item, value in shifts.items():
            _run(ops, f"{item} S0 {-value if item == 'ZDE' else value:.15g}")
        _run(ops, "DEL DEC SI")
    _set_codes(ops, "S0", _codes(was.text, was.count, was.last - 1) or _codes(was.text, was.count, was.last))
    _set_codes(ops, f"S{was.last - 1}", _codes(was.text, was.count, 0))
    _set_codes(ops, "SI", None)


def _set_light(ops: Ops, was: _Lens, mode: str) -> None:
    """The distances of object and image, and the aperture: the cone or the beam that the lens had at its image."""
    sign = -1 if was.mirrors % 2 else 1  # distances count along Z, and the light now starts along +Z

    def give(item: str, values: list[float]) -> None:
        if len({f"{v:.12g}" for v in values}) > 1:
            _run(ops, f"ZOO {item} " + " ".join(f"{v:.15g}" for v in values))
        else:
            _run(ops, f"{item} {values[0]:.15g}")

    if mode == LOCAL or was.light[0].infinite_image:
        give("THI S0", [1e11] if was.light[0].infinite_image else [sign * light.image_distance for light in was.light])
    if mode == LOCAL and not was.light[0].infinite_object:
        give(f"THI S{was.last - 1}", [sign * light.object_distance for light in was.light])
    if mode == LOCAL:
        _run(ops, "THI SI 0")
    _run(ops, f"AFC {'YES' if was.light[0].infinite_object else 'NO'}")

    if was.pupil == "NAO":
        item, values = "NA", [light.apertures["NAO"] for light in was.light]
    elif was.light[0].infinite_image:
        item, values = "EPD", [light.width for light in was.light]
    else:
        item, values = "NAO", [light.apertures["NA"] for light in was.light]
    give(item, values)
    for z, value in enumerate(values, 1):
        if not math.isclose(got := abs(_number(ops, f"{item} Z{z}")), value, rel_tol=1e-6):
            raise CodeVError(f"The aperture could not be set: {item} is {got:.6g} instead of {value:.6g}")


def _start(ray: _Ray, light: _Light, turn: tuple[int, int, int]) -> Point:
    """The object point, or the slopes for an object at infinity, from which the ray goes back."""
    if light.infinite_image:
        return _back(ray, turn)
    return turn[0] * ray.image[0], turn[1] * ray.image[1]


def _back(ray: _Ray, turn: tuple[int, int, int]) -> Point:
    """The slopes with which the ray goes back from the image."""
    return turn[0] * turn[2] * ray.leaves[0], turn[1] * turn[2] * ray.leaves[1]


def _name(was: _Lens, ray: _Ray) -> str:
    return f"the {RAYS[ray.ray]} ray of field {ray.field}" + (f" at zoom position {ray.zoom}" if was.zooms > 1 else "")


def _compare(ops: Ops, was: _Lens, ray: _Ray, turn: tuple[int, int, int], which: str = "", part: float = POINT_TOLERANCE) -> float:
    """How far a ray in the lens as it is now, the last one traced or ``which``, is from the old one, as a part of the beam.

    Raises CodeVError if that is more than ``part`` on any surface.
    """
    last, light = was.last, was.light[ray.zoom - 1]
    sizes = [max(math.hypot(*r.points[s]) for r in was.rays) for s in range(last + 1)]
    surfaces = range(1, last) if light.infinite_object else range(1, last + 1)
    zoom = f" Z{ray.zoom}" if which else ""
    back = _pairs(_values(ops, [f"{c}{which} S{k}{zoom}" for k in surfaces for c in "XY"]))
    worst = 0.0
    for k, (x, y) in zip(surfaces, back):
        s, x, y = last - k, turn[0] * x, turn[1] * y
        off = math.hypot(x - ray.points[s][0], y - ray.points[s][1]) / max(sizes[s], 1e-3 * max(sizes[1:last]))
        if off > part:
            raise CodeVError(f"What CODE V's macro made is not this lens reversed: {_name(was, ray)} meets surface {s} of the old lens at ({ray.points[s][0]:.6g}, {ray.points[s][1]:.6g}) "
                             f"and the same surface of the reversed one at ({x:.6g}, {y:.6g}){_gradient(was.text)}")
        worst = max(worst, off)
    if light.infinite_object:
        slopes = _slopes(ops, f"{which} S{last}{zoom}".strip())
        off = math.hypot(*(turn[i] * turn[2] * slopes[i] - ray.enters[i] for i in (0, 1)))
        if off > part:
            raise CodeVError(f"{_name(was, ray)} does not leave the reversed lens in the direction it came from{_gradient(was.text)}")
        worst = max(worst, off)
    return worst


def _check_rays(ops: Ops, was: _Lens, mode: str) -> dict[str, Any]:
    """Send every ray back from where it met the image and compare it with itself on every surface."""
    turn = was.turned(mode)
    sign = -1 if was.mirrors % 2 else 1
    worst = 0.0
    for r in was.rays:
        light = was.light[r.zoom - 1]
        distance = sign * light.image_distance if light.infinite_image else _number(ops, f"THI S0 Z{r.zoom}")
        slopes = _back(r, turn)
        at = [turn[i] * r.image[i] + slopes[i] * (distance - turn[2] * r.image[2]) for i in (0, 1)]  # on the plane at surface 1
        failed, errors, _ = ops.soft(lambda: float(ops.cv.RAYSIN(r.zoom, light.reference, *at, *slopes)))
        _settle(ops)  # it can get through and leave an error all the same; whether it is the old ray is seen below
        if failed or errors:
            raise CodeVError(f"{_name(was, r)} does not get back through the reversed lens{_gradient(was.text)}")
        worst = max(worst, _compare(ops, was, r, turn))
    return {"rays_compared": len(was.rays), "largest_ray_difference": float(f"{worst:.2g}")}


def _set_fields_and_vignetting(ops: Ops, was: _Lens, mode: str, fields: int) -> list[str]:
    """The final fields and, where the lens had vignetting, that with which the edge rays meet the stop where they did.

    Returns the reference rays that do not get through. An edge ray now starts
    from the field's point, not quite where it reached the image, and with
    large aberrations it can miss a surface.
    """
    turn = was.turned(mode)
    chiefs = [[next(r for r in was.rays if (r.zoom, r.field, r.ray) == (z, f, 1)) for f in range(1, fields + 1)]
              for z in range(1, was.zooms + 1)]
    _set_fields(ops, [[_start(r, light, turn) for r in zoom] for zoom, light in zip(chiefs, was.light)],
                was.light[0].infinite_image)
    for text in _weights(was.text, was.count):
        _run(ops, text)
    middle = max(math.hypot(*r.stop) for r in was.rays) or 1.0
    for zoom in chiefs:
        for r in zoom:
            if math.hypot(*r.stop) > CHIEF_TOLERANCE * middle:
                continue  # it did not pass the middle of the stop, as those of a telecentric object need not; now it does
            _, errors, _ = ops.soft(lambda: _compare(ops, was, r, turn, f" R1 F{r.field}", CHIEF_TOLERANCE))
            if errors:
                raise CodeVError("The rays go back as they came, but not from the fields: " + errors[-1].removeprefix("CodeVError: "))

    found: dict[str, list[list[float]]] = {f"V{side}{c}": [[0.0] * fields for _ in was.light] for c in "XY" for side in "UL"}
    if any(was.vignetting.values()):
        first, stop = was.last - 1, was.stop
        size = {s: max(math.hypot(*r.points[s]) for r in was.rays) or 1.0 for s in (first, stop)}
        for z in range(1, was.zooms + 1):
            for f in range(1, fields + 1):
                edge = []
                for r in was.rays:
                    if (r.zoom, r.field) == (z, f) and r.ray != 1:
                        ask = ops, z, was.light[z - 1].reference, f
                        near = _aim(*ask, (turn[0] * r.points[first][0], turn[1] * r.points[first][1]), 1, 100 * size[first], near=True)
                        edge.append(near and (_aim(*ask, (turn[0] * r.stop[0], turn[1] * r.stop[1]), was.last - stop, size[stop], near)
                                              or near))
                if len(edge) < 4 or None in edge:
                    raise CodeVError(f"The vignetting of field {f} is not known, because an edge ray does not get through the "
                                     + ("lens as it is. Set the vignetting so that all four do (SET VIG), then reverse it"
                                        if len(edge) < 4 else "reversed lens"))
                for i, c in enumerate("XY"):
                    if was.vignetting[c]:
                        found[f"VU{c}"][z - 1][f - 1] = 1 - max(p[i] for p in edge)
                        found[f"VL{c}"][z - 1][f - 1] = 1 + min(p[i] for p in edge)
    for item, zooms in found.items():
        clean = [[0.0 if abs(v) < UNVIGNETTED else v for v in zoom] for zoom in zooms]
        for f in range(fields):
            values = [zoom[f] for zoom in clean]
            zoomed = "ZOO " if len(set(values)) > 1 else ""
            _run(ops, f"{zoomed}{item} F{f + 1} " + " ".join(f"{v:.12g}" for v in (values if zoomed else values[:1])))
    failing = []
    for r in was.rays:
        if ops.soft(lambda: _number(ops, f"Y R{r.ray} F{r.field} S{was.last} Z{r.zoom}"))[1]:
            _settle(ops)
            failing.append(_name(was, r))
    return failing


def _weights(text: str, count: int) -> list[str]:
    """The field weights, which the fields lost when they were taken away."""
    return [("ZOO " if zoomed else "") + " ".join(words) for current, words, zoomed in variables.statements(text, count)
            if not current and words[0] == "WTF"]


def _check_statements(ops: Ops, was: _Lens, folder: str, mode: str) -> None:
    want = _statements(was.text, was.count, True, mode == GLOBAL, was.turned(mode)[:2])
    got = _statements(variables.write(ops, folder), was.count, False, mode == GLOBAL)
    for key in [k for k in got if re.fullmatch(r"ZOO (PIM|RED)( NO)+", k)]:
        del got[key]  # no solve at any zoom position
    for key in list(want):
        words = key.removeprefix("ZOO ").split()
        if words[0] == "PIK" or words[0] in _RULES or len(words) > 1 and words[0][:1] == "S" and words[1] in _SOLVES \
                or key.startswith("ZOO") and words[0] in ("PIM", "RED"):
            del want[key]  # given up, as the caller agreed
    lost, gained = list((want - got).elements()), list((got - want).elements())
    if lost or gained:
        raise CodeVError("CODE V's macro does not take over everything in this lens. In the numbering of the reversed lens, "
                         + "; ".join(p for p in (f"missing: {', '.join(lost[:6])}" if lost else "",
                                                 f"added: {', '.join(gained[:6])}" if gained else "") if p))


def _summary(ops: Ops, zooms: int) -> dict[str, Any]:
    out = sysdata.system_data_in(ops)
    last = int(ops.cv.SurfaceCount) - 1
    out["stop"] = int(_number(ops, "STO"))
    out["efl"] = ops.soft(lambda: _number(ops, "EFL"))[0]
    out["image_distance"] = _number(ops, f"THI S{last - 1}") + _number(ops, f"THI S{last}")
    if zooms > 1:
        out["zoom_positions"] = [
            {"zoom": z, "object_distance": _number(ops, f"THI S0 Z{z}"),
             "pupil": {k: _number(ops, f"{item} Z{z}") for k, item in sysdata.PUPIL_TYPES.items()}} for z in range(1, zooms + 1)]
    return out


def _gradient(text: str) -> str:
    """What to add to a failed comparison of rays when the lens has a gradient index."""
    if not re.search(r"^ +URN\b", text, re.MULTILINE):
        return ""
    return (". The lens has gradient-index material: a gradient along the axis is counted from the surface the light enters, and "
            "CODE V's macro leaves its coefficients as they are, so the material would have to be entered anew")


def _ask(given_up: list[str]) -> dict[str, Any]:
    return {"ok": False, "needs_discard": given_up, "error_detail":
            "These cannot be taken over into the reversed lens: " + "; ".join(given_up) + ". With discard they go: solved and "
            "picked-up values stay as they are now. Ask the user unless they said so."}


def reverse_in(ops: Ops, folder: str, copy: Path, discard: bool) -> dict[str, Any]:
    """Reverse the lens, or raise CodeVError with what stands in the way.

    Call it inside ``snapshots.attempt``, which has saved the lens in ``copy``.
    """
    text = variables.write(ops, folder)
    for word, reason in _REFUSED.items():
        if re.search(rf"^(ZOO +)?{word}\b", text, re.MULTILINE):
            raise CodeVError(reason)
    was = _look(ops, text)
    before = _summary(ops, was.zooms)
    fields = int(ops.cv.FieldCount)
    given_up = _dependent(was.text, was.count)
    if given_up and not discard:
        return _ask(given_up)

    def turned(mode: str) -> dict[str, Any]:
        _prepare(ops, was)
        _turn(ops, mode)
        _repair(ops, was, folder, mode)
        _set_light(ops, was, mode)
        return _check_rays(ops, was, mode)

    mode = LOCAL
    try:
        checked = turned(mode)
    except CodeVError:
        if not re.search(r"^ +(XDE|DAR|REV|BEN|RET|GLB)\b", text, re.MULTILINE) or _gradient(text):
            raise
        _settle(ops)
        mode = GLOBAL
        if positions := list(_position_variables(text, was.count).values()):
            given_up.append("the variables " + ", ".join(positions) + " (the surfaces are now placed in global coordinates)")
            if not discard:
                return _ask(given_up)
        _run(ops, f'res "{copy}"')
        checked = turned(mode)
    failing = _set_fields_and_vignetting(ops, was, mode, fields)
    _check_statements(ops, was, folder, mode)
    return {"reversed": True, "before": before, "after": _summary(ops, was.zooms), "verified": checked,
            **({"rays_failing": failing} if failing else {}),
            **({"discarded": given_up} if given_up else {}), "note": NOTE + (
                "" if was.mirrors % 2 else TURNED_NOTES["Y" if mode == LOCAL else "X"]) + (PLACED_NOTE if mode == GLOBAL else "")
            + (FAILING_NOTE if failing else "")}


def reverse_system(engine: CodeVEngine, discard: bool = False) -> dict:
    copy = snapshots.attempt_copy(engine, "before-reverse")
    own: dict[str, Any] = {}

    def fn(ops: Ops) -> dict:
        own.update(snapshots.fingerprint(ops))

        def change() -> dict:
            def run() -> dict:
                try:
                    return reverse_in(ops, engine.start_dir, copy, discard)
                except (CodeVError, ValueError) as exc:
                    return {"ok": False, "error_detail": f"The lens was not reversed. {str(exc).rstrip('.')}."}
                finally:
                    ops.held_warnings()

            out, errors, _ = ops.soft(run)  # what CODE V says on the way is about lenses that do not stay
            return out or {"ok": False, "error_detail": "The lens was not reversed. " + "; ".join(errors)}

        return snapshots.attempt(ops, copy, change)

    started = time.monotonic()
    r = engine.with_ops(fn, DEADLINE_S)
    if not r["ok"] and copy.is_file() and (r.get("session_restarted") or "copy" not in r):  # CODE V stopped, and the lens is gone
        back = engine.with_ops(lambda ops: {"problem": snapshots.put_back(ops, copy, own)})
        if back["ok"] and not back["problem"]:
            copy.unlink(missing_ok=True)
            r = {k: v for k, v in r.items() if k not in ("copy", "differences")}
            r["error_detail"] = (f"CODE V stopped while its macro was reversing the lens, after {time.monotonic() - started:.0f} s. "
                                 "It was started again, and the lens is as it was before the call.")
    return snapshots.name_copy(r, copy)
