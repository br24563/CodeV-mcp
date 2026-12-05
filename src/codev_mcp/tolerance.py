"""Tolerance analysis with CODE V's TOR (wavefront differential tolerancing).

TOR's results exist only in its listing, so this module parses it. Per field
and zoom position TOR prints an INVERSE SENSITIVITY block: the nominal
performance (RMS wavefront or MTF), one row per tolerance with the change in
performance for plus and minus errors and the compensator moves, the
probable change, and a cumulative-probability table. A closing PERFORMANCE
SUMMARY gives each field's design value and its value with tolerances.

By default TOR uses its built-in tolerance budget and compensates with the
back focus; tolerances or compensators defined in the lens are used instead
when present.
"""

from __future__ import annotations

import re
import time
from typing import Any

from codev_mcp.engine import CodeVEngine, Ops

NUM = r"-?\d+\.\d*(?:[eE][-+]?\d+)?"
ROW = re.compile(rf"^\s+([A-Z]{{2,4}}(?:\s+[A-Z]{{1,3}}\d*)?\s+S[\dI][\d.I]*(?:\s+[A-Z0-9']+)?)\s+({NUM})([a-z]?)\s+({NUM})\s+({NUM})((?:\s+{NUM})*)\s*$")
CUMULATIVE = re.compile(rf"^\s*(\d+\.\d)\s+PCT\.\s+({NUM})")


def _blocks(listing: str) -> list[str]:
    parts = re.split(r"I N V E R S E\s+S E N S I T I V I T Y", listing)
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
            "tolerance": re.sub(r"\s+", " ", m.group(1).strip()),
            "value": float(m.group(2)),
            "default": m.group(3) == "v",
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
    positions = [int(p) for p in re.findall(r"POSITION\s+(\d+)\s*\n\s*\n?\s*I N V E R S E", listing)]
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
    # Worst field: largest degradation (RMS grows, MTF falls).
    def harm(e: dict) -> float:
        p = e.get("probable_change") or 0.0
        return p if criterion == "rms" else -p
    worst = max(by_field, key=harm)
    return {
        "criterion": criterion,
        "units": "waves RMS" if criterion == "rms" else "MTF modulation",
        "compensators": fields[0]["compensators"],
        "fields": by_field,
        "worst_field": {"field_relative": worst.get("field_relative"), "zoom": worst.get("zoom"),
                        "probable_change": worst.get("probable_change"),
                        "with_tolerances_97_7": worst.get("with_tolerances_97_7")},
        "note": "Probable change is the 97.7% value assuming a Gaussian distribution of the performance; "
                "with_tolerances_97_7 is the design value plus that change (CODE V's PERFORMANCE SUMMARY). "
                "Tolerance values marked default come from TOR's built-in budget. Changes are for plus and "
                "minus errors of the listed size; compensator moves are in lens units or radians.",
    }


def build_command(criterion: str, frequency: float | None, azimuth: str) -> str:
    if criterion == "rms":
        return "TOR; GO"
    if criterion != "mtf":
        raise ValueError("criterion must be 'rms' or 'mtf'.")
    if frequency is None or not float(frequency) > 0:
        raise ValueError("MTF tolerancing needs a positive frequency (cycles/mm).")
    if azimuth not in ("tan", "rad"):
        raise ValueError("azimuth must be 'tan' or 'rad'.")
    return f"TOR; FRE {float(frequency):.12g}; AZI {azimuth.upper()}; GO"


def run(engine: CodeVEngine, criterion: str, frequency: float | None, azimuth: str, top: int,
        wait_s: float) -> dict:
    command = build_command(criterion, frequency, azimuth)
    top = max(1, min(int(top), 50))
    started = engine.async_start(command)
    if not started.get("started"):
        return started
    errors, warnings = list(started.get("errors", [])), list(started.get("warnings", []))
    deadline = time.time() + max(0.0, min(float(wait_s), 600.0))
    while time.time() < deadline:
        poll = engine.async_poll(1000)
        errors += poll.get("errors", [])
        warnings += poll.get("warnings", [])
        if not poll.get("executing"):
            break
    else:
        return {"executing": True, "command": command,
                "hint": "TOR is still running. Call poll_long_command, or stop_long_command to halt it."}

    def read(ops: Ops) -> dict:
        # The full listing: command output returned elsewhere is clipped for size.
        return {"listing": str(ops.cv.CommandOutput or "")}

    listing = engine.with_ops(read)["listing"]
    report = _report(parse_listing(listing), top)
    report.update(command=command, errors=errors + report.get("errors", []), warnings=warnings)
    report.setdefault("ok", True)
    if errors:
        report["ok"] = False
    if not report.get("ok", True) and "error_detail" in report:
        report["listing_tail"] = listing[-1500:]
    return report


__all__ = ["parse_listing", "build_command", "run"]
