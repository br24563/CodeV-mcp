"""Typed lens edits that read every change back.

CODE V accepts some edits it then ignores: a thickness held by a solve keeps
its solved value, and a variable code can be overridden. So every change here
is confirmed by reading the lens afterwards, and a change that did not stick
is reported as a failure rather than assumed.

Edits stop at the first failure; ``applied`` lists what was changed before it.
"""

from __future__ import annotations

import math
import re
from typing import Any

from codev_mcp import shapes, snapshots, terms, variables, zooms
from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.inputs import glass_error
from codev_mcp.variables import PARAMETER_CODES, glass_name
from codev_mcp.zooms import Key

FLAT = 1e10  # CODE V reports a flat surface as radius 1e18


# -- helpers --------------------------------------------------------------------


def _last(ops: Ops) -> int:
    return int(ops.cv.SurfaceCount) - 1


def _name(ops: Ops, s: int) -> str:
    """CODE V surface qualifier: SO for the object, SI for the image."""
    last = _last(ops)
    if not 0 <= s <= last:
        raise ValueError(f"Surface {s} is outside 0..{last} (0 is the object, {last} the image).")
    return "SO" if s == 0 else ("SI" if s == last else f"S{s}")


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _first_order(ops: Ops) -> dict:
    out = {}
    for key, expr in (("efl", "(EFL)"), ("overall_length", "(OAL)"), ("stop_surface", "(STO)")):
        try:
            out[key] = ops.eva(expr)
        except CodeVError:
            out[key] = None
    out["surfaces"] = _last(ops) + 1
    return out


def _solve(ops: Ops, kind: str, s: int) -> str:
    """Active solve on a surface's thickness (THI) or curvature (CUY), or ''."""
    try:
        return str(ops.eva(f"(TYP SOL {kind} {_name(ops, s)})") or "")
    except CodeVError:
        return ""


def _release(ops: Ops, kind: str, s: int, solve: str) -> dict:
    # PIM is a system solve on the thickness before the image.
    text = "PIM No" if solve == "PIM" else f"DEL SOL {kind} {_name(ops, s)}"
    return ops.cmd(text)


def _clear_aperture(ops: Ops, n: str) -> float | None:
    """Circular clear aperture, or None when the surface has none.

    CODE V answers (CIR Sk) on such a surface with 0 and the warning
    "Aperture has not been defined"; that warning comes from this read-back,
    not from the caller's edit, so it is kept out of the envelope.
    """
    value, undefined = ops.eva_expecting(f"(CIR {n})", "Aperture has not been defined")
    return None if undefined else value


MIRROR = {"REFR": False, "REFL": True}  # CODE V's refract mode (RMD); TIR and TIRO, by total internal reflection, keep their names


def _mirror(ops: Ops, s: int, zoom: int = 1) -> bool | str:
    mode = str(ops.eva(f"(RMD {_name(ops, s)} Z{zoom})")).strip()
    return MIRROR.get(mode, mode)


def _surface_state(ops: Ops, s: int) -> dict:
    n = _name(ops, s)
    return {
        "surface": s,
        "radius": ops.eva(f"(RDY {n})"),
        "thickness": ops.eva(f"(THI {n})"),
        "glass": glass_name(ops, n),
        **({"mirror": _mirror(ops, s)} if 0 < s < _last(ops) else {}),
        "clear_aperture": _clear_aperture(ops, n),
        # No semi-diameter here: SD needs a ray trace, which fails (with
        # errors) on intermediate lenses an edit can produce.
        "thickness_solve": _solve(ops, "THI", s),
        "curvature_solve": _solve(ops, "CUY", s),
    }


def _fictitious_glass(name: str) -> tuple | None:
    """What a fictitious glass code stands for, so that two spellings of it compare equal; None for other names.

    CODE V reads ``517.642`` as index 1.517 and V-number 64.2 and gives it back
    with six digits on each side, ``517000.642000``. ``1.5168:64.170`` comes
    back without its trailing zeros. Leading zeros count: CODE V drops the one
    of ``017.642``, which makes it another glass.
    """
    if m := re.fullmatch(r"(\d{1,6})\.(\d{1,6})", name):
        return tuple(f"{digits:0<6}" for digits in m.groups())
    number = r"([+-]?(?:\d+\.?\d*|\.\d+))"
    if m := re.fullmatch(f"{number}:{number}", name):
        return tuple(float(value) for value in m.groups())
    return None


