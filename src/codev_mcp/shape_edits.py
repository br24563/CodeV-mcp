"""Typed edits of conics, aspheres, decenters and tilts, all or nothing.

CODE V takes most of these commands without a word and does something else in
some cases: a plain command on a zoomed value sets every zoom position, one on
a picked-up value is ignored, a change of surface type drops what the new type
does not have (or fits it), a tilt on a returning surface ends the return. So
what would be misread is refused before anything is sent, and afterwards the
whole surface is compared with what it should be, unchanged values, variables,
solves and pickups included. Any difference puts the lens back.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from codev_mcp import edits, shapes, snapshots, terms, zooms
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.shapes import Surface
from codev_mcp.zooms import Key

UNITS = {"M": "mm", "C": "cm", "I": "in"}
LETTERS = "CODE V's A is r^4, B r^6, C r^8, D r^10, E r^12, F r^14, G r^16, H r^18 and J r^20"
INFINITY = 1e10  # CODE V's thickness for an object at infinity
SLACK = 1e-3  # a clear aperture this fraction beyond the normalization radius still counts as inside


class _Refused(Exception):
    """Why a request is not carried out, or did not come out right."""


def _same(a: list[float], b: list[float], slack: float = 0.0) -> bool:
    """Equal in all digits CODE V keeps. Relative only: coefficients of 1e-15 and 2e-15 are different lenses."""
    n = max(len(a), len(b))
    return all(math.isclose(x, y, rel_tol=1e-12, abs_tol=slack)
               for x, y in zip(a * n if len(a) == 1 else a, b * n if len(b) == 1 else b))


def _shown(values: list[float]) -> str:
    return " / ".join(f"{v:.15g}" for v in values)


def _finite(given: dict[str, float]) -> None:
    for name, value in given.items():
        if not math.isfinite(value):
            raise _Refused(f"{name} must be a finite number, not {value}.")


def _editable(now: Surface, given: dict[str, float]) -> None:
    for name in given:
        if now.zoomed(name):
            key = Key(name, "surface", now.number)
            raise _Refused(str(zooms.refusal({key: now.value(name)}, [key])))
        if line := now.pickup(name):
            raise _Refused(f"{name} of surface {now.number} follows a pickup ({line}), so CODE V would ignore a new value. "
                           "Change the value it follows, or delete the pickup first (DEL PIK, with run_command).")


def _command(name: str, where: terms.Place, value: float) -> str:
    text = f"{value:.15g}"
    if float(text) != value:  # every digit counts, but 1e-9 need not be 1.0000000000000001e-09
        text = repr(value)
    return " ".join(filter(None, (where[0], name, where[1], text.upper())))


def _edit(engine: CodeVEngine, surface: int, stem: str,
          plan: Callable[[Ops, Surface], tuple[list[str], Surface, dict[str, Any]]],
          report: Callable[[Ops, Surface, Surface], dict[str, Any]]) -> dict:
    """Carry out one change of a surface.

    ``plan`` returns the commands, the surface they should lead to, and what to
    add to the result, or raises _Refused. ``report`` describes before and after.
    """
    copy = snapshots.attempt_copy(engine, stem)

    def fn(ops: Ops) -> dict:
        n = edits._name(ops, surface)
        lens = shapes.read(ops, engine.start_dir)

        def solves() -> list[str]:
            return [edits._solve(ops, kind, surface) for kind in ("CUY", "THI")]

        def first_order() -> dict:  # a value it cannot give is no failure of the change
            return ops.soft(lambda: edits._first_order(ops))[0]

        try:
            commands, want, more = plan(ops, lens[surface])
        except _Refused as exc:
            return {"ok": False, "surface": surface, "error_detail": str(exc)}
        held, before = solves(), first_order()

        def change() -> dict:
            for text in commands:
                r = ops.cmd(text)
                if r["errors"]:
                    return {"ok": False, "surface": surface, "codev_errors": r["errors"],
                            "error_detail": f"CODE V did not accept {text}."}
            after = shapes.read(ops, engine.start_dir)
            try:
                _compare(want, after[surface])
                if (now := solves()) != held:
                    raise _Refused(f"A solve on surface {surface} would be lost (curvature, thickness: {held} -> {now}).")
                for old, new in zip(lens, after):
                    if lost := [line for where, line in old.pickups.items() if where not in new.pickups]:
                        raise _Refused(f"CODE V would delete a pickup that needs this surface as it is: {lost[0]}.")
            except _Refused as exc:
                return {"ok": False, "surface": surface, "error_detail": str(exc)}
            out = {"surface": surface, **report(ops, lens[surface], after[surface]), **more,
                   "first_order": {"before": before, "after": first_order()}}
            if also := [{"surface": old.number, "before": shapes.about(old), "after": shapes.about(new)}
                        for old, new in zip(lens, after) if old.number != surface and shapes.about(old) != shapes.about(new)]:
                out["also_changed"] = also
            return out

        return snapshots.attempt(ops, copy, change)

    return snapshots.name_copy(engine.with_ops(fn), copy)


def _compare(want: Surface, got: Surface) -> None:
    """Raise _Refused unless the surface has the type, decenter, values and variables it should have."""
    s = want.number
    if want.kind != got.kind:
        raise _Refused(f"The type of surface {s} reads back as {got.kind}, not {want.kind}.")
    if (want.decenter, want.return_to) != (got.decenter, got.return_to):
        raise _Refused(f"The decenter of surface {s} reads back as {got.decenter or 'none'}, not {want.decenter or 'none'}.")
    # CODE V keeps the inverse of a reverse decenter and turns it back to show it, so a zero comes back as about 1e-16 of the rest.
    turned = 1e-12 * max(abs(v) for name in terms.DECENTERS for v in want.value(name)) if want.decenter == "REV" else 0.0
    for name in [*terms.places(want.kind), *terms.DECENTERS]:
        if not _same(want.value(name), got.value(name), turned if name in terms.DECENTERS else 0.0):
            raise _Refused(f"{name} of surface {s} reads back as {_shown(got.value(name))}, not {_shown(want.value(name))}.")
    if want.codes != got.codes:
        raise _Refused(f"Variables or couplings of surface {s} would change: {want.codes} -> {got.codes}.")


# -- aspheres -------------------------------------------------------------------


def _coefficients(given: dict[str, float] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in (given or {}).items():
        name = terms.normal(key)
        if not terms.is_coefficient(name):
            raise _Refused(f"{key!r} does not say which power it belongs to. Name a coefficient by its power of the radial "
                           f"height, e.g. r^4, or Q0 for a Q polynomial. {LETTERS}.")
        if name in out:
            raise _Refused(f"{name} is given twice.")
        out[name] = value
    return out


def _new_type(now: Surface, shape: str | None, given: dict[str, float]) -> str:
    """The (TYP SUR) that can hold what is given: the one asked for, the present one, or the simplest that is safe to pick."""
    s = now.number
    if now.kind not in terms.NAMES:
        raise _Refused(f"Surface {s} has the type {now.kind}, which this tool does not edit. Use run_command.")
    if shape is not None:
        target = terms.TYPES[shape]
    else:
        choices = [now.kind] + {"SPH": ["CON", "ASP"], "CON": ["ASP"]}.get(now.kind, [])
        target = next((kind for kind in choices if all(terms.place(kind, name) for name in given)), "")
        if not target:
            name = next(n for n in given if not terms.place(choices[-1], n))
            others = [terms.NAMES[kind] for kind in terms.NAMES if terms.place(kind, name)]
            raise _Refused(f"{name} is not on a surface of type {terms.NAMES[choices[-1]]}, which holds "
                           f"{terms.RANGES[choices[-1]]}. " + (f"Types with it: {', '.join(others)}. Pass shape to change to "
                                                               "one." if others else "No type has it."))
    if name := next((n for n in given if not terms.place(target, n)), None):
        raise _Refused(f"A surface of type {terms.NAMES[target]} has no {name}: it holds {terms.RANGES[target]}.")
    return target


def _plan_asphere(ops: Ops, now: Surface, shape: str | None, given: dict[str, float], discard: bool
                  ) -> tuple[list[str], Surface, dict[str, Any]]:
    s, n = now.number, edits._name(ops, now.number)
    target = _new_type(now, shape, given)
    if target == now.kind and not given:
        raise _Refused(f"Nothing to change: surface {s} is a surface of type {terms.NAMES[target]} already.")
    names = terms.places(now.kind)
    lost: list[str] = []
    if target != now.kind:
        if now.pickups and (line := next((line for (item, _), line in now.pickups.items()
                                          if item == "PRO" or terms.name_of(now.kind, item, _) in names), None)):
            raise _Refused(f"The shape of surface {s} follows a pickup ({line}), so CODE V does not change its type. Delete "
                           "the pickup first (DEL PIK, with run_command).")
        # A Q polynomial means something else on every type and radius, so it is never carried over.
        kept = [name for name in names if terms.place(target, name) and name[0] != "Q" and name != "normalization_radius"]
        lost = now.used(name for name in names if name not in kept and name != "normalization_radius")
        if lost and not discard:
            raise _Refused(f"A surface of type {terms.NAMES[target]} cannot hold {', '.join(lost)} of surface {s}, which CODE V "
                           "would drop or fit. Pass discard to give them up.")
        if zoomed := next((name for name in kept if now.zoomed(name)), None):
            raise _Refused(f"{zoomed} of surface {s} is zoomed ({_shown(now.value(zoomed))}), and CODE V would keep only the "
                           "value of zoom position 1 when it changes to this type. Make it the same everywhere first, "
                           "with set_zoom.")
    else:
        kept = list(names)
    _editable(now, {name: v for name, v in given.items() if name in kept})
    if "normalization_radius" in terms.places(target) and "normalization_radius" not in {**given, **dict.fromkeys(kept)}:
        size = _clear(ops, s)
        raise _Refused("Give normalization_radius: the Q coefficients mean nothing without it, and CODE V would silently take "
                       "the present clear semi-diameter" + (f", {size:.6g}." if size else "."))

    want = Surface(s, target, now.decenter, now.return_to)
    for name in terms.DECENTERS:
        want.values[(terms.DECENTERS[name], "")] = now.value(name)
    want.codes = {where: v for where, v in now.codes.items() if where[0] in terms.DECENTERS.values()}
    for name in kept:
        want.values[terms.places(target)[name]] = now.value(name)
        if names[name] in now.codes:
            want.codes[terms.places(target)[name]] = now.codes[names[name]]
    commands = []
    if target != now.kind:
        # What is given up is set to zero first, or CODE V would fit some of it with the new type's coefficients.
        commands += [_command(n, names[name], 0.0) for name in lost] + [f"{target} {n}"]
    for name in sorted(given, key=lambda name: name != "normalization_radius"):
        commands.append(_command(n, terms.places(target)[name], given[name]))
        want.values[terms.places(target)[name]] = [given[name]]
    return commands, want, {"discarded": {name: now.value(name)[0] for name in lost}} if lost else {}


def _clear(ops: Ops, s: int) -> float | None:
    value, errors, _ = ops.soft(lambda: abs(float(ops.eva(f"(MAP S{s} Z1)"))))
    return None if errors else value


def _sag(ops: Ops, s: int) -> dict[str, Any] | None:
    """CODE V's sag at the edge of the clear aperture, and that of the sphere with the same radius."""
    height = _clear(ops, s)
    if not height:
        return None
    sag, errors, _ = ops.soft(lambda: float(ops.eva(f"SAGF({s},1,0,{height:.10f})")))
    if errors:
        ops.warn(f"CODE V finds no sag for surface {s} at its clear semi-diameter of {height:.6g}: the surface does not "
                 "reach that far, or rays miss it. Check the conic constant and the coefficients.")
        sag = None
    radius = float(ops.eva(f"(RDY S{s})"))
    inside = 1 - (height / radius) ** 2
    return {"semi_diameter": height, "sag": sag,
            "without_asphere": height ** 2 / radius / (1 + math.sqrt(inside)) if inside >= 0 else None}


