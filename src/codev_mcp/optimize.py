"""Typed optimization: build the AUT run from structured input, run it, read the result.

The run is assembled from validated parts (no free command text), the lens is
snapshotted first, and the result is read from CODE V's own database items
(AUT.ERF for the error function and its parts) rather than parsed from the
listing; only the per-cycle history comes from the listing. Each constraint's
achieved value is read back so the caller can see whether it was met.
"""

from __future__ import annotations

import re
import time
from typing import Any

from codev_mcp import edits, snapshots, zooms
from codev_mcp import variables as variables_of
from codev_mcp.engine import CodeVEngine, CodeVError, Ops

QUANTITY = re.compile(r"^[A-Z][A-Z0-9]{1,5}$")
QUALIFIERS = re.compile(r"^[A-Za-z0-9 .]*$")  # e.g. "S3", "S1..11", "Z2 F3", "MEC"
INVALID_ERF = 9.999e9
EQUALITY_TOLERANCE = 1e-4

THICKNESS_LIMITS = {
    "max_center": "MXT",
    "min_center": "MNT",
    "min_edge": "MNE",
    "min_air_axial": "MNA",
    "min_air_edge": "MAE",
}

# The last run's specification, so a result can be collected after a long run.
_last: dict[str, Any] = {}


def _number(value: Any, label: str) -> str:
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number, not {value!r}.")
    return f"{x:.12g}"


def build_command(
    constraints: list[dict] | None,
    thickness_limits: dict | None,
    field_weights: list[float] | None,
    error_function: str,
    cycles: int,
    min_improvement: float | None = None,
    weights: list[list[float]] | None = None,
    search_minutes: float | None = None,
) -> tuple[str, list[dict]]:
    """The AUT command and a normalised list of the constraints it contains.

    ``weights`` has one weight per zoom position and field, and takes the place of ``field_weights``.
    ``search_minutes`` makes it a Global Synthesis run (search.py), and ``cycles`` the most for each solution.
    """
    if not 1 <= int(cycles) <= 500:
        raise ValueError("cycles must be 1..500.")
    parts = ["AUT", f"MXC {int(cycles)}"]
    if search_minutes is not None:
        parts += ["GS Yes", f"TIM {float(search_minutes):.12g}"]
    if min_improvement is not None:
        if not 0 <= float(min_improvement) < 1:
            raise ValueError("min_improvement is a fraction per cycle, 0 to below 1 (CODE V's default is 0.05).")
        parts.append(f"IMP {float(min_improvement):.12g}")
    if error_function == "wavefront":
        parts.append("WFR Yes")
    elif error_function != "ray":
        raise ValueError("error_function must be 'ray' or 'wavefront'.")
    for key, value in (thickness_limits or {}).items():
        if key not in THICKNESS_LIMITS:
            raise ValueError(f"thickness_limits keys are {sorted(THICKNESS_LIMITS)}, not {key!r}.")
        if value is not None:
            parts.append(f"{THICKNESS_LIMITS[key]} {_number(value, key)}")
    for i, w in enumerate(field_weights or [], start=1):
        value = _number(w, f"field_weights[{i - 1}]")
        if weights is None:
            parts.append(f"WTF F{i} {value}")
    parts += [f"WTF F{f} Z{z} {_number(w, 'weight')}" for z, row in enumerate(weights or [], start=1)
              for f, w in enumerate(row, start=1)]
    normalised = []
    for c in constraints or []:
        q = str(c.get("quantity", "")).strip().upper()
        quals = str(c.get("qualifiers") or "").strip()
        if not QUANTITY.match(q):
            raise ValueError(f"Constraint quantity {q!r} is not a CODE V constraint keyword (e.g. EFL, OAL, BFL, CT).")
        if not QUALIFIERS.match(quals):
            raise ValueError(f"Constraint qualifiers {quals!r} may contain only letters, digits, spaces and '.'.")
        eq, lo, hi = c.get("equals"), c.get("min"), c.get("max")
        if eq is not None and (lo is not None or hi is not None):
            raise ValueError(f"{q}: give either equals, or min and/or max.")
        if eq is None and lo is None and hi is None:
            raise ValueError(f"{q}: give equals, min or max.")
        text = f"{q} {quals}".strip()
        if eq is not None:
            text += f" = {_number(eq, q)}"
        else:
            if lo is not None:
                text += f" > {_number(lo, q)}"
            if hi is not None:
                text += f" < {_number(hi, q)}"
        parts.append(text)
        normalised.append({"quantity": q, "qualifiers": quals, "equals": eq, "min": lo, "max": hi})
    parts.append("GO")
    return "; ".join(parts), normalised


