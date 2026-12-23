"""Tolerance analysis with CODE V's TOR (wavefront differential tolerancing).

TOR's results exist only in its listing, so this module parses it. Per field
and zoom position TOR prints a sensitivity block: the nominal
performance (RMS wavefront or MTF), one row per tolerance with the change in
performance for plus and minus errors and the compensator moves, the
probable change, and a cumulative-probability table. A closing PERFORMANCE
SUMMARY gives each field's design value and its value with tolerances.

TOR has two modes. Sensitivity (SNS) evaluates the tolerances as they are;
inverse sensitivity (INV, TOR's own default) resizes each variable tolerance
so that it alone causes a set degradation, and writes those sizes into the
lens. When the lens has no tolerances TOR generates its default set, and the
back focus as compensator when none is defined. In every case this module
leaves the lens's tolerances and compensators as they were.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from codev_mcp import snapshots, toldata
from codev_mcp.engine import CodeVEngine, Ops

NUM = r"-?\d+\.\d*(?:[eE][-+]?\d+)?"
ROW = re.compile(rf"^\s+([A-Z]{{2,4}}(?:\s+[A-Z]{{1,3}}\d*)?\s+S[\dI][\d.I]*(?:\s+[A-Z0-9']+)?)\s+({NUM})([a-z]?)\s+({NUM})\s+({NUM})((?:\s+{NUM})*)\s*$")
CUMULATIVE = re.compile(rf"^\s*(\d+\.\d)\s+PCT\.\s+({NUM})")
# Inverse mode heads each block INVERSE SENSITIVITY, sensitivity mode SENSITIVITY ANALYSIS.
BLOCK = r"(?:I N V E R S E\s+)?S E N S I T I V I T Y(?:\s+A N A L Y S I S)?"


def _ordered(name: str) -> str:
    """TOR can print a range backwards (RLY S8..7); list it low to high, as TLI does."""
    return re.sub(r"S(\d+)\.\.(\d+)", lambda m: f"S{min(int(m.group(1)), int(m.group(2)))}.."
                  f"{max(int(m.group(1)), int(m.group(2)))}", name)


def _blocks(listing: str) -> list[str]:
    parts = re.split(BLOCK, listing)
    return parts[1:]


def _field_block(block: str, position: int) -> dict[str, Any]:
    out: dict[str, Any] = {"zoom": position}
    criterion = "mtf" if "MODULATION TRANSFER FUNCTION" in block[:400] else "rms"
    out["criterion"] = criterion
    if m := re.search(r"FIELD \(X,Y\) = \(\s*(" + NUM + r"),\s*(" + NUM + r")\)MAX,\s*\(\s*(" + NUM + r"),\s*(" + NUM
                      + r")\)(\w+)", block):
        out["field_relative"] = [float(m.group(1)), float(m.group(2))]
        out["field_value"] = [float(m.group(3)), float(m.group(4))]
        out["field_units"] = m.group(5).lower()
    if m := re.search(r"FIELD WEIGHT =\s*(" + NUM + ")", block):
        out["field_weight"] = float(m.group(1))
    if m := re.search(r"NOMINAL (?:RMS|MTF)\s+=\s*(" + NUM + ")", block):
        out["nominal"] = float(m.group(1))
    if criterion == "mtf":
        if m := re.search(r"FREQUENCY =\s*(" + NUM + ")", block):
            out["frequency"] = float(m.group(1))
        if m := re.search(r"AZIMUTH\s+=\s*(\w+)", block):
            out["azimuth"] = m.group(1).lower()
        if m := re.search(r"DIFFRACTION LIMITED MTF =\s*(" + NUM + ")", block):
            out["diffraction_limit"] = float(m.group(1))

    header = re.search(r"TYPE\s+CHANGE\s+MANUFACTURING ERRORS\s*(.*)", block)
    compensators = re.findall(r"[A-Z]{2,4}\s+S[\dI][\d.I]*", header.group(1)) if header else []
    out["compensators"] = compensators
    rows = []
    for line in block.splitlines():
        m = ROW.match(line)
        if not m:
            continue
        moves = [float(v) for v in m.group(6).split()]
        rows.append({
            "tolerance": _ordered(re.sub(r"\s+", " ", m.group(1).strip())),
            "value": float(m.group(2)),
            "variable": m.group(3) == "v",
            "change_plus": float(m.group(4)),
            "change_minus": float(m.group(5)),
            "compensator_moves": dict(zip(compensators, moves)),
        })
    out["tolerances_listed"] = len(rows)
    out["sensitivities"] = rows
    if m := re.search(r"PROBABLE CHANGE IN (?:RMS|MTF)\s+(" + NUM + ")", block):
        out["probable_change"] = float(m.group(1))
    if m := re.search(r"PROBABLE CHANGE OF COMPENSATORS \(\+/-\)\s+((?:" + NUM + r"\s*)+)", block):
        out["compensator_range"] = dict(zip(compensators, [float(v) for v in m.group(1).split()]))
    cumulative = {}
    for line in block.splitlines():
        if m := CUMULATIVE.match(line):
            cumulative[m.group(1) + "%"] = float(m.group(2))
    out["cumulative"] = cumulative
    # Printed beside the cumulative table, so other text sits between the words.
    if m := re.search(r"97\.7 percent.*?probable change in (?:RMS|MTF) is\s+(" + NUM + ")", block, re.S):
        out["extreme_97_7"] = float(m.group(1))
    return out


def parse_listing(listing: str) -> dict[str, Any]:
    fields = []
    positions = [int(p) for p in re.findall(r"POSITION\s+(\d+)\s*\n\s*\n?\s*" + BLOCK, listing)]
    for i, block in enumerate(_blocks(listing)):
        fields.append(_field_block(block, positions[i] if i < len(positions) else 1))
    summary = []
    if "P E R F O R M A N C E" in listing:
        tail = listing.split("P E R F O R M A N C E", 1)[1]
        # RMS rows: field, weight, design, design+tol, compensators. MTF rows add
        # frequency and azimuth (TAN, RAD or degrees) before the weight. Decide
        # from the header, not per row: a numeric azimuth would otherwise be
        # indistinguishable from a weight followed by a design value.
        mtf = bool(re.search(r"RELATIVE\s+FREQ", tail))
        extra = rf"{NUM}\s+(?:TAN|RAD|{NUM})\s+" if mtf else ""
        for m in re.finditer(rf"^\s+({NUM}),\s*({NUM})\s+{extra}({NUM})\s+({NUM})\s+({NUM})"
                             rf"((?:\s+{NUM})*)\s*$", tail, re.M):
            summary.append({"field_relative": [float(m.group(1)), float(m.group(2))], "weight": float(m.group(3)),
                            "design": float(m.group(4)), "design_plus_tolerances": float(m.group(5))})
    return {"fields": fields, "summary": summary}


def _report(parsed: dict, top: int) -> dict[str, Any]:
    fields = parsed["fields"]
    if not fields:
        return {"ok": False, "error_detail": "No sensitivity tables found in the TOR listing."}
    criterion = fields[0]["criterion"]
    by_field = []
    for i, f in enumerate(fields):
        rows = sorted(f["sensitivities"], key=lambda r: -max(abs(r["change_plus"]), abs(r["change_minus"])))
        entry = {k: f.get(k) for k in ("zoom", "field_relative", "field_value", "field_units", "nominal",
                                         "probable_change", "cumulative", "extreme_97_7", "compensator_range",
                                         "frequency", "azimuth", "diffraction_limit") if f.get(k) is not None}
        if i < len(parsed["summary"]):
            entry["with_tolerances_97_7"] = parsed["summary"][i]["design_plus_tolerances"]
        entry["top_sensitivities"] = rows[:top]
        entry["tolerances_listed"] = f["tolerances_listed"]
        by_field.append(entry)
    sign = 1.0 if criterion == "rms" else -1.0  # RMS grows when worse, MTF falls

    def as_built(e: dict) -> float:
        value = e.get("with_tolerances_97_7")
        if value is None:
            value = (e.get("nominal") or 0.0) + (e.get("probable_change") or 0.0)
        return sign * value

    def summary(e: dict) -> dict:
        return {"field_relative": e.get("field_relative"), "zoom": e.get("zoom"),
                "probable_change": e.get("probable_change"), "with_tolerances_97_7": e.get("with_tolerances_97_7")}

    # Worst field: the poorest performance with tolerances (what a threshold is checked
    # against); the largest change can be a field with margin to spare.
    worst = max(by_field, key=as_built)
    largest = max(by_field, key=lambda e: sign * (e.get("probable_change") or 0.0))
    return {
        "criterion": criterion,
        "units": "waves RMS" if criterion == "rms" else "MTF modulation",
        "compensators": fields[0]["compensators"],
        "fields": by_field,
        "worst_field": summary(worst),
        "largest_change_field": summary(largest),
        "note": "Probable change is the 97.7% value assuming a Gaussian distribution of the performance; "
                "with_tolerances_97_7 is the design value plus that change (CODE V's PERFORMANCE SUMMARY). "
                "Changes are for plus and minus errors of the listed size; compensator moves are in lens units "
                "or radians. variable: inverse mode may resize the tolerance (the 'v' in CODE V's listing). "
                "worst_field has the poorest value with tolerances; largest_change_field the largest change.",
    }


def _split_name(name: str) -> dict[str, Any] | None:
    """'RLY S8..7 R' -> type, surfaces (in order) and qualifiers, as set_tolerances takes them."""
    m = re.match(r"^([A-Z]{2,4})\s+S(\d+|I)(?:\.\.(\d+|I))?\s*(.*)$", name)
    if not m or "I" in (m.group(2), m.group(3)):
        return None
    first, end = int(m.group(2)), int(m.group(3)) if m.group(3) else None
    if end is not None and end < first:
        first, end = end, first
    out: dict[str, Any] = {"type": m.group(1), "surface": first}
    if end is not None and end != first:
        out["end_surface"] = end
    if m.group(4).strip():
        out["qualifiers"] = " ".join(m.group(4).split())
    return out


def budget(parsed: dict, lens_rows: list[dict], target: float) -> list[dict]:
    """Every tolerance inverse mode sized, with the lens's value and whether a limit clipped it.

    Inverse mode sizes each variable tolerance so that it alone changes
    performance by the target, then clips the size to the tolerance type's
    limits. A worst change far from the target therefore means the size sits
    at a limit: below it (too sensitive, at the minimum) or above it
    (insensitive, at the maximum).
    """
    criterion = parsed["fields"][0]["criterion"] if parsed["fields"] else "rms"
    sign = 1.0 if criterion == "rms" else -1.0
    rows: dict[str, dict[str, Any]] = {}
    for f in parsed["fields"]:
        for r in f["sensitivities"]:
            harm = max(sign * r["change_plus"], sign * r["change_minus"])
            entry = rows.setdefault(r["tolerance"], {"tolerance": r["tolerance"], "value": r["value"],
                                                     "variable": r["variable"], "worst_change": harm})
            entry["worst_change"] = max(entry["worst_change"], harm)
    by_name = {}
    for lr in lens_rows:
        key = (lr["type"], lr["surface"], lr.get("end_surface"), lr.get("qualifiers", ""))
        by_name[key] = lr["value"]
    out = []
    for name, entry in rows.items():
        spec = _split_name(name)
        row: dict[str, Any] = {"tolerance": name, "sized_value": entry["value"],
                               "worst_change": round(sign * entry["worst_change"], 6), "variable": entry["variable"]}
        if spec:
            key = (spec["type"], spec["surface"], spec.get("end_surface"), spec.get("qualifiers", ""))
            if key in by_name:
                row["lens_value"] = by_name[key]
            row["entry"] = {**spec, "value": entry["value"]}
        if entry["variable"]:
            if entry["worst_change"] > 1.5 * target:
                row["limited"] = "at its minimum: the change exceeds the target even at the smallest size allowed"
            elif entry["worst_change"] < 0.5 * target:
                row["limited"] = "at its maximum: insensitive, the change stays below the target"
        out.append(row)
    out.sort(key=lambda r: -abs(r["worst_change"]))
    return out


MODES = {"sensitivity": "SNS", "inverse": "INV"}


def build_command(criterion: str, frequency: float | None, azimuth: str, mode: str = "sensitivity",
                  degradation: float | None = None) -> str:
    if mode not in MODES:
        raise ValueError("mode must be 'sensitivity' or 'inverse'.")
    head = ["TOR", MODES[mode]]
    if degradation is not None:
        if mode != "inverse":
            raise ValueError("degradation applies only to mode 'inverse'.")
        if not float(degradation) > 0:
            raise ValueError("degradation must be positive (an RMS increase or an MTF drop).")
        head[1] = f"INV {float(degradation):.12g}"
    if criterion == "rms":
        return "; ".join(head + ["GO"])
    if criterion != "mtf":
        raise ValueError("criterion must be 'rms' or 'mtf'.")
    if frequency is None or not float(frequency) > 0:
        raise ValueError("MTF tolerancing needs a positive frequency (cycles/mm).")
    if azimuth not in ("tan", "rad"):
        raise ValueError("azimuth must be 'tan' or 'rad'.")
    return "; ".join(head + [f"FRE {float(frequency):.12g}", f"AZI {azimuth.upper()}", "GO"])


def _backup_path(engine: CodeVEngine) -> Path:
    folder = Path(engine.start_dir) / "tolerancing"
    folder.mkdir(parents=True, exist_ok=True)
    return snapshots.work_copy(folder, "before-tor")


def run(engine: CodeVEngine, criterion: str, frequency: float | None, azimuth: str, top: int,
        wait_s: float, mode: str = "sensitivity", degradation: float | None = None) -> dict:
    command = build_command(criterion, frequency, azimuth, mode, degradation)
    top = max(1, min(int(top), 50))
    backup = _backup_path(engine)

    def prepare(ops: Ops) -> dict:
        state = {"tolerances": int(ops.eva("(NUM TOL)")), "compensators": int(ops.eva("(NUM CMP)")),
                 "last": int(ops.cv.SurfaceCount) - 1, "backup": None}
        # Inverse mode rewrites the lens's variable tolerances with the values
        # it generates; keep a copy so they can be put back.
        if mode == "inverse" and state["tolerances"]:
            r = ops.cmd(f'sav "{backup}"')
            if r["errors"] or not backup.is_file():
                return {"ok": False, "error_detail": "Could not save a copy of the lens before TOR.",
                        "codev_errors": r["errors"]}
            state["backup"] = str(backup)
            state["fingerprint"] = snapshots.fingerprint(ops)
        # TOR generates its default set itself only the first time in a session;
        # after that a lens without tolerances gets a broken set. So generate
        # the same defaults explicitly (with the focus compensator TOR would add)
        # and remove them afterwards.
        if state["tolerances"] == 0:
            r = ops.cmd(f"DEF TOL S1..{state['last'] - 1}")
            state["generated"] = int(ops.eva("(NUM TOL)"))
            if r["errors"] or not state["generated"]:
                return {"ok": False, "error_detail": "Could not generate default tolerances for TOR.",
                        "codev_errors": r["errors"]}
            if state["compensators"] == 0:
                ops.cmd(f"CMP DLZ S{state['last']}")
        if mode == "inverse":
            # The values before TOR resizes them, for the budget.
            state["lens_tolerances"] = toldata.parse_tli(ops.cmd("TLI SA FUL ALL")["output"], state["last"])["tolerances"]
        return state

    before = engine.with_ops(prepare)
    if not before.get("ok", True) or "tolerances" not in before:
        return before
    started = engine.async_start(command)
    if not started.get("started"):
        return started
    session = engine.session_id
    errors, warnings = list(started.get("errors", [])), list(started.get("warnings", []))
    deadline = time.time() + max(0.0, min(float(wait_s), 600.0))
    while time.time() < deadline:
        poll = engine.async_poll(1000)
        errors += poll.get("errors", [])
        warnings += poll.get("warnings", [])
        if engine.session_lost(session):  # nothing to collect, and nothing to clean up in a new session
            detail = poll.get("error_detail") or poll.get("exception") or "the CODE V session ended."
            kept = f" The lens from before TOR is in {before['backup']} (open_lens)." if before["backup"] else ""
            return {**poll, "ok": False, "command": command, "errors": errors, "warnings": warnings,
                    "error_detail": f"TOR did not finish: {detail}{kept}"}
        if not poll.get("executing") and not poll.get("not_run"):  # not_run: other calls kept CODE V busy
            break
    else:
        return {"executing": True, "command": command,
                "hint": "TOR is still running. Call poll_long_command, or stop_long_command to halt it. Tolerances "
                        "TOR generated or resized stay in the lens; check with list_tolerances."}

    def finish(ops: Ops) -> dict:
        # The full listing: command output returned elsewhere is clipped for size.
        out = {"listing": engine.command_output()}
        last = before["last"]
        if before["tolerances"] == 0:
            out["tolerances_used"] = (f"CODE V's default set ({before['generated']} tolerances), generated for this "
                                      "run and removed after")
            ops.cmd(f"DEL TOL S0..{last} ALL")
        else:
            out["tolerances_used"] = f"the lens's own {before['tolerances']} tolerances"
        if before["compensators"] == 0 and int(ops.eva("(NUM CMP)")) > 0:
            ops.cmd(f"DEL CMP S0..{last}")
            out["compensators_used"] = f"focus (DLZ S{last}), added for this run and removed after"
        if before["backup"]:
            r = ops.cmd(f'res "{before["backup"]}"')
            diffs = snapshots._differences(before["fingerprint"], snapshots.fingerprint(ops))
            if r["errors"] or diffs:
                out["restore_problem"] = {"errors": r["errors"], "differences": diffs[:10],
                                          "backup": before["backup"]}
            else:
                Path(before["backup"]).unlink(missing_ok=True)
        out["lens_tolerances_after"] = int(ops.eva("(NUM TOL)"))
        return out

    done = engine.with_ops(finish)
    if "listing" not in done:
        kept = f" A copy of the lens from before TOR is in {before['backup']}." if before["backup"] else ""
        return {**done, "ok": False, "command": command, "errors": errors + done.get("errors", []),
                "warnings": warnings + done.get("warnings", []),
                "error_detail": "TOR's result could not be collected, and tolerances it generated or resized may still "
                f"be in the lens (list_tolerances): {done.get('error_detail') or done.get('exception')}{kept}"}
    listing = done.pop("listing")
    errors += done.get("errors", [])
    warnings += done.get("warnings", [])
    parsed = parse_listing(listing)
    report = _report(parsed, top)
    report.update(command=command, mode=mode, errors=errors + report.get("errors", []), warnings=warnings,
                  **{k: done[k] for k in ("tolerances_used", "compensators_used", "restore_problem") if k in done})
    if mode == "inverse" and parsed["fields"]:
        report["budget"] = budget(parsed, before.get("lens_tolerances", []), degradation or 0.01)
        report["note"] = INVERSE_NOTE + " " + report.get("note", "")
    report.setdefault("ok", True)
    if errors or "restore_problem" in done:
        report["ok"] = False
    if not report.get("ok", True) and "error_detail" in report:
        report["listing_tail"] = listing[-1500:]
    return report


INVERSE_NOTE = ("Inverse mode: TOR sized each variable tolerance so that it alone degrades performance by the "
                "target (default 0.01), within its limits; the values listed are those sizes, not the lens's "
                "own tolerances, which are left as they were. budget lists every tolerance with its sized "
                "value, the lens's value, its worst change over the fields, and `limited` where a size sits at "
                "the type's minimum or maximum; each `entry` can be passed to set_tolerances as it is.")


__all__ = ["parse_listing", "build_command", "run"]