def set_asphere(engine: CodeVEngine, surface: int, shape: str | None, conic: float | None,
                coefficients: dict[str, float] | None, normalization_radius: float | None, discard: bool) -> dict:
    try:
        given = _coefficients(coefficients)
        given.update({k: v for k, v in (("conic", conic), ("normalization_radius", normalization_radius)) if v is not None})
        _finite(given)
        if normalization_radius is not None and normalization_radius <= 0:
            raise _Refused("normalization_radius must be above 0.")
        if not given and shape is None:
            raise _Refused("Nothing to change: give a shape, a conic constant or coefficients.")
    except _Refused as exc:
        return {"ok": False, "surface": surface, "error_detail": str(exc)}

    def report(ops: Ops, before: Surface, after: Surface) -> dict[str, Any]:
        out = {"before": shapes.shape(before), "after": shapes.shape(after),
               "units": UNITS.get(str(ops.eva("(DIM)")).strip(), "lens units")}
        if sag := _sag(ops, surface) if 0 < surface < int(ops.cv.SurfaceCount) - 1 else None:
            out["sag"] = sag
            radius = after.value("normalization_radius")[0]
            if radius and sag["semi_diameter"] > radius * (1 + SLACK):
                ops.warn(f"The clear semi-diameter of surface {surface}, {sag['semi_diameter']:.6g}, is outside its "
                         f"normalization radius of {radius:.6g}. The Q polynomials are meant to be used inside it.")
        return out

    return _edit(engine, surface, "before-asphere",
                 lambda ops, now: _plan_asphere(ops, now, shape, given, discard), report)