def _variable_values(ops: Ops, listed: dict) -> dict[str, Any]:
    """The value of everything the run may move: variables and coupled values, as ``list_variables`` gives them."""
    out = {}
    for v in listed["variables"] + listed["coupled"]:
        for label, expr in variables_of.value_items(v).items():
            value, errors, _ = ops.soft(lambda expr=expr: ops.eva(expr))
            out[label] = None if errors else value
    return out


def _names(listed: dict) -> dict[str, str]:
    """What the values with CODE V's names are, by the label ``_variable_values`` gives them."""
    return {label: v["name"] for v in listed["variables"] + listed["coupled"] if "name" in v
            for label in variables_of.value_items(v)}


def _weights(ops: Ops, zoom_weights: list[float], field_weights: list[float] | None) -> list[list[float]]:
    """The weight of each field at each zoom position: the position's times the field's, which AUT takes as one."""
    zoom_count, fields = int(ops.cv.ZoomCount), int(ops.cv.FieldCount)
    if len(zoom_weights) != zoom_count:
        raise ValueError(f"zoom_weights must have one weight per zoom position ({zoom_count}), not {len(zoom_weights)}.")
    if field_weights and len(field_weights) != fields:
        raise ValueError(f"field_weights must have one weight per field ({fields}) when zoom_weights is given.")
    return [[w * (field_weights[f - 1] if field_weights else float(ops.eva(f"(WTF F{f} Z{z})"))) for f in range(1, fields + 1)]
            for z, w in enumerate(zoom_weights, start=1)]


def _by_zoom(ops: Ops) -> list[dict[str, Any]]:
    """Focal length and RMS spot diameters at each position of a zoomed lens; none for one that is not."""
    rows = []
    for z in range(1, int(ops.cv.ZoomCount) + 1) if int(ops.cv.ZoomCount) > 1 else ():
        efl = ops.soft(lambda: ops.eva(f"(EFL Z{z})"))[0]
        spots = [ops.soft(lambda: float(ops.eva(f"RMSSPOT({z},{f},1,0.01)")))[0] for f in range(1, int(ops.cv.FieldCount) + 1)]
        rows.append({"efl": efl, "rms_spot_diameter": [None if v is None or v < 0 else v for v in spots]})
    return rows


def _at(constraint: dict) -> str | None:
    """The zoom qualifier of a constraint, such as Z2."""
    return next((q.upper() for q in constraint["qualifiers"].split() if re.fullmatch(r"[Zz]\d+", q)), None)


def _erf(ops: Ops) -> dict[str, Any]:
    out = {}
    for key, expr in (("total", "(AUT.ERF ALL)"), ("aberration", "(AUT.ERF ABR)"), ("constraint", "(AUT.ERF CON)")):
        value, errors, _ = ops.soft(lambda expr=expr: ops.eva(expr))
        out[key] = None if errors or value is None or (isinstance(value, float) and (value < 0 or value >= INVALID_ERF)) else value
    valid, errors, _ = ops.soft(lambda: ops.eva("(OPT ERF)"))
    out["valid"] = None if errors else (valid == 1.0)
    return out


