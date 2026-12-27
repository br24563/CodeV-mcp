"""Global search with CODE V's Global Synthesis (``GS`` in AUT), and its solutions kept as snapshots.

What CODE V 2025.03 does, measured:

- ``AUT; GS Yes; TIM <minutes>; ...; GO`` looks for other local minima of the same error function, with the same
  variables and constraints as a plain run, until the time is up.
- It writes each solution beside the lens as soon as it has it, named after the lens's file: ``s.len`` gives ``s1.len``,
  ``s2.len``, ... (``s0.len`` is the start). When it improves one, the earlier file becomes ``s1.1.len``. A lens opened
  from a library has no folder of its own, so the search starts from a copy saved in one.
- It does not act on a request to stop: StopCommand returns only when the time is up. Ending CODE V is the only way to
  stop early, and loses nothing, as every solution is a file by then.
- ``AUT; ...; CAN`` accepts or rejects the settings without running, and ``OUT`` sends the listing, with the error
  function of each solution, to a file.

So a search runs in a CODE V of its own beside the session (``CodeVEngine.beside``), with a second licence seat, in a
folder of its own: ``<starting directory>/searches/search-N``. A thread waits for the end. ``search.json`` there says what was
asked and how far it got, and with the files that is enough to collect the solutions later, by another server if need be.

Collecting opens the solutions, best first, in a CODE V beside the session, and makes the distinct ones snapshots.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from codev_mcp import edits, optimize, procs, snapshots
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.logs import LOGGER

POLL_S = 2.0
GRACE_S = 300.0  # beyond the time limit, and a tenth of it: CODE V finishes the solution it is working on
LONGEST = 10080  # minutes: a week
MOST = 50  # solutions kept
SAME_ERF = 0.01  # solutions whose error functions differ by less, relative, and whose
SAME_SHAPE = 0.02  # curvatures and thicknesses differ by less, relative to the length of the lens, are one
START = "s"  # the name of the lens file a search starts from; CODE V numbers its solutions after it
LICENCE = re.compile(r"licen[sc]e", re.IGNORECASE)
_NAME = re.compile(r"search-(\d+)")
_LABEL = re.compile(r"(search-\d+)-\d+")

_jobs: dict[int, "_Search"] = {}  # by engine: the last search this server started or collected


class _Refused(Exception):
    """The search was not started, and nothing is left of it."""


class _Interrupted(Exception):
    """CODE V went away while the solutions were being opened."""


# -- on disk ---------------------------------------------------------------------


def _folder(engine: CodeVEngine) -> Path:
    return Path(engine.start_dir) / "searches"


def _names(engine: CodeVEngine) -> list[str]:
    """The searches there are files of, oldest first."""
    found = [p.name for p in _folder(engine).glob("search-*") if _NAME.fullmatch(p.name) and (p / "search.json").is_file()]
    return sorted(found, key=lambda n: int(n[7:]))


def _last_number(engine: CodeVEngine) -> int:
    """The highest number ever used here, so that a label never comes to mean something else."""
    try:
        counted = int((_folder(engine) / "last-number").read_text())
    except (OSError, ValueError):
        counted = 0
    return max([counted, *(int(m.group(1)) for p in _folder(engine).glob("search-*") if (m := _NAME.fullmatch(p.name)))])


def _new_folder(engine: CodeVEngine) -> Path:
    number = _last_number(engine) + 1
    while True:
        folder = _folder(engine) / f"search-{number}"
        try:
            folder.mkdir(parents=True)  # another server may take the number first
            return folder
        except FileExistsError:
            number += 1


def _read(folder: Path) -> dict[str, Any]:
    for attempt in range(5):  # another program can hold a file open for a moment
        try:
            return json.loads((folder / "search.json").read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(0.1)
    return json.loads((folder / "search.json").read_text(encoding="utf-8"))


def _solution_files(folder: Path) -> dict[int, list[Path]]:
    """Each solution's files, the newest state first: a CODE V that was ended may have cut that one short."""
    found: dict[int, list[tuple[float, Path]]] = {}
    for path in folder.glob(f"{START}*.len"):
        if (m := re.fullmatch(rf"{START}(\d+)(?:\.(\d+))?\.len", path.name)) and int(m.group(1)):
            found.setdefault(int(m.group(1)), []).append((float(m.group(2) or "inf"), path))
    return {n: [p for _, p in sorted(states, reverse=True)] for n, states in sorted(found.items())}