def _glass_matches(requested: str, readback: str) -> bool:
    """Whether ``glass_name`` gave the glass asked for, by NAME, NAME_CATALOG or glass code."""
    req, got = requested.strip().strip("'\"").upper(), readback.strip().strip("'").upper()
    if req in ("AIR", ""):
        return got in ("AIR", "")
    if code := _fictitious_glass(req):
        return code == _fictitious_glass(got)
    # Without a catalog in the read-back, there is only the name to compare.
    return req in (got, got.rpartition("_")[0]) or req.startswith(got + "_")


# -- control codes from the lens listing ----------------------------------------

_ROW = re.compile(r"^\s*>?\s*(OBJ|STO|IMG|\d+):")


def control_codes(ops: Ops) -> list[dict]:
    """Per-surface CCY/THC/GLC codes and solves, parsed from LIS.

    The (VAR Ik) database items go stale after a variable is frozen or
    coupled, so the listing is the reliable source. A zoomed value has its
    code at the first zoom position here.
    """
    text = ops.cmd("LIS")["output"]
    lines = text.splitlines()
    header_i = next((i for i, ln in enumerate(lines) if re.search(r"\bRDY\b.*\bTHI\b.*\bCCY\b", ln)), None)
    if header_i is None:
        raise CodeVError("Could not find the surface table in the lens listing.")
    header = lines[header_i]
    ends = {code: m.end() for code in ("CCY", "THC", "GLC") if (m := re.search(rf"\b{code}\b", header))}
    first_col = min(m.start() for code in ends if (m := re.search(rf"\b{code}\b", header))) - 4
    last, stop = _last(ops), int(ops.eva("(STO)"))
    rows = []
    for ln in lines[header_i + 1 :]:
        if ln.startswith("SPECIFICATION DATA"):
            break
        m = _ROW.match(ln)
        if not m:
            continue  # details of a surface (aspheric coefficients, glasses) and the blank line after them
        label = m.group(1)
        surface = {"OBJ": 0, "IMG": last, "STO": stop}.get(label)
        surface = int(label) if surface is None else surface
        row: dict[str, Any] = {"surface": surface}
        for tok in re.finditer(r"\S+", ln):
            if tok.start() < first_col:
                continue
            code = min(ends, key=lambda c: abs(ends[c] - tok.end()))
            if abs(ends[code] - tok.end()) <= 3:
                row[code] = tok.group()
        rows.append(row)
    return rows


def _describe_code(value: str | None) -> str:
    if value is None:
        return "not applicable"
    if value == "0":
        return "variable"
    if value == "100":
        return "frozen"
    if re.fullmatch(r"-?\d+", value):
        return f"coupled (group {value})"
    return f"solve {value}"


# -- tools ----------------------------------------------------------------------


def _cannot_be_mirror(ops: Ops, s: int, mirror: bool, glass: str | None) -> str | None:
    if s in (0, _last(ops)):
        return f"The {'image' if s else 'object'} surface cannot be a mirror. Insert a surface for it."
    if mirror and glass is not None:
        return ("Light stays in the same medium after a mirror, so it has no glass of its own: CODE V gives it the glass "
                "before it. Leave out glass.")
    if len({_mirror(ops, s, z) for z in range(1, int(ops.cv.ZoomCount) + 1)}) > 1:
        return (f"Surface {s} reflects in some zoom positions only, and this would set it at all of them. Use run_command "
                f"(ZOO RMD S{s} ...).")
    return None


