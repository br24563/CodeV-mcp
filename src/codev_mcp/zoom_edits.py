"""set_zoom: the number of zoom positions, and values with one entry per position. All or nothing.

CODE V ignores a value for one position of something that is not zoomed (it
only warns), keeps a solved value whatever is entered, and ``EPD Z3 7`` on a
lens specified by f-number changes the specification. So each request is worked
out as one value per position first, sent, and read back at every position. What
else moved with it is reported, and so is everything that is given up when
positions go or a value becomes the same everywhere.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, NamedTuple

from codev_mcp import edits, snapshots, sysdata, terms, variables, zooms
from codev_mcp.apertures import warn_enlarged_beams
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.inputs import glass_error
from codev_mcp.zooms import Key

FLAT = 1e18
_AXES = {"field_x": "X", "field_y": "Y"}
VIGNETTING_NOTE = ("Fields or the aperture changed, and vignetting factors do not follow them. Pass vignetting 'recompute' to set "
                   "them from the apertures at every position.")


class _Refused(Exception):
    """Why a request is not carried out, or did not come out right."""


class _Target(NamedTuple):
    key: Key
    base: str  # the command without a position and a value: "THI S2", "K S1", "FNO"


# -- what a change is about -----------------------------------------------------


def _number(change: dict, kind: str, highest: int, lowest: int = 1) -> int:
    given = change.get(kind)
    if given is None:
        raise _Refused(f"{change['parameter']} needs a {kind} number.")
    if not lowest <= given <= highest:
        raise _Refused(f"There is no {kind} {given}: they go from {lowest} to {highest}.")
    return given


def _target(ops: Ops, change: dict) -> _Target:
    name = change["parameter"].strip()
    if name in zooms.SYSTEM:
        found = _Target(Key(name), zooms.SYSTEM[name])
    elif name in zooms.WAVELENGTH:
        w = _number(change, "wavelength", int(ops.cv.WavelengthCount))
        found = _Target(Key(name, "wavelength", w), f"{zooms.WAVELENGTH[name]} W{w}")
    elif name in zooms.FIELD or name in _AXES:
        f = _number(change, "field", int(ops.cv.FieldCount))
        item = zooms.FIELD.get(name)
        if item is None:
            kind = str(ops.eva("(TYP FLD)")).strip()
            item = _AXES[name] + sysdata.FIELD_TYPES[sysdata.TYPE_NAMES[kind]][0]
        found = _Target(Key(name, "field", f), f"{item} F{f}")
    else:
        s = _number(change, "surface", int(ops.cv.SurfaceCount) - 1, 0)
        n = edits._name(ops, s)
        if name in zooms.SURFACE:
            found = _Target(Key(name, "surface", s), f"{zooms.SURFACE[name]} {n}")
        else:
            found = _shape_target(ops, s, n, terms.normal(name))
    extra = [kind for kind in ("surface", "field", "wavelength") if change.get(kind) is not None and kind != found.key.kind]
    if extra:
        raise _Refused(f"{name} takes no {extra[0]} number.")
    return found


def _shape_target(ops: Ops, s: int, n: str, name: str) -> _Target:
    kind = " ".join(str(ops.eva(f"(TYP SUR {n})")).split())
    where = terms.place(kind, name)
    if where is None:
        if any(name in terms.places(k) for k in terms.NAMES):
            raise _Refused(f"Surface {s} has no {name}: its type is {terms.NAMES.get(kind, kind)}. Change the type with "
                           "set_asphere first (a value of 0 is enough).")
        raise _Refused(f"{name!r} is no parameter of set_zoom. It takes {', '.join([*zooms.SURFACE, 'conic'])}, a coefficient by "
                       f"its power (r^4) or order (Q0), {', '.join([*terms.DECENTERS, *_AXES, *zooms.FIELD])}, "
                       f"{', '.join([*zooms.WAVELENGTH, *zooms.SYSTEM])}. For others use run_command (ZOO).")
    if name in terms.DECENTERS and str(ops.eva(f"(TYP DEC {n})")).strip() in ("", "RET", "ARR", "EAR"):
        raise _Refused(f"Surface {s} has no decenter of its own. Give it one and its kind with set_decenter first (a value of 0 "
                       "is enough).")
    return _Target(Key(name, "surface", s), " ".join(filter(None, (where[0], n, where[1]))))


def _checked(ops: Ops, key: Key, value: Any) -> Any:
    """The value as it is kept and compared, or _Refused."""
    name = key.parameter
    if name == "glass":
        if not isinstance(value, str):
            raise _Refused("A glass is given by its name, e.g. NBK7_SCHOTT, or AIR.")
        if problem := glass_error(value):
            raise _Refused(problem)
        return value.strip() or "AIR"
    if name == "paraxial_image_solve":
        if not isinstance(value, bool):
            raise _Refused("paraxial_image_solve is true or false.")
        return value
    if isinstance(value, (bool, str)) or not isinstance(value, (int, float)):
        raise _Refused(f"{name} must be a number, not {value!r}.")
    if name == "radius" and (value == 0 or abs(value) >= edits.FLAT):
        return FLAT
    if not math.isfinite(value):
        raise _Refused(f"{name} must be a finite number, not {value}.")
    highest = {"reference_wavelength": int(ops.cv.WavelengthCount), "stop": int(ops.cv.SurfaceCount) - 2}.get(name)
    if highest is not None and (value != int(value) or not 1 <= value <= highest):
        raise _Refused(f"{name} must be a whole number from 1 to {highest}, not {value:g}.")
    if name == "wavelength_weight" and (value != int(value) or value < 0):
        raise _Refused("Wavelength weights are whole numbers of 0 or more in CODE V.")
    if name == "field_weight" and value < 0:
        raise _Refused("Field weights must not be negative.")
    if name in (*zooms.APERTURES, "clear_aperture") and value <= 0:
        raise _Refused(f"{name} must be above 0.")
    if name == "nao" and sysdata._infinite_object(ops):
        raise _Refused("The object is at infinity, so an object-space NA is meaningless; use epd, fno or na.")
    return int(value) if highest is not None or name == "wavelength_weight" else float(value)


def _text(key: Key, value: Any) -> str:
    if key.parameter == "paraxial_image_solve":
        return "YES" if value else "NO"
    if key.parameter == "stop":
        return f"S{value}"
    return value if isinstance(value, str) else repr(value).upper()


def _same(key: Key, a: Any, b: Any) -> bool:
    if key.parameter == "glass":
        return edits._glass_matches(str(a), str(b)) or str(a or "AIR").upper() == str(b or "AIR").upper()
    if isinstance(a, (bool, str)) or isinstance(b, (bool, str)):
        return a == b
    if key.parameter == "radius" and abs(a) >= edits.FLAT:
        return abs(b) >= edits.FLAT
    slack = 1e-9 if key.parameter in (*zooms.VIGNETTING, *_AXES, *zooms.APERTURES) else 0.0
    return math.isclose(a, b, rel_tol=max(slack, 1e-12), abs_tol=slack)


def _values(ops: Ops, target: _Target, zoomed: dict[Key, list]) -> list:
    """The value now, at every position."""
    positions = range(1, int(ops.cv.ZoomCount) + 1)
    name = target.key.parameter
    if name == "paraxial_image_solve":
        solve = str(ops.eva(f"(TYP SOL THI S{int(ops.cv.SurfaceCount) - 2})")).strip()
        return zoomed.get(target.key) or [solve == "PIM" and z == 1 for z in positions]
    if name == "glass":
        return [variables.glass_name(ops, f"{edits._name(ops, target.key.number)} Z{z}") or "AIR" for z in positions]
    if name == "clear_aperture" and edits._clear_aperture(ops, edits._name(ops, target.key.number)) is None:
        return [None for _ in positions]
    return [ops.eva(f"({target.base} Z{z})") for z in positions]


# -- changing values ------------------------------------------------------------


def _wanted(ops: Ops, change: dict, target: _Target, now: list) -> tuple[list, bool]:
    """One value per position, and whether the value stays zoomed."""
    key, count = target.key, len(now)
    given, one, at = change.get("values"), change.get("value"), change.get("position")
    if (given is None) == (one is None):
        raise _Refused(f"{key}: give either values, one per zoom position, or value.")
    if given is not None:
        if at is not None:
            raise _Refused(f"{key}: position goes with value, not with values.")
        if len(given) != count:
            raise _Refused(f"{key}: {len(given)} values for {count} zoom position{'s' * (count > 1)}. Give one for each, null "
                           "where it should stay.")
        if all(v is None for v in given):
            raise _Refused(f"{key}: every value is null, so there is nothing to change.")
        want = [old if new is None else _checked(ops, key, new) for old, new in zip(now, given)]
    elif at is not None:
        if not 1 <= at <= count:
            raise _Refused(f"There is no zoom position {at}: they go from 1 to {count}.")
        want = [_checked(ops, key, one) if z == at else old for z, old in enumerate(now, 1)]
    else:
        return [_checked(ops, key, one)] * count, False
    if None in want:
        raise _Refused(f"{key} is not set, so there is nothing for the other positions to keep. Give values for all of them.")
    return want, True


def _asked(change: dict, count: int) -> set[int]:
    """The positions a change gives a value for."""
    if change.get("values") is not None:
        return {z for z, v in enumerate(change["values"], 1) if v is not None}
    return {change["position"]} if change.get("position") is not None else set(range(1, count + 1))


def _follows(ops: Ops, key: Key, zoomed: dict[Key, list]) -> list[int]:
    """The positions at which a solve sets this value, so that it moves with the rest of the lens."""
    if key.parameter != "thickness":
        return []
    return zooms.solved(ops, zoomed, key.number, edits._solve(ops, "THI", key.number))


def _held(ops: Ops, key: Key, now: list, want: list, stays: bool, zoomed: dict[Key, list]) -> None:
    """Raise _Refused for what CODE V would accept and not do, or do to something else."""
    changed = [z for z, (a, b) in enumerate(zip(want, now), 1) if not _same(key, a, b)]
    if key.parameter == "radius" and (solve := edits._solve(ops, "CUY", key.number)):
        raise _Refused(f"The curvature of surface {key.number} is held by solve {solve}, so it cannot be zoomed. Remove the solve "
                       "with set_surface and release_solves first.")
    if key.parameter == "thickness":
        solve = edits._solve(ops, "THI", key.number)
        if at := [z for z in zooms.solved(ops, zoomed, key.number, solve) if z in changed]:
            last = key.number == int(ops.cv.SurfaceCount) - 2
            raise _Refused(f"{key} is held by {f'solve {solve}' if solve else 'a solve'} at zoom position{'s' * (len(at) > 1)} "
                           f"{', '.join(map(str, at))}, so a value there would not stay. Give null there to leave it, or "
                           + ("turn the solve off first with paraxial_image_solve." if last and solve in ("", "PIM") else
                              "remove the solve with set_surface and release_solves first."))
    if key.parameter in zooms.APERTURES:
        kind = sysdata.pupil_type(ops)
        if kind and kind != zooms.SYSTEM[key.parameter] and stays and len(changed) < len(now):
            raise _Refused(f"The aperture is specified by {kind}. To specify it by {zooms.SYSTEM[key.parameter]} instead, give "
                           "values for all positions.")
    if key.parameter == "glass" and not stays and key in zoomed:
        modes = {str(ops.eva(f"(RMD {edits._name(ops, key.number)} Z{z})")).strip() for z in range(1, len(now) + 1)}
        if len(modes) > 1:
            raise _Refused(f"Surface {key.number} reflects at some zoom positions only ({', '.join(sorted(modes))}), which CODE V "
                           "would drop with the glasses. Use run_command.")


def _run(ops: Ops, text: str) -> None:
    r = ops.cmd(text)
    if r["errors"]:
        raise _Refused(f"CODE V did not accept {text}: {'; '.join(dict.fromkeys(r['errors']))}")


def _change(ops: Ops, folder: str, change: dict) -> tuple[_Target, list, dict | None]:
    """Carry out one change. Returns what it is about, the value wanted at each position, and what was given up."""
    target = _target(ops, change)
    key, base = target
    zoomed = zooms.read(ops, folder)
    now = _values(ops, target, zoomed)
    want, stays = _wanted(ops, change, target, now)
    _held(ops, key, now, want, stays, zoomed)
    is_zoomed = key in zoomed
    if key.parameter == "paraxial_image_solve":
        # A solve that is not zoomed acts at position 1 only, so one for all positions is a zoomed one.
        if len(want) > 1 and any(want):
            _run(ops, f"ZOO PIM {' '.join(_text(key, v) for v in want)}")
        else:
            if is_zoomed:
                _run(ops, "DEZ PIM")
            _run(ops, f"PIM {_text(key, want[0])}")
        return target, want, None
    if stays and is_zoomed:
        for z, (old, new) in enumerate(zip(now, want), 1):
            if not _same(key, new, old):
                _run(ops, f"{base} Z{z} {_text(key, new)}")
    elif stays:
        _run(ops, f"ZOO {base} {' '.join(_text(key, v) for v in want)}")
    else:
        _run(ops, f"{base} {_text(key, want[0])}")
        if is_zoomed:
            _run(ops, f"DEZ {base}")
            if any(not _same(key, v, now[0]) for v in now):
                return target, want, zooms.entry(key, now)
    return target, want, None


# -- changing the positions -----------------------------------------------------


def _move(ops: Ops, positions: int | None, copy: int | None, remove: list[int] | None) -> list[int]:
    """Add or remove zoom positions. Returns the old position (from 0) that each new one was."""
    count = int(ops.cv.ZoomCount)
    old = list(range(count))
    if remove:
        gone = sorted(set(remove))
        if outside := [z for z in gone if not 1 <= z <= count]:
            raise _Refused(f"There is no zoom position {outside[0]}: they go from 1 to {count}.")
        if len(gone) == count:
            raise _Refused("That would remove every zoom position. Keep one: the lens is then no longer zoomed.")
        for z in reversed(gone):
            _run(ops, f"DEL Z{z}")
        new = [z for z in old if z + 1 not in gone]
    elif copy is not None:
        if not 1 <= copy <= count:
            raise _Refused(f"There is no zoom position {copy}: they go from 1 to {count}.")
        _run(ops, f"ZOO {count + 1}" if copy == count else f"INS Z{copy + 1}")  # both repeat the position before
        new = old[:copy] + old[copy - 1:]
    elif positions is not None and positions != count:
        if positions < 1:
            raise _Refused("A lens has at least one zoom position.")
        _run(ops, f"ZOO {positions}")
        new = old[:positions] + [count - 1] * (positions - count)
    else:
        return old
    if (now := int(ops.cv.ZoomCount)) != len(new):
        raise _Refused(f"The lens has {now} zoom positions now, not {len(new)}.")
    return new


def _set_titles(ops: Ops, folder: str, given: list[str | None]) -> None:
    count = int(ops.cv.ZoomCount)
    now = zooms.titles(ops, variables.write(ops, folder))
    if not given:
        if now:
            _run(ops, "DEZ TIT")
        return
    if count < 2:
        raise _Refused("The lens has one zoom position, so its title is the lens's own.")
    if len(given) != count:
        raise _Refused(f"{len(given)} titles for {count} zoom positions. Give one for each, null where it should stay.")
    for title in given:
        if title is not None and (not title.strip() or re.search(r'["\r\n]', title) or len(title) > 80):
            raise _Refused(f"The title {title!r} must be one line of 1 to 80 characters without double quotes.")
    if now is None:
        _run(ops, "ZOO TIT")
    for z, title in enumerate(given, 1):
        if title is not None:
            _run(ops, f'TIT Z{z} "{title}"')
    now = zooms.titles(ops, variables.write(ops, folder)) or []
    if wrong := [z for z, title in enumerate(given, 1) if title is not None and now[z - 1:z] != [title]]:
        raise _Refused(f"The title of zoom position {wrong[0]} reads back as {now[wrong[0] - 1:wrong[0]]}.")


# -- the tool -------------------------------------------------------------------


def _codes(text: str, surfaces: int, count: int) -> dict[tuple, list[int]]:
    """The control codes that are not frozen everywhere, one per position."""
    return {k: v * count if len(v) == 1 else v for k, (v, _) in variables._control_codes(text, surfaces).items()
            if any(c != variables.FROZEN for c in v)}


def _pickups(text: str) -> Counter:
    return Counter(re.sub(r" Z\d+", "", " ".join(line.split())) for line in text.splitlines() if line.startswith("PIK"))


def _lost_positions(zoomed: dict[Key, list], titles: list[str] | None, gone: list[int]) -> list[dict[str, Any]]:
    return [{"position": z + 1, **({"title": titles[z]} if titles else {}),
             "values": [{**zooms.where(key), "value": v[z]} for key, v in zoomed.items()]} for z in gone]


def set_zoom(engine: CodeVEngine, positions: int | None, copy_position: int | None, remove_positions: list[int] | None,
             titles: list[str | None] | None, changes: list[dict] | None, vignetting: str) -> dict:
    if sum(x is not None for x in (positions, copy_position, remove_positions or None)) > 1:
        return {"ok": False, "error_detail": "Give one of positions, copy_position and remove_positions, not several."}
    if positions is None and copy_position is None and not remove_positions and titles is None and not changes \
            and vignetting == "keep":
        return {"ok": False, "error_detail": "Nothing to change: give positions, copy_position, remove_positions, titles or changes."}
    if vignetting not in ("keep", "recompute"):
        raise ValueError("vignetting must be 'keep' or 'recompute'.")
    folder = engine.start_dir
    copy = snapshots.attempt_copy(engine, "before-zoom")

    def fn(ops: Ops) -> dict:
        surfaces = int(ops.cv.SurfaceCount)
        text_before = variables.write(ops, folder)
        before, count = zooms.read(ops, folder, text_before), int(ops.cv.ZoomCount)
        codes, named = _codes(text_before, surfaces, count), zooms.titles(ops, text_before)
        first_order, title = zooms.first_order(ops), str(ops.eva("(TIT)"))

        def change() -> dict:
            try:
                return carry_out()
            except _Refused as exc:
                return {"ok": False, "error_detail": str(exc)}

        def carry_out() -> dict:
            origin = _move(ops, positions, copy_position, remove_positions)
            given_up: list[dict] = []
            wanted: dict[Key, tuple[_Target, list]] = {}
            asked: dict[Key, set[int]] = {}
            for item in changes or []:
                target, want, lost = _change(ops, folder, item)
                if target.key.parameter in zooms.APERTURES:  # one replaces the other
                    wanted = {k: v for k, v in wanted.items() if k.parameter not in zooms.APERTURES}
                wanted[target.key] = (target, want)
                asked[target.key] = asked.get(target.key, set()) | _asked(item, len(want))
                given_up += [lost] if lost else []
            if titles is not None:
                _set_titles(ops, folder, titles)
            if vignetting == "recompute":
                _run(ops, "SET VIG")
                warn_enlarged_beams(ops, sysdata._fields(ops)["fields"])
                wanted = {k: v for k, v in wanted.items() if k.parameter not in zooms.VIGNETTING}

            text = variables.write(ops, folder)
            after = zooms.read(ops, folder, text)
            for key, (target, want) in wanted.items():
                got = _values(ops, target, after)
                for z in _follows(ops, key, after):
                    if z not in asked[key]:
                        want[z - 1] = got[z - 1]
                if wrong := [z for z, (a, b) in enumerate(zip(want, got), 1) if b is None or not _same(key, a, b)]:
                    raise _Refused(f"{key} reads back as {zooms.shown(got)}, not {zooms.shown(want)} (zoom position "
                                   f"{wrong[0]}). A solve, a pickup or a later change may hold it.")
            now = len(origin)
            out: dict[str, Any] = {"zoom_positions": {"before": count, "after": now}}
            if done := [zooms.entry(key, want) for key, (_, want) in wanted.items()]:
                out["changed"] = [{**row, "zoomed": key in after} for row, key in zip(done, wanted)]
            out["zoom"] = zooms.about(ops, folder, text)
            out["first_order"] = {"before": first_order, "after": zooms.first_order(ops)}

            lost: dict[str, Any] = {}
            if gone := [z for z in range(count) if z not in origin]:
                lost["positions"] = _lost_positions(before, named, gone)
            if given_up:
                lost["values"] = given_up
            if missing := list((_pickups(text_before) - _pickups(text)).elements()):
                lost["pickups"] = missing
            if lost:
                out["lost"] = lost
            others = []
            for key, values in before.items():
                then = [values[z] for z in origin]
                seen = after.get(key)
                if key in wanted or now == 1 or key.parameter in zooms.VIGNETTING and vignetting == "recompute":
                    continue
                if seen is None or any(not _same(key, a, b) for a, b in zip(then, seen)):
                    others.append({**zooms.where(key), "before": then, "after": seen})
            if others:
                out["also_changed"] = others
            codes_now = _codes(text, surfaces, now)
            frozen = [variables.FROZEN] * now
            if moved := [k for k in {**codes, **codes_now}
                         if [codes.get(k, [variables.FROZEN] * count)[z] for z in origin] != codes_now.get(k, frozen)]:
                ops.warn("The variables or couplings of " + ", ".join(" ".join(filter(None, k)) for k in moved[:8])
                         + " changed with this. list_variables shows what varies now.")
            if (new := str(ops.eva("(TIT)"))) != title:
                ops.warn(f"The title of zoom position 1 is the title of the lens, which is now {new!r} (it was {title!r}). The spec "
                         "sheet is kept under the title: set_requirements with copy_from carries it over.")
            if vignetting == "keep" and any(k.parameter in (*_AXES, *zooms.APERTURES, "stop") for k in wanted):
                out["note"] = VIGNETTING_NOTE
            return out

        return snapshots.attempt(ops, copy, change)

    return snapshots.name_copy(engine.with_ops(fn), copy)