def _constraint_values(ops: Ops, constraints: list[dict]) -> list[dict]:
    rows = []
    for c in constraints:
        expr = f"({c['quantity']} {c['qualifiers']})".replace(" )", ")")
        value, errors, _ = ops.soft(lambda expr=expr: ops.eva(expr))
        row = {**c, "value": None if errors else value}
        if row["value"] is None:
            row["status"] = "value not readable as a database item"
        elif isinstance(row["value"], (int, float)):
            v = float(row["value"])
            if c["equals"] is not None:
                # AUT solves constraints with Lagrange multipliers to a small residual,
                # typically a few parts in 1e5; judge equality at 1e-4 relative.
                tol = EQUALITY_TOLERANCE * max(1.0, abs(c["equals"]))
                row["deviation"] = float(f"{v - c['equals']:.6g}")
                row["status"] = "met" if abs(v - c["equals"]) <= tol else f"off by {v - c['equals']:.6g}"
            else:
                # An active limit is solved to the same residual as an equality.
                low_ok = c["min"] is None or v >= c["min"] - EQUALITY_TOLERANCE * max(1.0, abs(c["min"]))
                high_ok = c["max"] is None or v <= c["max"] + EQUALITY_TOLERANCE * max(1.0, abs(c["max"]))
                row["status"] = "met" if low_ok and high_ok else "violated"
        rows.append(row)
    return rows


def _history(listing: str) -> list[float]:
    """Error function per cycle. CODE V prints each cycle's block twice, so key by cycle number."""
    by_cycle: dict[int, float] = {}
    for m in re.finditer(r"CYCLE NUMBER\s+(\d+):\s*ERR\.\s*F\.\s*=\s*(-?[\d.]+(?:[eE][-+]?\d+)?)", listing):
        by_cycle.setdefault(int(m.group(1)), float(m.group(2)))
    return [by_cycle[k] for k in sorted(by_cycle)]


def _stop_reason(listing: str, history: list[float], cycles_limit: int | None) -> dict[str, Any]:
    """Why AUT stopped (its closing message), and whether another run looks worthwhile."""
    out: dict[str, Any] = {}
    messages = re.findall(r"^\s*(\S[^\n]*\bAUTO\b[^\n]*?)\s*$", listing, re.M)
    if messages:
        out["stopped_because"] = messages[-1].strip()
    gain = (history[-2] - history[-1]) / history[-2] if len(history) >= 2 and history[-2] else None
    if gain is not None:
        out["last_cycle_gain"] = round(gain, 4)
    if "less than IMP" in out.get("stopped_because", "") and gain is not None and gain > 0.01:
        out["hint"] = (f"AUT stopped on its improvement rule (cycles gaining under the IMP fraction, default 5%) "
                       f"while the last cycle still gained {gain:.1%}. Run optimize again, or pass a smaller "
                       "min_improvement.")
    elif cycles_limit is not None and len(history) - 1 >= cycles_limit:
        out["hint"] = "AUT used every allowed cycle; raise cycles to let it continue."
    if m := list(re.finditer(r"Frozen Thickness Violations:\s*\n([^\n]*)", listing)):
        found = re.findall(r"(M[nx]\s+[A-Z]{2}\s+S\w+)", m[-1].group(1))
        if found:
            out["thickness_violations"] = [" ".join(f.split()) for f in found]
    return out


def _undo(label: str) -> str:
    return f"The lens from before is in snapshot {label!r}: restore_snapshot({label!r})."


def _session_ended() -> dict:
    return {"ok": False, "command": _last["command"], "snapshot": _last["snapshot"],
            "error_detail": "The CODE V session that ran this optimization has ended, so its result is lost. "
            + _undo(_last["snapshot"])}