def _thickness_signs(ops: Ops, surface: int, changed: bool) -> dict[str, Any]:
    """Which way light runs after ``surface``, and the thicknesses from there on that go against it.

    A defocus on the image can rightly have either sign, so it is named only if
    the light at the image was ``changed`` to run the other way.
    """
    zooms, sign, first, against = range(1, int(ops.cv.ZoomCount) + 1), 1, 1, []
    for s in range(1, _last(ops)):
        if _mirror(ops, s) is not False:
            sign = -sign
        if s == surface:
            first = sign
        if s >= surface and any(sign * ops.eva(f"(THI S{s} Z{z})") < 0 for z in zooms):
            against.append(s)
    note = ("Thicknesses are measured along +z, and light runs along -z after an odd number of mirrors: thicknesses are then "
            "normally negative, until the next mirror, also after a bend. Radii keep their meaning: positive has its centre "
            "of curvature toward +z.")
    if against:
        note += (f" The thicknesses after surfaces {against} have the other sign, and were not changed: enter them with the "
                 "sign turned, unless the light is meant to be virtual there. One held by a solve follows by itself.")
    out: dict[str, Any] = {"after_this_surface": "negative" if first < 0 else "positive", "check_surfaces": against}
    if changed and (defocus := ops.eva("(THI SI)")):
        out["image_defocus"] = defocus
        note += (f" The image surface's own thickness, a defocus of {defocus:.6g}, is measured along +z too: turn its sign to "
                 "keep the same focus.")
    return {**out, "note": note}


def set_surface(
    engine: CodeVEngine,
    surface: int,
    radius: float | None,
    thickness: float | None,
    glass: str | None,
    clear_aperture: float | None,
    release_solves: bool,
    mirror: bool | None = None,
) -> dict:
    if glass is not None and glass.strip().upper() in ("REFL", "REFR"):
        return {"ok": False, "surface": surface, "failed_field": "glass", "error_detail":
                "A mirror is not a glass. Use mirror: true, or mirror: false to refract again."}
    if glass is not None and (problem := glass_error(glass)):
        return {"ok": False, "surface": surface, "failed_field": "glass", "error_detail": problem}

    # A mirror takes the medium before it in place of its glass.
    given = {"thickness": thickness, "radius": radius, "glass": mirror or glass, "clear_aperture": clear_aperture}

    def fn(ops: Ops) -> dict:
        n = _name(ops, surface)
        zoomed = zooms.read(ops, engine.start_dir)
        for field in (name for name, value in given.items() if value is not None):
            if problem := zooms.refusal(zoomed, [Key(field, "surface", surface)]):
                return {"ok": False, "surface": surface, "failed_field": field, "error_detail": problem + " Nothing was changed."}
        before = _surface_state(ops, surface)
        applied: list[dict] = []

        def fail(field: str, message: str, **extra: Any) -> dict:
            return {
                "ok": False,
                "surface": surface,
                "failed_field": field,
                "error_detail": message,
                **extra,
                "applied": applied,
                "before": before,
                "after": _surface_state(ops, surface),
            }

        about_mirror: dict[str, Any] = {}
        changes = mirror is not None and before.get("mirror") is not mirror
        if mirror is not None:  # first, as it can change the glass
            if problem := _cannot_be_mirror(ops, surface, mirror, glass):
                return fail("mirror", problem)
            r = ops.cmd(f"RMD {n} {'REFL' if mirror else 'REFR'}") if changes else {"errors": []}
            got = {_mirror(ops, surface, z) for z in range(1, int(ops.cv.ZoomCount) + 1)}
            if r["errors"] or got != {mirror}:
                return fail("mirror", f"Surface {surface} still {'refracts' if mirror else 'reflects'}. A glass that follows a "
                            f"pickup keeps it so: delete the pickup first (DEL PIK GLA S{surface}, with run_command).",
                            codev_errors=r["errors"])
            applied.append({"field": "mirror", "from": before["mirror"], "to": mirror})
            if (now := glass_name(ops, n)) != before["glass"]:
                applied.append({"field": "glass", "from": before["glass"], "to": now, "because": "mirror"})
            elif not mirror and changes and glass is None:
                about_mirror["glass_note"] = (f"The space after surface {surface} still holds {now or 'air'}, the medium of the "
                                              "mirror. A glass it had before it became one does not come back: give glass.")

        if thickness is not None:
            solve = before["thickness_solve"]
            if solve:
                if not release_solves:
                    return fail("thickness", f"Thickness is held by solve {solve}; pass release_solves to remove it.")
                r = _release(ops, "THI", surface, solve)
                if r["errors"]:
                    return fail("thickness", f"Could not remove solve {solve}.", codev_errors=r["errors"])
                applied.append({"field": "thickness_solve", "removed": solve})
            r = ops.cmd(f"THI {n} {thickness:.15g}")
            got = ops.eva(f"(THI {n})")
            if r["errors"] or not _close(got, thickness):
                return fail("thickness", f"Thickness reads back as {got}, not {thickness}.", codev_errors=r["errors"])
            applied.append({"field": "thickness", "from": before["thickness"], "to": got})

        if radius is not None:
            solve = before["curvature_solve"]
            if solve:
                if not release_solves:
                    return fail("radius", f"Curvature is held by solve {solve}; pass release_solves to remove it.")
                r = _release(ops, "CUY", surface, solve)
                if r["errors"]:
                    return fail("radius", f"Could not remove solve {solve}.", codev_errors=r["errors"])
                applied.append({"field": "curvature_solve", "removed": solve})
            flat = radius == 0 or math.isinf(radius) or abs(radius) >= FLAT
            r = ops.cmd(f"CUY {n} 0" if flat else f"RDY {n} {radius:.15g}")
            got = ops.eva(f"(RDY {n})")
            ok = abs(got) >= FLAT if flat else _close(got, radius)
            if r["errors"] or not ok:
                return fail("radius", f"Radius reads back as {got}, not {radius}.", codev_errors=r["errors"])
            applied.append({"field": "radius", "from": before["radius"], "to": "flat" if flat else got})

        if glass is not None:
            name = glass.strip() or "AIR"
            r = ops.cmd(f"GLA {n} {name}")
            got = glass_name(ops, n)
            if r["errors"] or not _glass_matches(name, got):
                return fail(
                    "glass",
                    f"Glass reads back as {got!r}, not {name!r}. Catalog glasses are NAME or "
                    "NAME_CATALOG, e.g. NBK7_SCHOTT; check the name with lookup_glass.",
                    codev_errors=r["errors"],
                )
            applied.append({"field": "glass", "from": before["glass"], "to": got, "codev_warnings": r["warnings"]})

        if clear_aperture is not None:
            r = ops.cmd(f"CIR {n} {clear_aperture:.15g}")
            got = ops.eva(f"(CIR {n})")
            if r["errors"] or not _close(got, clear_aperture):
                return fail("clear_aperture", f"Clear aperture reads back as {got}.", codev_errors=r["errors"])
            applied.append({"field": "clear_aperture", "from": before["clear_aperture"], "to": got})

        if not applied:
            return {"ok": False, "error_detail": "Nothing to change: give at least one field."}
        return {
            "surface": surface,
            "applied": applied,
            "before": before,
            "after": _surface_state(ops, surface),
            "first_order": _first_order(ops),
            **about_mirror,
            **({"thickness_signs": _thickness_signs(ops, surface, changes)} if mirror is not None else {}),
        }

    return engine.with_ops(fn)