def _listing(folder: Path) -> str:
    try:
        return (folder / "listing.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _table(listing: str) -> dict[int, float]:
    """The error function of each solution so far. A solution improved later has the last value."""
    return {int(n): float(v) for n, v in re.findall(r"^\s+(\d+)\s+(\d+\.\d+)\s+\d+\s*/\s*\d+\s+[\d.]+\s*$", listing, re.M)}


def _start_value(listing: str) -> float | None:
    return next(iter(optimize._history(listing)), None)


# -- starting --------------------------------------------------------------------


def zoom_note(constraints: list[dict], zooms: int) -> str | None:
    loose = [f"{c['quantity']} {c['qualifiers']}".strip() for c in constraints if optimize._at(c) is None]
    if zooms < 2 or not loose:
        return None
    return (f"The lens has {zooms} zoom positions, and CODE V holds {', '.join(loose)} at zoom position 1 only. A constraint for "
            "another position needs a qualifier of its own, e.g. 'Z2'.")


RELEASE = ("pass release_session: the session gives up its seat, and its lens comes back with the next call that needs it, once "
           "this is over.")
STOP = "save the session's lens with save_snapshot and free its seat with stop_session."


def seat_problem(r: dict, what: str, advice: str = RELEASE) -> str:
    """Why a CODE V beside the session did not start, and what can be done."""
    why = "; ".join(dict.fromkeys([*r.get("errors", []), r.get("error_detail") or r.get("exception") or ""])).strip("; ")
    return (f"{what} runs in a CODE V of its own beside the session, with a second licence seat, and it could not be started: "
            f"{why}. If only one seat is free, {advice}")


def start(engine: CodeVEngine, minutes: float, keep: int, release_session: bool, wait_s: float, **spec: Any) -> dict:
    running = _jobs.get(id(engine))
    if running and running.busy:
        return {"ok": False, "error_detail": f"{running.name} is still running. Look at it, or stop it, with "
                "get_global_search_result."}
    job: _Search | None = None
    folder: Path | None = None
    try:
        if not 0.1 <= float(minutes) <= LONGEST:
            raise _Refused(f"minutes must be 0.1 to {LONGEST} (a week).")
        if not 1 <= int(keep) <= MOST:
            raise _Refused(f"keep must be 1 to {MOST}.")
        weights = spec.get("zoom_weights")
        if weights is not None and (any(float(w) < 0 for w in weights) or not any(weights)):
            raise _Refused("zoom_weights must be 0 or more, and not all 0.")
        _command(spec, minutes)
        folder = _new_folder(engine)
        job = _Search(engine, folder)
        job.prepare(float(minutes), int(keep), release_session, spec)
    except (_Refused, ValueError) as exc:
        if job and job.beside:
            job.beside.end()
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        return {"ok": False, "error_detail": f"{exc} The search was not started."}
    (_folder(engine) / "last-number").write_text(str(_last_number(engine)))
    _jobs[id(engine)] = job
    job.run()
    return result(engine, job.name, False, wait_s)


def _command(spec: dict, minutes: float, weights: list[list[float]] | None = None) -> tuple[str, list[dict]]:
    return optimize.build_command(spec["constraints"], spec["thickness_limits"], spec["field_weights"], spec["error_function"],
                                  spec["cycles"], None, weights, minutes)


class _Search:
    """One search, from its folder. ``beside`` is the CODE V it uses at the moment."""

    def __init__(self, engine: CodeVEngine, folder: Path, record: dict[str, Any] | None = None) -> None:
        self.engine, self.folder, self.name = engine, folder, folder.name
        self.record = record or {}
        self.beside: CodeVEngine | None = None
        self.thread: threading.Thread | None = None
        self.stopping = threading.Event()
        self.abandoned = False  # the server is going: leave the rest to the next one

    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def save(self, **changes: Any) -> None:
        self.record.update(changes)
        half = self.folder / "search.tmp"
        half.write_text(json.dumps(self.record, indent=1), encoding="utf-8")
        half.replace(self.folder / "search.json")

    # -- before -----------------------------------------------------------------

    def prepare(self, minutes: float, keep: int, release_session: bool, spec: dict) -> None:
        """Bring a copy of the session's lens, with its variables, into a CODE V of its own, and check the settings there."""
        copy = self.folder / "session.len"

        def hand_over(ops: Ops) -> dict:
            if ops.cv.IsExecutingCommand:
                return {"ok": False, "error_detail": "A long command is running in the session."}
            fp = snapshots.fingerprint(ops)
            r = ops.cmd(f'sav "{copy}"')
            return {"fp": fp} if not r["errors"] and copy.is_file() else {
                "ok": False, "error_detail": "CODE V did not save a copy of the lens."}

        lens = _done(self.engine.with_ops(hand_over))["fp"]
        released = None
        if release_session:
            released = _done(self.engine.release())["snapshot"]
        self.beside = self.engine.beside("search", str(self.folder))
        started = self.beside.start()
        if not started["ok"]:
            raise _Refused(seat_problem(started, "A global search"))

        def open_copy(ops: Ops) -> dict:
            r = ops.cmd(f'res "{copy}"')
            if r["errors"] or (diffs := snapshots._differences(lens, snapshots.fingerprint(ops))):
                return {"ok": False, "error_detail": "The copy of the lens did not open as it was saved: "
                        + "; ".join(r["errors"] or diffs[:3])}
            return {}

        _done(self.beside.with_ops(open_copy))
        if spec["variables"]:
            _done(edits.set_variables(self.beside, spec["variables"], spec["release_solves"]))

        def ready(ops: Ops) -> dict:
            weights = optimize._weights(ops, spec["zoom_weights"], spec["field_weights"]) if spec["zoom_weights"] else None
            command, constraints = _command(spec, minutes, weights)
            listed = edits.list_variables_in(ops, self.beside.start_dir)
            varying = len(listed["variables"]) + len(listed["coupled"])
            if not varying:
                return {"ok": False, "error_detail": "Nothing is variable. Pass variables, or use set_variables first."}
            # A long run would go ahead without a constraint that CODE V does not accept, so find out first.
            if errors := ops.cmd(command.removesuffix("GO") + "CAN")["errors"] or ops.soft(lambda: ops.eva("(NUM S)"))[1]:
                return {"ok": False, "error_detail": f"CODE V does not accept the settings: {'; '.join(errors)}."}
            own = self.folder / f"{START}.len"
            for text in (f'sav "{own}"', f'out "{self.folder / "listing.txt"}"'):
                if errors := ops.cmd(text)["errors"]:
                    return {"ok": False, "error_detail": "; ".join(errors)}
            return {"command": command, "constraints": constraints, "variables": varying}

        about = _done(self.beside.with_ops(ready))
        me = os.getpid()
        notes = [n for n in (zoom_note(about["constraints"], lens["zooms"]),
                             None if (spec["thickness_limits"] or {}).get("min_edge") is not None else
                             "No min_edge was given in thickness_limits, so solutions may have elements that cannot be made.") if n]
        self.save(search=self.name, lens=lens["title"], command=about["command"], constraints=about["constraints"],
                  variable_count=about["variables"], minutes=minutes, keep=keep, notes=notes, state="searching",
                  started_at=time.strftime("%Y-%m-%d %H:%M:%S"), started=time.time(),
                  server={"pid": me, "created": procs.creation_time(me)},
                  **({"session_released": released} if release_session else {}))

    # -- meanwhile ----------------------------------------------------------------

    def run(self) -> None:
        self._go(self._search)

    def collect(self) -> None:
        self._go(self._collect)

    def _go(self, work: Any) -> None:
        def guarded() -> None:
            try:
                work()
            except _Interrupted as exc:
                if not self.abandoned:
                    self.save(state="not_collected", problem=str(exc))
            except Exception as exc:
                LOGGER.exception("%s failed", self.name)
                if not self.abandoned:
                    self.save(state="not_collected", problem=f"{type(exc).__name__}: {exc}")
            finally:
                if self.beside:
                    self.beside.end()
                    self.beside = None

        self.thread = threading.Thread(target=guarded, name=f"codev-{self.name}", daemon=True)
        self.thread.start()

    def _search(self) -> None:
        because, errors, over = self._wait_for_the_end()
        if self.abandoned:
            return
        self.save(ended=time.time(), ended_because=because, errors=errors, state="collecting")
        if over:
            self.beside.command("out t")  # closes the listing
        else:
            self.beside.end()
            self.beside = None
        self._collect()

    def _wait_for_the_end(self) -> tuple[str, list[str], bool]:
        """Why the search ended, CODE V's errors, and whether its CODE V is still there and free."""
        minutes, errors = self.record["minutes"], []
        latest = self.record["started"] + minutes * 66 + GRACE_S
        r = self.beside.async_start(self.record["command"])
        while True:
            errors += r.get("errors", [])
            if self.stopping.is_set():
                return "it was stopped as asked", errors, False
            if r.get("executing") is False:
                break
            if not (r.get("executing") or r.get("started") or r.get("not_run")):
                return ("its CODE V stopped unexpectedly: " + (r.get("exception") or r.get("error_detail") or "no answer"),
                        errors, False)
            if time.time() > latest:
                return f"CODE V did not end the search at its time limit of {minutes:g} minutes, so it was ended", errors, False
            self.stopping.wait(POLL_S)
            r = self.beside.async_poll(0)
        listing = _listing(self.folder)
        if "TIME LIMIT PASSED" in listing:
            return f"its time limit of {minutes:g} minutes was up", errors, True
        said = re.findall(r"^\s*(\S[^\n]*\bAUTO\b[^\n]*?)\s*$", listing, re.M)
        return f"CODE V ended it: {said[-1] if said else '; '.join(errors) or 'no reason given'}", errors, True

    # -- after --------------------------------------------------------------------

    def _collect(self) -> None:
        """Open the solutions, best first, and make the distinct ones snapshots."""
        files = _solution_files(self.folder)
        listing = _listing(self.folder)
        start_value = _start_value(listing)
        if not files:
            if self.beside:
                self._leave()
            self.save(state="finished", solutions=[], solutions_found=0, start_error_function=start_value)
            return
        self.save(state="collecting", solutions_found=len(files), start_error_function=start_value)
        if self.beside is None:
            self.beside = self.engine.beside("search", str(self.folder))
            started = self.beside.start()
            if self.abandoned:
                return
            if not started["ok"]:
                self.save(state="not_collected", problem=seat_problem(started, "Opening the solutions", STOP))
                return
        known, table = {}, _table(listing)
        unreadable: list[dict] = []
        for n in [n for n in files if n not in table]:  # its CODE V ended before it wrote that line
            known[n] = self._open(n, files[n])
        order = sorted(files, key=lambda n: table.get(n, known.get(n, {}).get("error_function") or float("inf")))
        kept: list[dict] = []
        missed: list[dict] = []
        duplicates: list[dict] = []
        looked = 0
        for n in order:
            if len(kept) >= self.record["keep"]:
                break
            looked += 1
            s = known.get(n) or self._open(n, files[n])
            if self.abandoned:
                return
            if "problem" in s:
                unreadable.append({"solution": n, "file": str(files[n][0]), "reason": s["problem"]})
            elif twin := next((k for k in kept + missed if _alike(k, s)), None):
                duplicates.append({"solution": n, "error_function": s["error_function"], "twin": twin["solution"]})
            else:
                (missed if s["constraints_unmet"] else kept).append(s)
        room = self.record["keep"] - len(kept)
        chosen = kept + missed[:room]
        labels = {s["solution"]: f"{self.name}-{i:02d}" for i, s in enumerate(chosen, 1)}
        solutions = []
        for s in chosen:
            label = labels[s["solution"]]
            snapshots.adopt(self.engine, label, s["file"], s["fingerprint"],
                            f"{self.name}, solution {s['solution']}, error function {s['error_function']:g}")
            solutions.append({"label": label, "solution": s["solution"], "error_function": s["error_function"],
                              "efl": s["fingerprint"]["efl"],
                              **({"constraints_unmet": s["constraints_unmet"]} if s["constraints_unmet"] else {})})
        dropped = len(order) - looked + len(missed[room:])
        self._leave()  # before saying it is finished, so that the seat is free for what comes next
        self.save(state="finished", solutions=solutions, unreadable=unreadable, problem=None,
                  duplicates=[{"solution": d["solution"], "error_function": d["error_function"], "same_as":
                               labels.get(d["twin"], f"solution {d['twin']}")} for d in duplicates],
                  not_kept={"count": dropped, "reason": f"keep is {self.record['keep']}, and these have a higher error function or "
                            "miss a constraint. Their files are in the search's folder."} if dropped else None)

    def _leave(self) -> None:
        """Stop the CODE V beside the session, in good order."""
        self.beside.stop()
        self.beside.end()
        self.beside = None

    def _open(self, number: int, states: list[Path]) -> dict[str, Any]:
        """A solution's error function, fingerprint and unmet constraints, or the ``problem`` with it."""
        def look(ops: Ops) -> dict:
            problem = "no file"
            for path in states:
                r, errors, _ = ops.soft(lambda: ops.cmd(f'res "{path}"'))
                late = ops.soft(lambda: ops.eva("(NUM S)"))[1]
                if errors := [*errors, *late]:
                    problem = "; ".join(dict.fromkeys(errors))
                    continue
                fp, errors, _ = ops.soft(lambda: snapshots.fingerprint(ops))
                m = re.search(r"Error function:\s*([\d.]+(?:[EeDd][-+]?\d+)?)", r["output"])
                if errors or fp is None or m is None:
                    problem = "; ".join(errors) or "the file has no error function"
                    continue
                rows = optimize._constraint_values(ops, self.record["constraints"])
                unmet = [f"{c['quantity']} {c['qualifiers']}".strip() + f": {c['status']}" for c in rows
                         if c["status"].startswith(("off by", "violated"))]
                return {"file": path, "fingerprint": fp, "constraints_unmet": unmet,
                        "error_function": float(re.sub("[Dd]", "E", m.group(1)))}
            return {"problem": problem}

        r = self.beside.with_ops(look)
        if "problem" in r and not (r.get("session_restarted") or r.get("timed_out")):
            return {"solution": number, "problem": r["problem"]}
        if "fingerprint" not in r:  # CODE V has gone, which says nothing about the solution
            raise _Interrupted(r.get("error_detail") or r.get("exception") or "CODE V did not answer.")
        value = _table(_listing(self.folder)).get(number)  # it has more digits than the file's
        return {"solution": number, **r, **({"error_function": value} if value is not None and abs(
            value - r["error_function"]) <= 1e-5 * abs(value) else {})}


def _done(r: dict) -> dict:
    if not r["ok"]:
        said = r.get("error_detail") or r.get("exception") or "; ".join(r.get("errors", [])) or "CODE V did not do it"
        raise _Refused(said if said.endswith(".") else f"{said}.")
    return r


def _alike(a: dict, b: dict) -> bool:
    """Whether two solutions are one design: the same glasses, and nearly the same error function, curvatures and spacings."""
    if abs(a["error_function"] - b["error_function"]) > SAME_ERF * max(a["error_function"], b["error_function"]):
        return False
    one, two = a["fingerprint"]["surfaces"][1:-1], b["fingerprint"]["surfaces"][1:-1]
    if len(one) != len(two) or any(x[2] != y[2] for x, y in zip(one, two)):
        return False
    length = sum(abs(s[1]) for s in one if abs(s[1]) < 1e9) or 1.0

    def curvature(radius: float) -> float:
        return 1 / radius if radius else 0.0

    return all(abs(curvature(x[0]) - curvature(y[0])) * length <= SAME_SHAPE and abs(x[1] - y[1]) <= SAME_SHAPE * length
               for x, y in zip(one, two))


# -- the result --------------------------------------------------------------------


def result(engine: CodeVEngine, name: str | None, stop: bool, wait_s: float) -> dict:
    job = _jobs.get(id(engine))
    if job is None or name not in (None, job.name):
        names = _names(engine)
        if not names or name not in (None, *names):
            return {"ok": False, "error_detail": (f"There is no search named {name!r}. " if name and names else "")
                    + (f"There are: {', '.join(names)}." if names else "No search has been started. Start one with global_search.")}
        folder = _folder(engine) / (name or names[-1])
        other = _Search(engine, folder, _read(folder))
        if job is None or not job.busy:
            _jobs[id(engine)] = job = other
        elif other.record["state"] != "finished":
            return {"ok": False, "error_detail": f"{job.name} is running, so {other.name} cannot be collected now. Its solutions are in "
                    f"{folder}."}
        else:
            return _report(other)
    elsewhere = False
    if not job.busy and job.record["state"] != "finished":
        server = job.record["server"]
        if job.record["state"] == "searching" and server["pid"] != os.getpid() and server["created"] == procs.creation_time(server["pid"]):
            elsewhere = True  # another client's server is at it
        else:
            if "ended_because" not in job.record:
                job.save(ended=time.time(), ended_because="the codev-mcp server that ran it stopped, and its CODE V with it")
            job.collect()
    if stop and elsewhere:
        return {**_report(job), "ok": False, "error_detail": f"{job.name} is run by another codev-mcp server, which has to stop it."}
    if stop:
        job.stopping.set()
    if job.thread:
        job.thread.join(max(0.0, min(float(wait_s), 1800.0)))
    if elsewhere:
        job.record = _read(job.folder)
    return _report(job)


def _report(job: _Search) -> dict[str, Any]:
    rec = dict(job.record)
    state = rec["state"]
    out: dict[str, Any] = {
        "ok": True, "search": job.name, "state": state, "executing": state in ("searching", "collecting"), "lens": rec["lens"],
        "command": rec["command"], "variable_count": rec["variable_count"], "folder": str(job.folder),
        "minutes": rec["minutes"], "started_at": rec["started_at"]}
    out["elapsed_minutes"] = round((rec.get("ended", time.time()) - rec["started"]) / 60, 1)
    warnings = list(rec.get("notes", [])) if state == "searching" else []
    if "session_released" in rec:
        out["session_released"] = rec["session_released"]
    if state in ("searching", "collecting"):
        listing = _listing(job.folder)
        table = _table(listing)
        out.update({"solutions_found": len(_solution_files(job.folder)), "best_error_function": min(table.values(), default=None),
                    "start_error_function": _start_value(listing)})
        if state == "searching":
            out["minutes_left"] = round(max(0.0, rec["minutes"] - (time.time() - rec["started"]) / 60), 2)
            out["hint"] = ("It runs on by itself. Call get_global_search_result to see how far it is, with stop to end it now and keep "
                           "what was found." + (" It is being stopped." if job.stopping.is_set() else ""))
        else:
            out["hint"] = "The search has ended and its solutions are being opened. Call get_global_search_result again."
        return {**out, "warnings": warnings}
    out.update({k: rec[k] for k in ("ended_because", "solutions_found", "start_error_function") if k in rec})
    if "stopped unexpectedly" in rec.get("ended_because", ""):
        warnings.append(f"The search ended early: {rec['ended_because']}. What it had found by then was kept.")
    errors = rec.get("errors", [])
    if state == "not_collected":
        return {**out, "ok": False, "warnings": warnings, "errors": errors, "error_detail": "The solutions are safe in `folder` but could "
                f"not be opened yet: {rec['problem']} Call get_global_search_result again to go on."}
    out.update({k: rec[k] for k in ("solutions", "duplicates", "unreadable", "not_kept") if rec.get(k) or k == "solutions"})
    if not rec["solutions"]:
        why = rec["ended_because"]
        detail = f"The search found no solution. It ended because {why}." if not why.startswith("CODE V ended") else \
            f"The search found no solution. {why}."
        if any(LICENCE.search(e) for e in errors):
            detail = (f"This CODE V licence seems not to include Global Synthesis, the feature a global search uses: "
                      f"{'; '.join(errors)}. It is probably not licensed here; whoever manages the licence can tell. optimize "
                      "works without it.")
        return {**out, "ok": False, "warnings": warnings, "errors": errors, "error_detail": detail}
    out["hint"] = (f"Rank them with rank_versions and snapshots ['{job.name}-*']. restore_snapshot opens one; delete_snapshot "
                   f"'{job.name}-*' discards them all, with the search's files.")
    return {**out, "warnings": warnings, "errors": errors}


def status(engine: CodeVEngine) -> dict[str, str] | None:
    """The search that has a CODE V of its own at the moment, for session_status."""
    job = _jobs.get(id(engine))
    return {"search": job.name, "state": job.record["state"]} if job and job.busy else None


def shutdown(engine: CodeVEngine) -> None:
    """The server is going: end the search's CODE V. The next server collects what it found."""
    job = _jobs.pop(id(engine), None)
    if job and job.busy:
        job.abandoned = True
        job.stopping.set()
        if job.beside:
            job.beside.end()


def delete_snapshot(engine: CodeVEngine, label: str) -> dict:
    """``snapshots.delete_snapshot``, and with the last snapshot of a search also the search's folder."""
    r = snapshots.delete_snapshot(engine, label)
    deleted = r.get("deleted", [])
    names = {m.group(1) for d in ([deleted] if isinstance(deleted, str) else deleted) if (m := _LABEL.fullmatch(d))}
    job = _jobs.get(id(engine))
    left = {m.group(1) for s in snapshots.list_snapshots(engine).get("snapshots", []) if (m := _LABEL.fullmatch(s["label"]))}
    for name in names - left if r["ok"] and label.endswith("*") else ():
        folder = _folder(engine) / name
        if job and job.name == name:
            if job.busy:
                continue
            _jobs.pop(id(engine))
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            r["search_files_deleted"] = not folder.exists()
    return r