# -- decenters ------------------------------------------------------------------


def _new_kind(ops: Ops, now: Surface, kind: str | None, given: dict[str, float], return_to: int | None) -> str:
    """The (TYP DEC) to change to, or "" for none."""
    s = now.number
    if now.decenter and now.decenter not in terms.KIND_NAMES:
        raise _Refused(f"Surface {s} starts or ends a lens array ({now.decenter}), where CODE V ignores decenters and tilts.")
    if return_to is not None and kind != "return":
        raise _Refused("return_to goes with kind 'return' only.")
    end = "object" if s == 0 else "image" if s == int(ops.cv.SurfaceCount) - 1 else None
    if kind is None:
        if now.decenter == "RET":
            raise _Refused(f"Surface {s} returns to surface {now.return_to} and has no decenter or tilt of its own; CODE V "
                           "would silently end the return. Pass kind to replace it.")
        return now.decenter or ("DAR" if end else "DDA")
    if kind == "none":
        if given:
            raise _Refused("Kind 'none' removes the whole decenter, so it takes no values.")
        if not now.decenter:
            raise _Refused(f"Nothing to change: surface {s} has no decenter.")
        return ""
    if end and kind != "decenter_and_return":
        raise _Refused(f"The {end} surface can only be decentered with kind decenter_and_return, which CODE V would use "
                       "whatever is asked for.")
    if kind == "return":
        if given:
            raise _Refused("A surface that returns to another one has no decenter or tilt of its own.")
        if return_to is None:
            raise _Refused("Give return_to, the surface whose position and direction this one returns to.")
        if not 0 <= return_to < s:
            raise _Refused(f"return_to must be a surface before surface {s}.")
        if return_to == 0 and abs(float(ops.eva("(THI SO)"))) >= INFINITY:
            raise _Refused("The object is at infinity, so a surface cannot return to it.")
    if kind == "bend" and str(ops.eva(f"(RMD S{s} Z1)")).strip() == "REFR":
        raise _Refused(f"Surface {s} does not reflect. A bend turns the axis after the surface as a mirror would, away from "
                       f"the rays here. Make it a mirror first (set_surface with mirror true), or use another kind.")
    return terms.KINDS[kind]


