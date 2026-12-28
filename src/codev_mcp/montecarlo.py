"""Monte Carlo tolerancing with CODE V's TOLMONTE macro, for yield.

TOLMONTE reads a saved .len file, perturbs it by all its tolerances at once
for each trial, compensates with AUT (the TOLCOMP macro) on whatever the lens
has as variables, and evaluates a metric per zoom and field. So the run is
prepared on a copy: every variable is frozen, the requested compensators are
made variables, and that copy is saved. Afterwards the session is put back to
the lens as it was.

The nominal is TOLMONTE's own: the lens after TOLCOMP has refocused it, as it
refocuses each trial. TOLCOMP is a plain AUT, so it minimizes AUT's default error
function and not the metric, and the nominal can be far from the session's lens,
which is what TOR starts from. The session's own value is therefore evaluated
too, with the same metric macro, and reported beside it.

Trial values come from the ``.dat`` file TOLMONTE writes beside the lens (one
line per trial and zoom, one column per field); the nominal values and the
cumulative table of changes come from the listing.
"""

from __future__ import annotations

import math
import re
import time
from pathlib import Path
from typing import Any

from codev_mcp import edits, snapshots
from codev_mcp.engine import CodeVEngine, Ops

NUM = r"-?\d+\.\d*(?:[eE][-+]?\d+)?"
METRICS = {
    "spot": ("tolspot", "geometric RMS spot diameter, lens units"),
    "mtf": ("tolmtf", "MTF modulation"),
    "strehl": ("tolstrehl", "Strehl ratio (from the PSF)"),
    "encircled_energy": ("tolenc", "diameter enclosing the given energy, lens units"),
}
# Output options, one Y/N each: tolerance summary, plot, plot per zoom, per-trial
# listing, write trial sequences, reference rays, accumulate, compensate the
# nominal first, uniform 2D decenters. Trial values are read from the .dat file.
OPTIONS = "NNNNNNNYN"
# Every variable: aspheric, grating and per-zoom ones too, which CCY, THC and GLC SA leave free
# for TOLCOMP to vary in each trial (and GLC SA is an error on a mirror). Solves are kept.
FREEZE = "FRZ SA"
CODES = edits.PARAMETER_CODES
# What TOLMONTE declares for its metric macros, which leave their results in ^imagqual.
METRIC_GLOBALS = ("gbl num ^imagqual(99,50)", "gbl num ^zposition(99)", "gbl num ^error", "gbl num ^degradation",
                  "gbl str ^description", "gbl str ^format")
_pending: dict[int, dict[str, Any]] = {}


def metric_call(metric: str, frequency: float | None, azimuth: str, percent: float | None) -> tuple[str, str]:
    """The metric's macro in cv_macro:, and its parameters."""
    if metric not in METRICS:
        raise ValueError(f"metric must be one of {', '.join(METRICS)}.")
    params = ""
    if metric == "mtf":
        if frequency is None or not float(frequency) > 0:
            raise ValueError("The MTF metric needs a positive frequency (cycles/mm).")
        if azimuth not in ("tan", "rad"):
            raise ValueError("azimuth must be 'tan' or 'rad'.")
        # MTF_1FLD azimuth in degrees: 90 tangential, 0 radial; 64 rays across the pupil.
        params = f" {float(frequency):.12g} {90 if azimuth == 'tan' else 0} 64"
    elif metric == "encircled_energy":
        p = 80.0 if percent is None else float(percent)
        if not 0 < p < 100:
            raise ValueError("percent must be between 0 and 100.")
        params = f" {p:.12g}"
    return METRICS[metric][0], params


def build_command(lens: str, metric: str, trials: int, frequency: float | None, azimuth: str,
                  percent: float | None) -> str:
    macro, params = metric_call(metric, frequency, azimuth, percent)
    if not 1 <= int(trials) <= 10000:
        raise ValueError("trials must be 1 to 10000.")
    return f'in cv_macro:tolmonte "{lens}" {macro} tolcomp {int(trials)} {OPTIONS}{params}'