def replace_glass(engine: CodeVEngine, new: str, surfaces: list[int] | None, old: str | None) -> dict:
    """One glass on several surfaces, given by number or by the glass they have now. All or nothing."""
    if bool(surfaces) == bool((old or "").strip()):
        return {"ok": False, "error_detail": "Give surfaces or old (the glass to replace)" + (
            ", not both." if surfaces else ".")}
    if problem := next((p for p in map(glass_error, filter(None, (new, old))) if p), None):
        return {"ok": False, "error_detail": problem}
    if new.strip().upper() in ("", "AIR"):
        return {"ok": False, "error_detail": "AIR would remove the elements. Use set_surface for that, one at a time."}
    copy = snapshots.attempt_copy(engine, "before-glass-change")

    def glasses(ops: Ops) -> list[str]:
        return [glass_name(ops, _name(ops, s)) if s else "" for s in range(_last(ops))]

    def fn(ops: Ops) -> dict:
        def about() -> dict:  # a value it cannot give is no failure of the change
            return ops.soft(lambda: _first_order(ops))[0]

        before, zoomed = glasses(ops), zooms.read(ops, engine.start_dir)
        if surfaces:
            wanted = sorted(set(surfaces))
            if outside := [s for s in wanted if not 1 <= s < len(before)]:
                return {"ok": False, "error_detail": f"Surfaces {outside} are outside 1..{len(before) - 1}."}
            if air := [s for s in wanted if before[s] in ("", "AIR") and Key("glass", "surface", s) not in zoomed]:
                return {"ok": False, "error_detail": f"There is no glass after surfaces {air}, only air. Use "
                        "set_surface to put one there."}
        else:
            wanted = [s for s, g in enumerate(before) if any(
                name not in ("", "AIR") and _glass_matches(old, name) for name in zoomed.get(Key("glass", "surface", s), [g]))]
            if not wanted:
                present = ", ".join(dict.fromkeys(g for g in before if g not in ("", "AIR"))) or "none"
                return {"ok": False, "error_detail": f"No surface has the glass {old!r}. Glasses in the lens: {present}."}
        if all(_glass_matches(new, name) for s in wanted for name in zoomed.get(Key("glass", "surface", s), [before[s]])):
            return {"ok": False, "error_detail": f"Nothing to change: surfaces {wanted} already have {before[wanted[0]]}."}

        if problem := zooms.refusal(zoomed, [Key("glass", "surface", s) for s in wanted]):
            return {"ok": False, "error_detail": problem + " Nothing was changed."}

        first_order = about()

        def change() -> dict:
            for s in wanted:
                r = ops.cmd(f"GLA S{s} {new.strip()}")
                for z in range(1, int(ops.cv.ZoomCount) + 1):
                    got = glass_name(ops, f"S{s} Z{z}" if ops.cv.ZoomCount > 1 else f"S{s}")
                    if r["errors"] or not _glass_matches(new, got):
                        at = f" at zoom position {z}" if ops.cv.ZoomCount > 1 else ""
                        return {"ok": False, "failed_surface": s, "codev_errors": r["errors"], "error_detail":
                                f"Surface {s} reads back as {got!r}{at}, not {new.strip()!r}. Check the name with "
                                "lookup_glass."}
            after = glasses(ops)
            # An earlier surface can be undone by a later one (a pickup between them).
            if undone := [s for s in wanted if not _glass_matches(new, after[s])]:
                return {"ok": False, "failed_surface": undone[0],
                        "error_detail": f"Surface {undone[0]} ended as {after[undone[0]]!r}."}
            out: dict[str, Any] = {
                "replaced": [{"surface": s, "from": before[s], "to": after[s]} for s in wanted],
                "first_order": {"before": first_order, "after": about()}}
            if also := [{"surface": s, "from": before[s], "to": after[s]} for s in range(1, len(before))
                        if s not in wanted and before[s] != after[s]]:
                out["also_changed"] = also
            return out

        return snapshots.attempt(ops, copy, change)

    return snapshots.name_copy(engine.with_ops(fn), copy)