def start(engine: CodeVEngine, variables: list[dict] | None, constraints: list[dict] | None,
          thickness_limits: dict | None, field_weights: list[float] | None, error_function: str,
          cycles: int, release_solves: bool, min_improvement: float | None = None,
          zoom_weights: list[float] | None = None) -> dict:
    command, normalised = build_command(constraints, thickness_limits, field_weights, error_function, cycles,
                                        min_improvement)
    if zoom_weights is not None:
        if any(float(w) < 0 for w in zoom_weights) or not any(zoom_weights):
            raise ValueError("zoom_weights must be 0 or more, and not all 0.")
        # Worked out before anything is changed, so that a wrong number of them leaves the lens as it is.
        found = engine.with_ops(lambda ops: {"weights": _weights(ops, zoom_weights, field_weights)})
        if not found["ok"]:
            return {**found, "error_detail": str(found.get("error_detail") or found.get("exception", "")).removeprefix("ValueError: ")}
        command, normalised = build_command(constraints, thickness_limits, field_weights, error_function, cycles,
                                            min_improvement, found["weights"])

    def snapshot(ops: Ops) -> dict:
        if ops.cv.IsExecutingCommand:
            return {"ok": False, "error_detail": "A long command is already running."}
        snap = snapshots.save_in(engine, ops, snapshots.auto_label(), f"before optimize: {command[:100]}", True)
        if not snap.get("ok", True):
            return {"ok": False, "error_detail": "Snapshot failed; optimization not started.", "snapshot": snap}
        return snap

    # Setting variables can delete solves and replace glasses with models, so
    # the snapshot that undoes the run has to come before it.
    snap: dict[str, Any] | None = None
    if variables:
        snap = engine.with_ops(snapshot)
        if not snap["ok"]:
            return snap
        r = edits.set_variables(engine, variables, release_solves)
        if not r["ok"]:
            return {**r, "ok": False, "snapshot": snap["label"], "note": "Variables could not be set; optimization not "
                    f"started. {_undo(snap['label'])}"}

    def fn(ops: Ops) -> dict:
        nonlocal snap
        if ops.cv.IsExecutingCommand:
            return {"ok": False, "error_detail": "A long command is already running."}
        listed = edits.list_variables_in(ops, engine.start_dir)
        varying = listed["variables"] + listed["coupled"]
        if not varying:
            return {"ok": False, "error_detail": "Nothing is variable. Pass variables, or use set_variables first.",
                    **({"snapshot": snap["label"]} if snap else {})}
        if snap is None:
            snap = snapshot(ops)
            if not snap.get("ok", True):
                return snap
        before = {"variables": _variable_values(ops, listed), "efl": ops.soft(lambda: ops.eva("(EFL)"))[0],
                  "by_zoom": _by_zoom(ops)}
        if before["by_zoom"]:
            before["constraints"] = [c["value"] for c in _constraint_values(ops, normalised)]
        engine.start_long(ops.cv, command)
        _last.clear()
        _last.update(command=command, constraints=normalised, before=before, snapshot=snap["label"],
                     started=time.time(), cycles=int(cycles), session=engine.session_id, zoom_weights=zoom_weights)
        return {"started": True, "command": command, "snapshot": snap["label"], "variable_count": len(varying)}

    return engine.with_ops(fn)


def result(engine: CodeVEngine, listing: str | None = None) -> dict:
    if not _last:
        return {"ok": False, "error_detail": "No optimization has been started by this server."}
    if engine.session_lost(_last["session"]):
        return _session_ended()  # said without starting CODE V

    def fn(ops: Ops) -> dict:
        if engine.session_lost(_last["session"]):  # an idle release whose lens could not be restored
            return _session_ended()
        if ops.cv.IsExecutingCommand:
            return {"executing": True, "elapsed_s": round(time.time() - _last["started"], 1)}
        text = listing if listing is not None else engine.command_output()
        history = _history(text)
        listed = edits.list_variables_in(ops, engine.start_dir)
        after = {"variables": _variable_values(ops, listed), "efl": ops.soft(lambda: ops.eva("(EFL)"))[0]}
        names = _names(listed)
        changes = {
            k: {"before": _last["before"]["variables"].get(k), "after": v, **({"name": names[k]} if k in names else {})}
            for k, v in after["variables"].items()
        }
        out: dict[str, Any] = {
            "executing": False,
            "command": _last["command"],
            "snapshot": _last["snapshot"],
            "error_function": _erf(ops),
            "history": {"cycles": max(len(history) - 1, 0), "first": history[0] if history else None,
                        "last": history[-1] if history else None, "values": history[:60]},
            "variables": changes,
            "constraints": _constraint_values(ops, _last["constraints"]),
            "efl": {"before": _last["before"]["efl"], "after": after["efl"]},
            **_stop_reason(text, history, _last.get("cycles")),
            "note": f"Undo with restore_snapshot('{_last['snapshot']}'). Constraints count as met within "
                    f"{EQUALITY_TOLERANCE:g} relative; each row gives the value reached.",
        }
        if by_zoom := _by_zoom(ops):
            _report_zooms(ops, out, by_zoom)
        if "unread" in listed:
            out["variables_note"] = "variables may be incomplete. " + edits.UNREAD_NOTE
        unmet = [c for c in out["constraints"] if c.get("status") not in ("met", "value not readable as a database item")]
        if unmet:
            out["warning"] = f"{len(unmet)} constraint(s) not met."
        if out.get("thickness_violations"):
            out["warning"] = (out.get("warning", "") + " " if out.get("warning") else "") + \
                "AUT reported thickness limit violations: " + ", ".join(out["thickness_violations"]) + "."
        if not history:
            out["listing_tail"] = text[-1500:]
        return out

    return engine.with_ops(fn)