def _plan_decenter(ops: Ops, now: Surface, kind: str | None, given: dict[str, float], return_to: int | None, discard: bool
                   ) -> tuple[list[str], Surface, dict[str, Any]]:
    s, n = now.number, edits._name(ops, now.number)
    target = _new_kind(ops, now, kind, given, return_to)
    _editable(now, given)
    want = Surface(s, now.kind, target, return_to)
    want.values = {where: v for where, v in now.values.items() if where[0] not in terms.DECENTERS.values()}
    want.codes = {where: v for where, v in now.codes.items() if where[0] not in terms.DECENTERS.values()}
    if target in ("", "RET"):
        lost = now.used(terms.DECENTERS)
        if line := next((line for name in terms.DECENTERS if (line := now.pickup(name))), None):
            raise _Refused(f"The decenter of surface {s} follows a pickup ({line}). Delete the pickup first (DEL PIK, with "
                           "run_command).")
        zoomed = [name for name in lost if now.zoomed(name)]
        if not discard and (lost if target else zoomed):
            raise _Refused(f"This would drop {', '.join(lost)} of surface {s}" + (" (zoomed)" if zoomed else "")
                           + ". Pass discard to give them up.")
        commands = [f"RET {n} {'SO' if return_to == 0 else f'S{return_to}'}" if target else f"DEL DDA {n}"]
        return commands, want, {"discarded": {name: now.value(name)[0] for name in lost}} if lost else {}

    commands, present = [], now.decenter
    if present == "RET":
        commands, present = [f"DEL DDA {n}"], ""
    else:
        for name, item in terms.DECENTERS.items():
            want.values[(item, "")] = now.value(name)
            if (item, "") in now.codes:
                want.codes[(item, "")] = now.codes[(item, "")]
    if target == "DDA" and present != "DDA":
        # Without its kind a decenter is basic. DEC is no way to it: that adds decenter tolerances.
        commands.append(f"DEL {present} {n}" if present else f"XDE {n} 0")
    elif target != present:
        commands.append(f"{target} {n}")
    for name, value in given.items():
        where = (terms.DECENTERS[name], "")
        commands.append(_command(n, where, value))
        want.values[where] = [value]
    return commands, want, {}