_CODE_OF = {item: code for code, item in variables.ITEMS.items()}


def _shape_variable(surface: shapes.Surface, parameter: str) -> tuple[str, terms.Place] | str:
    """The name of a conic, coefficient or decenter value and its place, or why it cannot be varied."""
    s, name = surface.number, terms.normal(parameter)
    item, _, coefficient = parameter.strip().partition(" ")
    if item in _CODE_OF:  # CODE V's own name, as list_variables gives it
        name = terms.name_of(surface.kind, item, terms.number(surface.kind, coefficient)) or name
    elif not (name in terms.DECENTERS or any(name in terms.places(kind) for kind in terms.NAMES)):
        return (f"{parameter!r} is no parameter: use radius, thickness, glass, conic, a coefficient by its power (r^4) or "
                f"order (Q0), or one of {', '.join(terms.DECENTERS)}.")
    where = terms.place(surface.kind, name)
    if where is None:
        what = terms.NAMES.get(surface.kind, surface.kind)
        return (f"Surface {s} has no {parameter}: its type is {what}"
                + (f", which holds {terms.RANGES[surface.kind]}. Change its type with set_asphere first (a value of 0 is "
                   "enough)." if surface.kind in terms.RANGES else ". Use run_command for the values of this type."))
    if name in terms.DECENTERS and surface.decenter in ("ARR", "EAR"):
        return f"Surface {s} starts or ends a lens array, where CODE V ignores decenters and tilts."
    if name in terms.DECENTERS and surface.decenter in ("", "RET"):
        return (f"Surface {s} " + (f"returns to surface {surface.return_to}, and varying {name} would silently end the return."
                                   if surface.decenter else f"has no decenter, and varying {name} would give it one that also "
                                   "moves every surface after it.") + " Use set_decenter first, which sets the kind.")
    if line := surface.pickup(name):
        return (f"{name} of surface {s} follows a pickup ({line}), which CODE V would delete. Vary the value it follows, or "
                "delete the pickup first (DEL PIK, with run_command).")
    return name, where