def session_nominal(ops: Ops, macro: str, params: str) -> tuple[dict[tuple[int, int], float], str | None]:
    """The metric per (zoom, field) on the lens as it is, and why there is none if it failed.

    Runs the macro TOLMONTE evaluates its nominal and its trials with, so the
    values differ from TOLMONTE's nominal only by the refocus.
    """
    def evaluate() -> dict[tuple[int, int], float]:
        zooms = range(1, int(ops.cv.ZoomCount) + 1)
        active = [z for z in zooms if float(ops.eva(f"(POS Z{z})")) == 1.0]
        setup = [*METRIC_GLOBALS, *(f"^zposition({z}) == {1 if z in active else 0}" for z in zooms), "^error == 0"]
        for text in (*setup, f"in cv_macro:{macro}{params}"):
            if errors := ops.cmd(text)["errors"]:
                raise RuntimeError("; ".join(errors))
        if float(ops.eva("^error")) != 0.0:
            raise RuntimeError("the metric failed on the lens as it is")
        return {(z, f): float(f"{float(ops.eva(f'^imagqual({z},{f})')):.6g}")
                for z in active for f in range(1, int(ops.cv.FieldCount) + 1)}

    # Its warnings (the PSF grid's edge) are dropped, as TOLMONTE drops them for its own nominal.
    values, errors, _ = ops.soft(evaluate)
    if values is None or errors:
        return {}, "; ".join(dict.fromkeys(errors)) or "no value"
    return values, None


