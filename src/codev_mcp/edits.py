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
from pathlib import Path
from typing import Any

from codev_mcp import snapshots, variables
from codev_mcp.engine import CodeVEngine, CodeVError, Ops
from codev_mcp.inputs import glass_error
from codev_mcp.variables import PARAMETER_CODES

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


def glass_name(ops: Ops, n: str) -> str:
    """The glass after a surface as set_surface accepts it: NAME_CATALOG, since a name can be in several catalogs.

    Air, glass codes in no catalog, model glasses and private glasses (defined
    in the lens itself) have the name CODE V gives alone.
    """
    name = str(ops.eva(f"(GLA {n})"))
    if name in ("", "AIR"):
        return name
    catalog, _, _ = ops.soft(lambda: str(ops.eva(f"(GLA CAT {n})")))
    return f"{name}_{catalog}" if catalog and catalog != "PRIVATE" else name


def _surface_state(ops: Ops, s: int) -> dict:
    n = _name(ops, s)
    return {
        "surface": s,
        "radius": ops.eva(f"(RDY {n})"),
        "thickness": ops.eva(f"(THI {n})"),
        "glass": glass_name(ops, n),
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


def set_surface(
    engine: CodeVEngine,
    surface: int,
    radius: float | None,
    thickness: float | None,
    glass: str | None,
    clear_aperture: float | None,
    release_solves: bool,
) -> dict:
    if glass is not None and (problem := glass_error(glass)):
        return {"ok": False, "surface": surface, "failed_field": "glass", "error_detail": problem}

    def fn(ops: Ops) -> dict:
        n = _name(ops, surface)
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
    folder = Path(engine.start_dir) / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    copy = snapshots.work_copy(folder, "before-glass-change")

    def glasses(ops: Ops) -> list[str]:
        return [glass_name(ops, _name(ops, s)) if s else "" for s in range(_last(ops))]

    def fn(ops: Ops) -> dict:
        def about() -> dict:  # a value it cannot give is no failure of the change
            return ops.soft(lambda: _first_order(ops))[0]

        before = glasses(ops)
        if surfaces:
            wanted = sorted(set(surfaces))
            if outside := [s for s in wanted if not 1 <= s < len(before)]:
                return {"ok": False, "error_detail": f"Surfaces {outside} are outside 1..{len(before) - 1}."}
            if air := [s for s in wanted if before[s] in ("", "AIR")]:
                return {"ok": False, "error_detail": f"There is no glass after surfaces {air}, only air. Use "
                        "set_surface to put one there."}
        else:
            wanted = [s for s, g in enumerate(before) if g not in ("", "AIR") and _glass_matches(old, g)]
            if not wanted:
                present = ", ".join(dict.fromkeys(g for g in before if g not in ("", "AIR"))) or "none"
                return {"ok": False, "error_detail": f"No surface has the glass {old!r}. Glasses in the lens: {present}."}
        if all(_glass_matches(new, before[s]) for s in wanted):
            return {"ok": False, "error_detail": f"Nothing to change: surfaces {wanted} already have {before[wanted[0]]}."}

        own, first_order = snapshots.fingerprint(ops), about()
        r = ops.cmd(f'sav "{copy}"')
        if r["errors"] or not copy.is_file():
            return {"ok": False, "error_detail": "Could not save a copy of the lens to go back to, so nothing was changed."}
        failed: dict[str, Any] = {}
        try:
            for s in wanted:
                r = ops.cmd(f"GLA S{s} {new.strip()}")
                for z in range(1, int(ops.cv.ZoomCount) + 1):
                    got = glass_name(ops, f"S{s} Z{z}" if ops.cv.ZoomCount > 1 else f"S{s}")
                    if r["errors"] or not _glass_matches(new, got):
                        at = f" at zoom position {z}" if ops.cv.ZoomCount > 1 else ""
                        failed = {"failed_surface": s, "codev_errors": r["errors"], "error_detail":
                                  f"Surface {s} reads back as {got!r}{at}, not {new.strip()!r}. Check the name with "
                                  "lookup_glass."}
                        break
                if failed:
                    break
            after = glasses(ops)
            # An earlier surface can be undone by a later one (a pickup between them).
            if not failed and (undone := [s for s in wanted if not _glass_matches(new, after[s])]):
                failed = {"failed_surface": undone[0], "error_detail": f"Surface {undone[0]} ended as {after[undone[0]]!r}."}
        except Exception as exc:
            failed = {"error_detail": f"{type(exc).__name__}: {exc}."}
        if failed:
            try:
                problem = snapshots.put_back(ops, copy, own)
            except Exception as exc:
                problem = {"differences": [f"{type(exc).__name__}: {exc}"]}
            if problem:
                return {"ok": False, **failed, **problem, "copy": str(copy), "error_detail": failed["error_detail"]
                        + f" The lens could not be put back. A copy from before is in {copy}: open it with open_lens."}
            copy.unlink(missing_ok=True)
            return {"ok": False, **failed, "error_detail": failed["error_detail"] + " The lens is as it was before the call."}
        copy.unlink(missing_ok=True)
        out: dict[str, Any] = {
            "replaced": [{"surface": s, "from": before[s], "to": after[s]} for s in wanted],
            "first_order": {"before": first_order, "after": about()}}
        if also := [{"surface": s, "from": before[s], "to": after[s]} for s in range(1, len(before))
                    if s not in wanted and before[s] != after[s]]:
            out["also_changed"] = also
        return out

    r = engine.with_ops(fn)
    if not r["ok"] and copy.is_file():
        r.setdefault("copy", str(copy))  # also when CODE V hung or stopped, and the lens went with it
    return r


def set_variables(engine: CodeVEngine, changes: list[dict], release_solves: bool = False) -> dict:
    def fn(ops: Ops) -> dict:
        if not changes:
            return {"ok": False, "error_detail": "Give at least one change."}
        commands = []
        for ch in changes:
            s, param, vary = int(ch["surface"]), ch["parameter"], bool(ch["vary"])
            if param not in PARAMETER_CODES:
                raise ValueError(f"parameter must be one of {sorted(PARAMETER_CODES)}, not {param!r}.")
            commands.append((s, param, vary, f"{PARAMETER_CODES[param]} {_name(ops, s)} {0 if vary else 100}"))

        # Varying a solved value makes CODE V delete the solve with only a
        # warning (e.g. THC on the PIM thickness drops the image solve), so
        # check every change first and apply none if any would do that.
        conflicts = []
        for s, param, vary, _ in commands:
            if vary and param in ("radius", "thickness"):
                kind = "CUY" if param == "radius" else "THI"
                solve = _solve(ops, kind, s)
                if solve:
                    conflicts.append({"surface": s, "parameter": param, "solve": solve, "kind": kind})
        notes: list[str] = []
        if conflicts and not release_solves:
            return {
                "ok": False,
                "error_detail": "Some of these values are held by solves; varying them would delete "
                "the solve. Nothing was changed. Pass release_solves to remove the solves and proceed.",
                "solve_conflicts": [{k: c[k] for k in ("surface", "parameter", "solve")} for c in conflicts],
            }
        for c in conflicts:
            r = _release(ops, c["kind"], c["surface"], c["solve"])
            if r["errors"]:
                return {"ok": False, "error_detail": f"Could not remove solve {c['solve']} on surface {c['surface']}.",
                        "codev_errors": r["errors"]}
            notes.append(f"Removed solve {c['solve']} on surface {c['surface']} {c['parameter']}.")

        results, failed = [], 0
        for s, param, vary, text in commands:
            r = ops.cmd(text)
            results.append({"surface": s, "parameter": param, "requested": "vary" if vary else "freeze",
                            "command": text, "codev_errors": r["errors"]})
            if param == "glass" and vary:
                notes.append(
                    f"Surface {s}: a variable glass is replaced by a fictitious glass model "
                    "(shown as its glass code). Pick a real glass afterwards with set_surface."
                )

        # Read every code back from the listing, after all changes.
        codes = {row["surface"]: row for row in control_codes(ops)}
        for res in results:
            code = PARAMETER_CODES[res["parameter"]]
            got = codes.get(res["surface"], {}).get(code)
            res["now"] = _describe_code(got)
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
        return out

    return engine.with_ops(fn)


ZOOM_NOTE = " zooms gives the zoom positions at which a zoomed value varies; it varies on its own at each."
OTHER_NOTE = (" Parameters other than radius, thickness and glass have CODE V's names (A is the 4th-order aspheric "
              "coefficient); set_variables does not cover them, so freeze one with run_command, e.g. AC S1 100 for "
              "the code AC S1.")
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
        before = int(ops.eva("(STO)"))
        r = ops.cmd(f"STO S{surface}")
        after = int(ops.eva("(STO)"))
        if r["errors"] or after != surface:
            return {"ok": False, "error_detail": f"Stop reads back as surface {after}.", "codev_errors": r["errors"]}
        return {"stop_surface": {"before": before, "after": after}, "first_order": _first_order(ops)}

    return engine.with_ops(fn)