NOT_ZOOMED = ("{} is not zoomed: it has one value for every position, which varies for all of them. Give it a value per position "
              "with set_zoom first. Nothing was changed.")


def set_variables(engine: CodeVEngine, changes: list[dict], release_solves: bool = False) -> dict:
    copy = snapshots.attempt_copy(engine, "before-variables")

    def fn(ops: Ops) -> dict:
        if not changes:
            return {"ok": False, "error_detail": "Give at least one change."}
        lens = (shapes.read(ops, engine.start_dir)
                if any(ch["parameter"] not in PARAMETER_CODES for ch in changes) else [])
        commands, places = [], {}
        zoomed, count = zooms.read(ops, engine.start_dir), int(ops.cv.ZoomCount)
        for ch in changes:
            s, param, vary = int(ch["surface"]), ch["parameter"], bool(ch["vary"])
            at = sorted(set(ch.get("zooms") or []))
            if outside := [z for z in at if not 1 <= z <= count]:
                return {"ok": False, "error_detail": f"There is no zoom position {outside[0]}: they go from 1 to {count}. "
                        "Nothing was changed."}
            n, word = _name(ops, s), 0 if vary else 100
            if param in PARAMETER_CODES:
                if at and Key(param, "surface", s) not in zoomed:
                    return {"ok": False, "error_detail": NOT_ZOOMED.format(f"{param} of surface {s}")}
                commands += [(s, param, vary, f"{PARAMETER_CODES[param]} {n}{z and f' Z{z}'} {word}", at) for z in at or [""]]
                continue
            found = _shape_variable(lens[s], param)
            if isinstance(found, str):
                return {"ok": False, "error_detail": found + " Nothing was changed."}
            param, (item, coefficient) = found
            if at and not lens[s].zoomed(param):
                return {"ok": False, "error_detail": NOT_ZOOMED.format(f"{param} of surface {s}")}
            places[(s, param)] = (item, coefficient)
            commands += [(s, param, vary, " ".join(filter(None, (_CODE_OF[item], n, coefficient, z and f"Z{z}", str(word)))), at)
                         for z in at or [""]]

        # Varying a solved value makes CODE V delete the solve with only a
        # warning (e.g. THC on the PIM thickness drops the image solve), so
        # check every change first and apply none if any would do that.
        conflicts = []
        for ch in changes:
            s, param, at = int(ch["surface"]), ch["parameter"], ch.get("zooms")
            if ch["vary"] and param in ("radius", "thickness"):
                kind = "CUY" if param == "radius" else "THI"
                solve, held = _solve(ops, kind, s), at
                if count > 1 and param == "thickness":
                    held = [z for z in zooms.solved(ops, zoomed, s, solve) if z in (at or range(1, count + 1))]
                    solve = (solve or ("PIM" if s else "RED")) if held else ""
                if solve:
                    conflicts.append({"surface": s, "parameter": param, "solve": solve, "kind": kind,
                                      **({"zooms": held} if at else {})})
        if conflicts and not release_solves:
            return {
                "ok": False,
                "error_detail": "Some of these values are held by solves; varying them would delete "
                "the solve. Nothing was changed. Pass release_solves to remove the solves and proceed.",
                "solve_conflicts": [{k: c[k] for k in ("surface", "parameter", "solve", "zooms") if k in c} for c in conflicts],
            }
        return snapshots.attempt(ops, copy, lambda: apply(ops, commands, places, conflicts))

    def apply(ops: Ops, commands: list[tuple], places: dict[tuple, terms.Place], conflicts: list[dict]) -> dict:
        notes: list[str] = []
        for c in conflicts:
            if c.get("zooms"):  # CODE V ends the solve there itself, and leaves it at the other positions
                notes.append(f"Removed solve {c['solve']} on surface {c['surface']} {c['parameter']} at zoom position "
                             f"{', '.join(map(str, c['zooms']))}.")
                continue
            r = _release(ops, c["kind"], c["surface"], c["solve"])
            if r["errors"]:
                return {"ok": False, "error_detail": f"Could not remove solve {c['solve']} on surface {c['surface']}.",
                        "codev_errors": r["errors"]}
            notes.append(f"Removed solve {c['solve']} on surface {c['surface']} {c['parameter']}.")

        results, failed = [], 0
        for s, param, vary, text, at in commands:
            r = ops.cmd(text)
            row = {"surface": s, "parameter": param, "requested": "vary" if vary else "freeze", "command": text,
                   "codev_errors": r["errors"], **({"zooms": at} if at else {})}
            if at and results and all(results[-1].get(k) == row[k] for k in ("surface", "parameter", "zooms", "requested")):
                results[-1]["command"] += f"; {text}"  # the same change at its next position
                results[-1]["codev_errors"] += r["errors"]
                continue
            results.append(row)
            if param == "glass" and vary:
                notes.append(
                    f"Surface {s}: a variable glass is replaced by a fictitious glass model "
                    "(shown as its glass code). Pick a real glass afterwards with set_surface."
                )

        # Read every code back after all changes: from the listing, or from the
        # written lens for what the listing's table does not have.
        zoom_count = int(ops.cv.ZoomCount)
        every = variables._control_codes(variables.write(ops, engine.start_dir), _last(ops) + 1) if zoom_count > 1 else {}
        codes = ({row["surface"]: row for row in control_codes(ops)}
                 if zoom_count == 1 and any((r["surface"], r["parameter"]) not in places for r in results) else {})
        lens = shapes.read(ops, engine.start_dir) if places else []
        for res in results:
            s, param = res["surface"], res["parameter"]
            if (s, param) in places or zoom_count > 1:
                found = (lens[s].codes.get(places[(s, param)], [variables.FROZEN]) if (s, param) in places else
                         every.get((PARAMETER_CODES[param], f"S{s}", ""), ([variables.FROZEN], False))[0])
                if "zooms" in res:
                    found = [found[z - 1] if len(found) > 1 else found[0] for z in res["zooms"]]
                res["now"] = ", ".join(dict.fromkeys(_describe_code(str(code)) for code in found))
            else:
                res["now"] = _describe_code(codes.get(s, {}).get(PARAMETER_CODES[param]))
            want = "variable" if res["requested"] == "vary" else "frozen"
            if res["codev_errors"] or res["now"] != want:
                res["error"] = f"Reads back as {res['now']}, not {want}."
                failed += 1
            if not res["codev_errors"]:
                del res["codev_errors"]
        out: dict[str, Any] = {"results": results, "notes": notes}
        if failed:
            out["ok"] = False
            out["failed_rows"] = failed
            out["error_detail"] = f"{failed} of {len(results)} changes did not take; see error in results."
        return out

    return snapshots.name_copy(engine.with_ops(fn), copy)