def _placement(ops: Ops, s: int) -> dict[str, float] | None:
    """Where a surface stands in the coordinates of surface 1, or None if CODE V cannot say."""
    def every() -> dict[str, float]:
        return {key: float(ops.eva(f"({item} S{s} G1)")) for key, item in (
            ("x", "XSC"), ("y", "YSC"), ("z", "ZSC"), ("alpha", "ASC"), ("beta", "BSC"), ("gamma", "CSC"))}

    value, errors, _ = ops.soft(every)
    return None if errors else value


def set_decenter(engine: CodeVEngine, surface: int, kind: str | None, values: dict[str, float | None], return_to: int | None,
                 discard: bool) -> dict:
    given = {name: value for name, value in values.items() if value is not None}
    try:
        _finite(given)
        if not given and kind is None and return_to is None:
            raise _Refused("Nothing to change: give a kind, or a decenter, tilt or offset.")
    except _Refused as exc:
        return {"ok": False, "surface": surface, "error_detail": str(exc)}
    placed: dict[str, Any] = {}

    def following(ops: Ops) -> int | None:
        return surface + 1 if 0 < surface < int(ops.cv.SurfaceCount) - 1 else None

    def plan(ops: Ops, now: Surface) -> tuple[list[str], Surface, dict[str, Any]]:
        planned = _plan_decenter(ops, now, kind, given, return_to, discard)
        placed["before"] = _placement(ops, after) if (after := following(ops)) else None
        return planned

    def report(ops: Ops, before: Surface, after: Surface) -> dict[str, Any]:
        out: dict[str, Any] = {"before": shapes.decenter(before), "after": shapes.decenter(after)}
        if placed["before"] and (now := _placement(ops, surface + 1)):
            out["next_surface"] = {"surface": surface + 1, "before": placed["before"], "after": now}
        return out

    return _edit(engine, surface, "before-decenter", plan, report)