def _report_zooms(ops: Ops, out: dict[str, Any], after: list[dict]) -> None:
    """Add what a zoomed lens did at each position."""
    before = _last["before"]
    named = zooms.titles(ops, None)
    weights = _last.get("zoom_weights")
    out["by_zoom"] = [
        {"zoom": z, **({"title": named[z - 1]} if named else {}), **({"weight": weights[z - 1]} if weights else {}),
         **{key: {"before": old[key], "after": new[key]} for key in new}}
        for z, (old, new) in enumerate(zip(before["by_zoom"], after), start=1)]
    everywhere = []
    for row, value in zip(out["constraints"], before.get("constraints", [])):
        row["before"] = value
        row["zoom"] = int((_at(row) or "Z1")[1:])
        if _at(row) is None:
            everywhere.append(f"{row['quantity']} {row['qualifiers']}".strip())
    if everywhere:
        out["zoom_note"] = (f"CODE V held {', '.join(everywhere)} at zoom position 1 only. A constraint for another position needs "
                            "a qualifier of its own, e.g. 'Z2'.")


def run(engine: CodeVEngine, wait_s: float, **spec: Any) -> dict:
    started = start(engine, **spec)
    if not started.get("started"):
        return started
    deadline = time.time() + max(0.0, min(float(wait_s), 600.0))
    # CODE V reports problems in the run (a rejected constraint, ray failures)
    # as events, at the start or while it executes; keep them for the report.
    errors: list[str] = list(started.get("errors", []))
    warnings: list[str] = list(started.get("warnings", []))
    while time.time() < deadline:
        poll = engine.async_poll(1000)
        errors += poll.get("errors", [])
        warnings += poll.get("warnings", [])
        if engine.session_lost(_last["session"]) or not (poll.get("not_run") or "executing" in poll):
            # No answer about the run: do not report on whatever lens is there now.
            detail = poll.get("error_detail") or poll.get("exception") or "the CODE V session ended."
            return {**poll, "ok": False, "command": started["command"], "snapshot": started["snapshot"],
                    "errors": errors, "warnings": warnings,
                    "error_detail": f"The optimization did not finish: {detail} {_undo(started['snapshot'])}"}
        if poll.get("executing") is False:
            break
    r = result(engine)
    r["errors"] = errors + r.get("errors", [])
    r["warnings"] = warnings + r.get("warnings", [])
    if r["errors"]:
        r["ok"] = False
    # CODE V skips a constraint it does not accept (e.g. "Invalid constraint
    # BFL") and runs on without it; say so on that constraint's row.
    rejected = {m.group(1).upper() for e in r["errors"] if (m := re.search(r"Invalid constraint\s+(\w+)", e))}
    for c in r.get("constraints", []):
        if c["quantity"] in rejected:
            c["status"] = "rejected by CODE V: not a valid constraint, so the run went ahead without it"
    if rejected:
        r["warning"] = (r.get("warning", "") + " " if r.get("warning") else "") + \
            f"CODE V rejected constraint(s) {sorted(rejected)}; the result was optimized without them."
    if r.get("executing"):
        r["hint"] = "Still running. Call get_optimization_result later, or stop_long_command to halt it."
        r["snapshot"] = started["snapshot"]
        r["command"] = started["command"]
    return r


__all__ = ["build_command", "run", "start", "result", "CodeVError"]