ZOOM_NOTE = " zooms gives the zoom positions at which a zoomed value varies; it varies on its own at each."
OTHER_NOTE = (" Parameters other than radius, thickness and glass have CODE V's names. name says what one is, and is what "
              "set_variables takes: r^4 is the coefficient of the 4th power of the radial height, CODE V's A. One without "
              "a name can be frozen with run_command, e.g. HCC S1 C2 100 for the code HCC S1 C2.")
COUPLED_NOTE = " Coupled entries with the same group vary together; a negative group varies with opposite sign."
UNREAD_NOTE = ("Only radii, thicknesses and glasses could be read, a zoomed one at zoom position 1. Aspheric, "
               "grating, decenter, per-zoom and other values may be variable too; run_command LIS shows most of "
               "their control codes (0 is variable).")


def list_variables_in(ops: Ops, folder: str) -> dict:
    """Same as ``list_variables``, inside an existing COM call. ``folder`` is where CODE V can write a file."""
    varying, coupled, solves = [], [], []
    for row in control_codes(ops):
        for param, code in PARAMETER_CODES.items():
            value = row.get(code)
            desc = _describe_code(value)
            entry = {"surface": row["surface"], "parameter": param}
            if desc == "variable":
                varying.append(entry)
            elif desc.startswith("coupled"):
                coupled.append({**entry, "group": int(value)})
            elif desc.startswith("solve"):
                solves.append({**entry, "solve": value})
    zoomed = ops.soft(lambda: zooms.read(ops, folder))[0] or {}
    if held := [z for z, on in enumerate(zoomed.get(Key("paraxial_image_solve"), []), 1) if on]:
        last = _last(ops) - 1
        solves = [e for e in solves if (e["surface"], e["parameter"]) != (last, "thickness")]
        solves.append({"surface": last, "parameter": "thickness", "solve": "PIM", "zooms": held})
    every, errors, _ = ops.soft(lambda: variables.read(ops, folder))
    if every is None:
        return {"variables": varying, "coupled": coupled, "solves": solves,
                "unread": "; ".join(dict.fromkeys(errors)), "note": UNREAD_NOTE + COUPLED_NOTE}
    listed = every["variables"] + every["coupled"]
    note = "Everything not listed is frozen, or follows a solve or a pickup." + COUPLED_NOTE
    if any("zooms" in e for e in listed):
        note += ZOOM_NOTE
    if any("code" in e for e in listed):
        note += OTHER_NOTE
    return {**every, "solves": solves, "note": note}