def parse_listing(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {"compensators": [], "cumulative": []}
    if m := re.search(r"AUTO variables used for compensation\s*\n((?:[ \t]*\d+[ \t]+[A-Z].*\n)+)", text):
        out["compensators"] = [" ".join(x.split()[1:]) for x in m.group(1).strip().splitlines()]
    if "CUMULATIVE PROBABILITY" in text:
        tail = text.split("CUMULATIVE PROBABILITY", 1)[1]
        has_zoom = bool(re.search(r"^\s*Zoom\s+Field\s+50", tail, re.M))
        zoom = 1
        for line in tail.splitlines():
            if "TOLERANCE SUMMARY" in line or "Data for plotting" in line:
                break
            m = re.match(rf"^\s+(\d+)(?:\s+(\d+))?\s+({NUM})\s+({NUM})\s+({NUM})\s+({NUM})\s*$", line)
            if not m:
                continue
            if m.group(2):
                zoom, field = int(m.group(1)), int(m.group(2))
            else:
                field = int(m.group(1))
                zoom = zoom if has_zoom else 1
            out["cumulative"].append({"zoom": zoom, "field": field, "change": dict(zip(
                ("50.0%", "84.1%", "97.7%", "99.9%"), (float(m.group(i)) for i in range(3, 7))))})
    if m := re.search(r"Monte-Carlo analysis - (\d+) trials", text):
        out["trials_reported"] = int(m.group(1))
    return out


def parse_dat(text: str) -> dict[str, Any]:
    """TOLMONTE's plot data: header, per-zoom summary lines, then trials x zooms lines."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = lines[0].split("\t")
    zooms = int(lines[1].split("\t")[0])
    fields = int(lines[2].split("\t")[0])
    summaries = [[float(v) for v in ln.split()] for ln in lines[3:3 + zooms]]
    rows = [[float(v) for v in ln.split()] for ln in lines[3 + zooms:]]
    trials = len(rows) // zooms
    values = {(z + 1, f + 1): [rows[t * zooms + z][f] for t in range(trials)]
              for z in range(zooms) for f in range(fields)}
    nominal = {(z + 1, f + 1): summaries[z][3 * f] for z in range(zooms) for f in range(fields)}
    return {"description": head[0].strip(), "degradation": int(float(head[2])), "zooms": zooms, "fields": fields,
            "trials": trials, "values": values, "nominal": nominal}


def _quantile(sorted_values: list[float], q: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def summarize(dat: dict, listing: dict, threshold: float | None,
              session: dict[tuple[int, int], float] | None = None) -> dict[str, Any]:
    worse_up = dat["degradation"] >= 0  # +1: a larger value is worse (spot); -1: smaller is worse (MTF)
    cumulative = {(c["zoom"], c["field"]): c["change"] for c in listing.get("cumulative", [])}
    per_field = []
    passes_all = [True] * dat["trials"]
    for key, vals in dat["values"].items():
        s = sorted(vals)
        n = len(s)
        mean = sum(s) / n
        std = math.sqrt(sum((v - mean) ** 2 for v in s) / (n - 1)) if n > 1 else 0.0
        # "p% of builds are at least this good": an upper quantile when larger is worse.
        good = {f"{p}%": round(_quantile(s, p / 100 if worse_up else 1 - p / 100), 6) for p in (50, 84.1, 97.7)}
        entry: dict[str, Any] = {"zoom": key[0], "field": key[1], "nominal": dat["nominal"][key],
                                 "mean": round(mean, 6), "std": round(std, 6), "best": s[0] if worse_up else s[-1],
                                 "worst": s[-1] if worse_up else s[0], "builds_at_least_this_good": good}
        if session and key in session:
            entry = {"zoom": key[0], "field": key[1], "session_nominal": session[key], **entry}
        if key in cumulative:
            entry["codev_change_cumulative"] = cumulative[key]
        if threshold is not None:
            ok = [(v <= threshold) if worse_up else (v >= threshold) for v in vals]
            entry["yield"] = round(sum(ok) / n, 4)
            passes_all = [a and b for a, b in zip(passes_all, ok)]
        per_field.append(entry)
    out: dict[str, Any] = {"trials": dat["trials"], "metric_description": dat["description"],
                           "larger_is_worse": worse_up, "fields": per_field}
    if threshold is not None:
        out["threshold"] = threshold
        out["yield_all_fields"] = round(sum(passes_all) / dat["trials"], 4) if dat["trials"] else None
        worst = min(per_field, key=lambda e: e["yield"])
        out["lowest_yield_field"] = {"zoom": worst["zoom"], "field": worst["field"], "yield": worst["yield"]}
    return out


def _folder(engine: CodeVEngine) -> Path:
    folder = Path(engine.start_dir) / "tolerancing"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _paths(engine: CodeVEngine) -> dict[str, Path]:
    folder = _folder(engine)
    lens = snapshots.work_copy(folder, "monte-carlo")
    return {"before": snapshots.work_copy(folder, "before-monte-carlo"), "lens": lens, "dat": lens.with_suffix(".dat")}


def _put_back(ops: Ops, paths: dict[str, Path], fingerprint: dict) -> dict[str, Any] | None:
    """Restore the session's lens from the copy; what went wrong, or None."""
    return snapshots.put_back(ops, paths["before"], fingerprint)


def _clean(paths: dict[str, Path], keep_copy: bool) -> None:
    """Delete a run's files; the copy of the session's lens is kept when it could not be put back."""
    for key, path in paths.items():
        if key != "before" or not keep_copy:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def start(engine: CodeVEngine, trials: int, metric: str, frequency: float | None, azimuth: str,
          percent: float | None, compensators: list[dict] | None, threshold: float | None,
          wait_s: float) -> dict:
    if id(engine) in _pending:
        return {"ok": False, "error_detail": "A Monte Carlo run is already in progress; call get_monte_carlo_result."}
    paths = _paths(engine)
    command = build_command(str(paths["lens"]), metric, trials, frequency, azimuth, percent)
    macro, params = metric_call(metric, frequency, azimuth, percent)

    def prepare(ops: Ops) -> dict:
        tolerances = int(ops.eva("(NUM TOL)"))
        if tolerances == 0:
            return {"ok": False, "error_detail": "The lens has no tolerances. Add them with set_tolerances "
                    "(defaults generates CODE V's standard set) first."}
        last = int(ops.cv.SurfaceCount) - 1
        comps = compensators if compensators is not None else [{"surface": last - 1, "parameter": "thickness"}]
        for c in comps:
            if not (isinstance(c.get("surface"), int) and 0 <= c["surface"] < last and c.get("parameter") in CODES):
                return {"ok": False, "error_detail": f"Compensator {c} needs a surface 0..{last - 1} and a "
                        "parameter: radius, thickness or glass."}
        paths["dat"].unlink(missing_ok=True)
        fingerprint = snapshots.fingerprint(ops)
        r = ops.cmd(f'sav "{paths["before"]}"')
        if r["errors"] or not paths["before"].is_file():
            return {"ok": False, "error_detail": "Could not save a copy of the lens.", "codev_errors": r["errors"]}
        try:
            nominal, nominal_problem = session_nominal(ops, macro, params)
            # Freeze everything, then vary only the compensators. Solves are kept,
            # except on a compensator (varying a solved value replaces the solve).
            setup_warnings = []
            for text in [FREEZE] + [f"{CODES[c['parameter']]} S{c['surface']} 0" for c in comps]:
                r = ops.cmd(text)
                if r["errors"]:
                    return refuse(ops, fingerprint, f"CODE V rejected {text}: {'; '.join(r['errors'])}")
                if text != FREEZE:
                    setup_warnings += r["warnings"]
            ops.eva("(NUM S)")  # CODE V can hold a command's last error until the next request; raises if it did
            # Informational only: what TOLMONTE will see as variables, and the solves it keeps.
            listed, _, _ = ops.soft(lambda: edits.list_variables_in(ops, engine.start_dir))
            r = ops.cmd(f'sav "{paths["lens"]}"')
            if r["errors"] or not paths["lens"].is_file():
                return refuse(ops, fingerprint, "Could not save the prepared lens. " + "; ".join(r["errors"]))
        except Exception as exc:  # the lens is already changed, so never leave without putting it back
            return refuse(ops, fingerprint, f"Could not prepare the lens: {exc}")
        return {"tolerances": tolerances, "variables": (listed or {}).get("variables", []),
                "solves": listed["solves"] if listed else None, "fingerprint": fingerprint,
                "nominal": nominal, "nominal_problem": nominal_problem,
                "setup_notes": [w.split("\n")[0].strip() for w in setup_warnings]}

    def refuse(ops: Ops, fingerprint: dict, why: str) -> dict:
        why = why.rstrip(". ")
        problem = _put_back(ops, paths, fingerprint)
        _clean(paths, keep_copy=problem is not None)
        out: dict[str, Any] = {"ok": False, "error_detail": f"{why}. Monte Carlo was not started; the lens was put back "
                               "as it was."}
        if problem:
            out.update(restore_problem=problem, error_detail=f"{why}. Monte Carlo was not started, and the lens could "
                       f"not be put back; a copy is in {problem['copy']}.")
        return out

    prep = engine.with_ops(prepare)
    if "fingerprint" not in prep:
        return prep
    if not prep["ok"]:
        return engine.with_ops(lambda ops: refuse(ops, prep["fingerprint"], "; ".join(prep["errors"])))
    started = engine.async_start(command)
    if not started.get("started"):
        why = started.get("note") or started.get("error_detail") or started.get("exception") or "TOLMONTE did not start"
        return engine.with_ops(lambda ops: refuse(ops, prep["fingerprint"], why.rstrip(".")))
    _pending[id(engine)] = {
        "paths": paths, "command": command, "metric": metric, "threshold": threshold, "trials": trials,
        "fingerprint": prep["fingerprint"], "compensators_requested": prep["variables"],
        "tolerances": prep["tolerances"], "setup_notes": prep["setup_notes"], "started": time.time(),
        "solves": prep["solves"], "nominal": prep["nominal"], "nominal_problem": prep["nominal_problem"],
        "errors": list(started.get("errors", [])), "warnings": list(started.get("warnings", [])),
        "measured_at": ({"frequency": frequency, "azimuth": azimuth} if metric == "mtf" else
                        {"percent": 80.0 if percent is None else percent} if metric == "encircled_energy" else {}),
        "session": engine.session_id,
    }
    return result(engine, wait_s)


REFOCUS_NOTE = ("refocuses with AUT on the listed compensators, and evaluates the metric. TOLMONTE refocuses the nominal "
                "in the same way, and nominal is the metric after that; session_nominal is the metric on the session's "
                "lens as it is, where TOR and the analysis tools start. The two can differ a lot, either way: the "
                "refocus minimizes AUT's default error function (transverse ray aberrations), not the metric. "
                "codev_change_cumulative is relative to nominal. ")
UNCOMPENSATED_NOTE = ("and evaluates the metric. AUT has nothing to refocus, so nominal matches session_nominal, "
                      "the metric on the session's lens, to within CODE V's numerical noise. ")


def _solves_note(solves: list[dict] | None, compensated: bool) -> str | None:
    """What adjusts the trials besides compensators, or None if only they do. ``solves`` is None if they could not be read."""
    if solves is None:
        return (("Besides the compensators, any" if compensated else "No compensators. Any")
                + " solves of the lens, which could not be read, still act in every trial; a paraxial image "
                "solve (PIM) refocuses each one.")
    active = [s for s in solves if s["solve"] != "PIK"]  # a pickup copies another value
    if not active:
        return None if compensated else "No compensation: the trials were evaluated as perturbed."
    names = ", ".join(f"{s['solve']} on S{s['surface']} {s['parameter']}" for s in active)
    note = (f"The lens's solves still act in every trial, besides the compensators: {names}." if compensated
            else f"No compensators, but the lens's solves still act in every trial: {names}.")
    if any(s["solve"] == "PIM" for s in active):
        note += (" PIM is the paraxial image solve: it refocuses each trial to its paraxial image. For trials at a fixed "
                 "image distance, remove it first (run_command PIM No).")
    return note


def pending(engine: CodeVEngine) -> bool:
    """Whether a run has been started whose result, and the session's lens, are still to be collected."""
    return id(engine) in _pending


def result(engine: CodeVEngine, wait_s: float) -> dict:
    job = _pending.get(id(engine))
    if job is None:
        return {"ok": False, "error_detail": "No Monte Carlo run is in progress. Start one with monte_carlo."}
    deadline = time.time() + max(0.0, min(float(wait_s), 1800.0))
    while True:
        poll = engine.async_poll(1000)
        job["errors"] += poll.get("errors", [])
        job["warnings"] += poll.get("warnings", [])
        if not poll.get("executing") and not poll.get("not_run"):  # not_run: other calls kept CODE V busy
            break
        if time.time() >= deadline:
            return {"executing": True, "elapsed_s": round(time.time() - job["started"]),
                    "trials": job["trials"],
                    "hint": "Still running. Call get_monte_carlo_result again to wait; stop_long_command "
                            "halts it (then call get_monte_carlo_result to put the lens back)."}
    paths = job["paths"]
    lost = engine.session_lost(job["session"])  # the run died with its session

    def finish(ops: Ops) -> dict:
        out: dict[str, Any] = {"listing": engine.command_output()}
        if problem := _put_back(ops, paths, job["fingerprint"]):
            out["restore_problem"] = problem
        return out

    done = engine.with_ops(finish)
    if done.get("not_run"):
        return {**done, "hint": "Call get_monte_carlo_result again to collect the result and put the lens back."}
    _pending.pop(id(engine), None)
    if "listing" not in done:
        done["restore_problem"] = {"errors": [done.get("error_detail") or done.get("exception")], "differences": [],
                                   "copy": str(paths["before"])}
    listing_text = done.get("listing", "")
    listing = parse_listing(listing_text)
    errors = job["errors"] + done.get("errors", [])
    warnings = job["warnings"] + done.get("warnings", [])
    report: dict[str, Any] = {"metric": job["metric"], "units": METRICS[job["metric"]][1], **job["measured_at"],
                              "tolerances": job["tolerances"], "seconds": round(time.time() - job["started"], 1)}
    if paths["dat"].is_file():
        try:
            dat = parse_dat(paths["dat"].read_text(encoding="utf-8", errors="replace"))
            if dat["trials"]:
                report.update(summarize(dat, listing, job["threshold"], job["nominal"]))
            else:
                report["ok"] = False
                report["trials"] = 0
                report["error_detail"] = "The run ended before its first trial finished, so there are no figures."
        except (ValueError, IndexError) as exc:
            report["ok"] = False
            report["error_detail"] = f"Could not read TOLMONTE's data file: {exc}"
    else:
        report["ok"] = False
        report["error_detail"] = "TOLMONTE wrote no data file; it may have failed or been stopped."
    report["compensators"] = listing["compensators"]
    if note := _solves_note(job["solves"], bool(listing["compensators"])):
        report["compensators_note"] = note
    if job["setup_notes"]:
        report["setup_notes"] = job["setup_notes"]
    if job["nominal_problem"]:
        report["session_nominal_note"] = ("The metric could not be evaluated on the session's lens, so there is no "
                                          f"session_nominal: {job['nominal_problem']}")
    report["note"] = ("Each trial applies all tolerances at once with random values (truncated Gaussian), "
                      + (REFOCUS_NOTE if listing["compensators"] else UNCOMPENSATED_NOTE) +
                      "builds_at_least_this_good gives the value that 50/84.1/97.7% of trials meet or beat."
                      + ("" if "restore_problem" in done else " The session's lens is put back as it was."))
    report["errors"], report["warnings"] = errors, warnings
    if "restore_problem" in done:
        report["restore_problem"] = done["restore_problem"]
        report["ok"] = False
        report["error_detail"] = ("The session's lens could not be put back; restore the copy in "
                                  f"{done['restore_problem']['copy']} with open_lens.")
    elif lost:
        report["ok"] = False
        report["error_detail"] = "The CODE V session ended during the run, so any figures here are incomplete."
    _clean(paths, keep_copy="restore_problem" in done)
    report.setdefault("ok", not errors)
    if not report["ok"]:
        report["listing_tail"] = listing_text[-1500:]
    return report


__all__ = ["build_command", "parse_listing", "parse_dat", "summarize", "start", "result"]