def list_variables(engine: CodeVEngine) -> dict:
    return engine.with_ops(lambda ops: list_variables_in(ops, engine.start_dir))


def insert_surface(
    engine: CodeVEngine, at: int, radius: float | None, thickness: float | None, glass: str | None
) -> dict:
    if glass is not None and (problem := glass_error(glass)):
        return {"ok": False, "error_detail": problem}  # before inserting, so a refusal changes nothing

    def fn(ops: Ops) -> dict:
        last = _last(ops)
        if not 1 <= at <= last:
            raise ValueError(f"Insert position must be 1..{last}; the new surface goes before the current surface {at}.")
        n_before, stop_before = last + 1, int(ops.eva("(STO)"))
        r = ops.cmd(f"INS S{at}")
        n_after = _last(ops) + 1
        if r["errors"] or n_after != n_before + 1:
            return {"ok": False, "error_detail": f"Surface count went {n_before} -> {n_after}.",
                    "codev_errors": r["errors"]}
        return {
            "inserted_at": at,
            "surfaces": n_after,
            "stop_surface": {"before": stop_before, "after": int(ops.eva("(STO)"))},
            "new_surface": _surface_state(ops, at),
            "note": "The new surface is flat, air and zero thickness until set; "
            "surfaces from here on are renumbered up by one.",
        }

    result = engine.with_ops(fn)
    if result["ok"] and any(v is not None for v in (radius, thickness, glass)):
        result["set"] = set_surface(engine, at, radius, thickness, glass, None, False)
        result["ok"] = result["set"]["ok"]
    return result


def delete_surface(engine: CodeVEngine, surface: int) -> dict:
    def fn(ops: Ops) -> dict:
        last = _last(ops)
        if not 1 <= surface <= last - 1:
            raise ValueError(f"Only surfaces 1..{last - 1} can be deleted (not the object or image).")
        stop_before = int(ops.eva("(STO)"))
        removed = _surface_state(ops, surface)
        if lost := [zooms.entry(key, values) for key, values in zooms.read(ops, engine.start_dir).items()
                    if (key.kind, key.number) == ("surface", surface)]:
            removed["zoomed"] = lost
        r = ops.cmd(f"DEL S{surface}")
        n_after = _last(ops) + 1
        if r["errors"] or n_after != last:
            return {"ok": False, "error_detail": f"Surface count went {last + 1} -> {n_after}.",
                    "codev_errors": r["errors"]}
        stop_after = int(ops.eva("(STO)"))
        out = {
            "deleted": removed,
            "surfaces": n_after,
            "stop_surface": {"before": stop_before, "after": stop_after},
            "first_order": _first_order(ops),
        }
        if surface == stop_before:
            out["warning"] = f"The deleted surface was the stop; CODE V moved it to surface {stop_after}."
        return out

    return engine.with_ops(fn)


def set_stop(engine: CodeVEngine, surface: int) -> dict:
    def fn(ops: Ops) -> dict:
        last = _last(ops)
        if not 1 <= surface <= last - 1:
            raise ValueError(f"The stop must be on surface 1..{last - 1}.")
        if problem := zooms.refusal(zooms.read(ops, engine.start_dir), [Key("stop")]):
            return {"ok": False, "error_detail": problem}
        before = int(ops.eva("(STO)"))
        r = ops.cmd(f"STO S{surface}")
        after = int(ops.eva("(STO)"))
        if r["errors"] or after != surface:
            return {"ok": False, "error_detail": f"Stop reads back as surface {after}.", "codev_errors": r["errors"]}
        return {"stop_surface": {"before": before, "after": after}, "first_order": _first_order(ops)}

    return engine.with_ops(fn)
