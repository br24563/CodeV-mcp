"""Versions of a lens ranked twice: as designed, and as built.

A design can be the best on paper and still be beaten once it is made, because it is more sensitive to errors. So each
version is measured as it is, on the measures asked for or its spec sheet (compliance.py), and again with tolerances
(TOR, tolerance.py), all with the same ones. What it is comes beside that: elements, length and manufacturability.

The work is done in a CODE V of its own beside the session (``CodeVEngine.beside``), so the session's lens is never
touched and stays usable. A thread does it; a call waits for it as long as asked, and the same call again waits on.

One set of tolerances for all versions, which may have different numbers of surfaces, is one of these:

- CODE V's default set, which has a size for each type of tolerance and applies it to every surface and element, with
  focus as the compensator. A size can be given for a type. CODE V's own do not depend on the lens in any of its samples
  looked at; if one ever does, the first version's is used for all.
- The tolerances and compensators of one version, entry by entry, for versions with the same surfaces.
"""

from __future__ import annotations

import functools
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from codev_mcp import compliance, manufacturability, requirements, snapshots, toldata, tolerance
from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.logs import LOGGER
from codev_mcp.search import seat_problem

CURRENT = compliance.CURRENT
TOR_WAIT_S = 600.0  # for one version; tolerance.run waits no longer
# What a version can be ranked on, and whether more is better.
MORE_IS_BETTER = {"mtf": True, "strehl": True, "depth_of_focus": True, "rms_spot_diameter": False, "rms_wavefront": False,
                  "distortion": False, "total_track": False, "overall_length": False, "lens_diameter": False}
NOTE = ("as_built.worst is the poorest field and zoom position of CODE V's TOR: the design value plus the change that 97.7% of "
        "builds stay within, with the tolerances and compensators in `tolerances` (the same for every version). nominal is "
        "without tolerances. Rank 1 is best, and equal versions share a rank. A version with a poorer nominal_rank and a better "
        "as_built_rank gives up a little on paper and gains it back once built. TOR assumes small, independent errors: check the "
        "choice with monte_carlo. The absolute values depend on the tolerances, so agree them with the supplier.")

_jobs: dict[int, "_Ranking"] = {}  # by engine: a ranking that is going on, or whose result nobody has had yet


class _NotRanked(Exception):
    """Why a version has no rank."""


class _Failed(Exception):
    """Why there is no ranking at all."""


def rank(engine: CodeVEngine, labels: list[str], include_current: bool, measures: list[dict] | None, lens: str | None,
         criterion: str, frequency: float | None, azimuth: str, tolerance_sizes: dict[str, float] | None,
         tolerances_from: str | None, release_session: bool, wait_s: float, stop: bool) -> dict:
    asked = {"labels": labels, "include_current": include_current, "measures": measures, "lens": lens, "criterion": criterion,
             "frequency": frequency, "azimuth": azimuth, "tolerance_sizes": tolerance_sizes, "tolerances_from": tolerances_from}
    job = _jobs.get(id(engine))
    if stop:
        if job is None:
            return {"ok": False, "error_detail": "No ranking is in progress."}
        job.stop()
    elif job is None or job.asked != asked:
        if job and job.busy:
            return {"ok": False, "error_detail": f"A ranking of {', '.join(job.versions)} is in progress. Call with its arguments to wait "
                    "for it, or with stop to end it."}
        try:
            job = _Ranking(engine, asked)
            job.start(release_session)
        except (_Failed, ValueError, snapshots.IndexUnreadable) as exc:
            return {"ok": False, "error_detail": str(exc)}
        _jobs[id(engine)] = job
    job.thread.join(max(0.0, min(float(wait_s), 1800.0)) if not stop else 60.0)
    if not job.busy:
        _jobs.pop(id(engine), None)  # asked again, it is measured again: the lens may have changed
    return job.report()


def shutdown(engine: CodeVEngine) -> None:
    job = _jobs.pop(id(engine), None)
    if job:
        job.stop()


class _Ranking:
    def __init__(self, engine: CodeVEngine, asked: dict[str, Any]) -> None:
        """Check the question before any CODE V is started for it."""
        self.engine, self.asked = engine, asked
        self.command = tolerance.build_command(asked["criterion"], asked["frequency"], asked["azimuth"])
        self.sizes = {str(k).strip().upper(): v for k, v in (asked["tolerance_sizes"] or {}).items()}
        for kind, size in self.sizes.items():
            if not toldata.TYPE.match(kind) or kind in toldata.RESERVED:
                raise _Failed(f"tolerance_sizes: {kind!r} is not a CODE V tolerance code such as DLT, DLR, DSY.")
            if not float(size) > 0:
                raise _Failed(f"tolerance_sizes: {kind} must be positive.")
        if self.sizes and asked["tolerances_from"]:
            raise _Failed("Give tolerance_sizes or tolerances_from, not both.")
        for m in asked["measures"] or []:
            if m.get("quantity") not in MORE_IS_BETTER:
                raise _Failed(f"{m.get('quantity')!r} is nothing to rank by. Use one of {', '.join(MORE_IS_BETTER)}.")
            if m["quantity"] in ("mtf", "depth_of_focus") and not (m.get("frequency") or 0) > 0:
                raise _Failed(f"{m['quantity']}: give a frequency above 0.")
        titles = snapshots.titles(engine, snapshots.expand(engine, asked["labels"]))
        self.labels = list(titles)
        self.versions = ([CURRENT] if asked["include_current"] else []) + self.labels
        if len(self.versions) < 2:
            raise _Failed("A ranking needs at least two versions: name snapshots (see list_snapshots), with or without the current "
                          "lens.")
        source = asked["tolerances_from"]
        if source is not None and source not in self.versions:
            found = "" if source == CURRENT else next(iter(snapshots.titles(engine, [source])))
            self.source: str | None = found or CURRENT
        else:
            self.source = source
        self.titles = titles
        self.current: dict[str, Any] | None = None  # the session's lens: its copy and fingerprint
        self.sheet: dict[str, Any] | None = None
        self.used: dict[str, float] = {}  # the size of each type of tolerance, the same for every version
        self.common: dict[str, Any] | None = None  # with tolerances_from: the entries
        self.compensators: list[str] = []
        self.rows: dict[str, dict[str, Any]] = {}
        self.conditions: dict[str, Any] | None = None
        self.warnings: list[str] = []
        self.failed: str | None = None
        self.released: str | None = None
        self.stopping = False
        self.beside: CodeVEngine | None = None
        self.thread: threading.Thread

    @property
    def busy(self) -> bool:
        return self.thread.is_alive()

    def start(self, release_session: bool) -> None:
        folder = Path(self.engine.start_dir) / "ranking"
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = snapshots.work_copy(folder, "run").with_suffix("")
        self.folder.mkdir()
        try:
            if CURRENT in (*self.versions, self.source):
                copy = self.folder / "session.len"

                def hand_over(ops: Ops) -> dict:
                    if ops.cv.IsExecutingCommand:
                        return {"ok": False, "error_detail": "A long command is running in the session."}
                    r = ops.cmd(f'sav "{copy}"')
                    return {"file": copy, "fingerprint": snapshots.fingerprint(ops)} if copy.is_file() and not r["errors"] else {
                        "ok": False, "error_detail": "CODE V did not save a copy of the current lens."}

                self.current = _done(self.engine.with_ops(hand_over))
            self._find_sheet()
            if release_session:
                self.released = _done(self.engine.release())["snapshot"]
            self.beside = self.engine.beside("ranking", str(self.folder))
            started = self.beside.start()
            if not started["ok"]:
                raise _Failed(seat_problem(started, "A ranking"))
        except Exception:
            if self.beside:
                self.beside.end()
            shutil.rmtree(self.folder, ignore_errors=True)
            raise
        self.thread = threading.Thread(target=self._work, name="codev-ranking", daemon=True)
        self.thread.start()

    def _find_sheet(self) -> None:
        if self.asked["measures"]:
            return
        titles = {t for v, t in self.titles.items() if t is not None}
        if self.current and CURRENT in self.versions:
            titles.add(self.current["fingerprint"]["title"])
        if self.asked["lens"] is not None:
            try:
                self.sheet = requirements.sheet_of(self.engine, self.asked["lens"])
            except requirements.SheetError as exc:
                raise _Failed(str(exc)) from exc
        elif len(titles) == 1:
            try:
                self.sheet = requirements.sheet_of(self.engine, titles.pop())
            except requirements.SheetError as exc:
                if "No requirements are recorded" not in str(exc):
                    raise _Failed(str(exc)) from exc
        elif titles:
            self.warnings.append("The versions have different titles, so no spec sheet was used. Name one in `lens` if it applies.")

    def stop(self) -> None:
        self.stopping = True
        if self.beside:
            self.beside.end()

    # -- the work -----------------------------------------------------------------

    def _work(self) -> None:
        try:
            if self.source:
                self._take_tolerances()
            for version in self.versions:
                self.rows[version] = self._version(version)
        except _Failed as exc:
            self.failed = str(exc)
        except Exception as exc:
            LOGGER.exception("the ranking failed")
            self.failed = f"The ranking failed: {type(exc).__name__}: {exc}"
        finally:
            if not self.stopping:
                self.beside.stop()
            self.beside.end()
            shutil.rmtree(self.folder, ignore_errors=True)

    def _do(self, fn: Callable[[Ops], dict]) -> dict:
        """One step in the CODE V beside the session. Raises _NotRanked with the reason if it did not succeed."""
        if self.stopping:
            raise _NotRanked("the ranking was stopped")
        r = self.beside.with_ops(fn, compliance.BUDGET_S + self.beside.call_deadline_s)
        if not r["ok"]:
            raise _NotRanked("the ranking was stopped" if self.stopping else _reason(r))
        return r

    def _open(self, version: str) -> None:
        def fn(ops: Ops) -> dict:
            if version != CURRENT:
                return snapshots.restore_in(self.engine, ops, version)
            r = ops.cmd(f'res "{self.current["file"]}"')
            diffs = snapshots._differences(self.current["fingerprint"], snapshots.fingerprint(ops))
            return {"ok": False, "error_detail": "; ".join(r["errors"] or diffs[:3])} if r["errors"] or diffs else {}

        try:
            self._do(fn)
        except _NotRanked as exc:
            raise _NotRanked(str(exc) if self.stopping else f"it could not be opened as it was saved: {exc}") from None

    def _version(self, version: str) -> dict[str, Any]:
        row: dict[str, Any] = {"version": version, "title": self.titles.get(version)}
        why: dict[str, str] = {}
        try:
            self._open(version)
            row.update(self._about(version))
        except _NotRanked as exc:
            return {**row, "not_ranked": {"nominal": str(exc), "as_built": str(exc)}}
        for key, step in (("nominal", self._nominal), ("as_built", self._as_built)):
            try:
                row[key] = step(version)
            except _NotRanked as exc:
                why[key] = str(exc)
        return {**row, **({"not_ranked": why} if why else {})}

    def _about(self, version: str) -> dict[str, Any]:
        """What the lens is: elements, length, and whether it can be made."""
        def fn(ops: Ops) -> dict:
            sizes = compliance.measure(ops, [{"quantity": "overall_length"}, {"quantity": "total_track"}], self._copy("before-look"))
            return {"title": requirements.title_of(ops), "conditions": requirements.conditions(ops), "sizes": sizes["rows"],
                    "surfaces": int(ops.cv.SurfaceCount)}

        r = self._do(fn)
        cond, first = r["conditions"], self.conditions
        if first is None:
            self.conditions = cond
        else:
            differ = [k.replace("_", " ") for k in ("units", "fields", "field_type", "aperture", "wavelengths", "wavelength_weights", "zooms",
                                                     "object_at_infinity") if not requirements.same(first[k], cond[k])]
            if differ:
                self.warnings.append(f"{version} does not have the same {', '.join(differ)} as {next(iter(self.rows))}, so they are not "
                                     "compared like for like.")
            if first["units"] != cond["units"]:
                raise _NotRanked(f"it is in {cond['units']}, and the versions before it are in {first['units']}")
        out: dict[str, Any] = {"title": r["title"], "surfaces": r["surfaces"]}
        for name, readings, missing in r["sizes"]:
            out[name] = max(v for v, _, _ in readings) if readings else None
            if missing:
                out["length_note"] = missing[0]["reason"]
        made = manufacturability.check(self.beside, {})
        if made["ok"]:
            out["elements"] = made["counts"]["elements"]
            out["manufacturability"] = {k: made[k] for k in ("verdict", "summary")}
        else:
            out["elements"] = None
            out["manufacturability"] = {"verdict": "not_checked", "summary": _reason(made)}
        return out

    def _copy(self, stem: str) -> Path:
        return snapshots.work_copy(self.folder, stem)

    # -- as designed --------------------------------------------------------------

    def _measures(self) -> list[dict]:
        if self.asked["measures"]:
            return [{k: v for k, v in m.items() if v is not None} for m in self.asked["measures"]]
        if self.asked["criterion"] == "mtf":  # what TOR starts from
            return [{"quantity": "mtf", "frequency": self.asked["frequency"], "azimuth": self.asked["azimuth"]}]
        return [{"quantity": "rms_wavefront"}]

    def _nominal(self, version: str) -> dict[str, Any]:
        copy = self._copy("before-check")

        def fn(ops: Ops) -> dict:
            try:
                return compliance.examine(ops, self.sheet, copy) if self.sheet else compliance.measure(ops, wanted, copy)
            except compliance.LensChanged as exc:
                return exc.result

        wanted = self._measures()
        r = self._do(fn)
        if self.sheet:
            return self._on_sheet(version, r)
        rows = []
        for given, (name, readings, missing) in zip(wanted, r["rows"]):
            if missing or not readings:
                reason = "; ".join(f"{_place(m)}{m['reason']}" for m in missing) or "no value"
                rows.append({"measure": name, "value": None, "reason": reason})
                continue
            value, where, _ = (min if MORE_IS_BETTER[given["quantity"]] else max)(readings, key=lambda x: x[0])
            rows.append({"measure": name, "value": value, **({"worst": where} if where else {})})
        if rows[0]["value"] is None:
            raise _NotRanked(f"{rows[0]['measure']} could not be measured: {rows[0]['reason']}")
        sign = -1 if MORE_IS_BETTER[wanted[0]["quantity"]] else 1
        return {"measures": rows, "score": (sign * rows[0]["value"],)}

    def _on_sheet(self, version: str, r: dict) -> dict[str, Any]:
        self.warnings += [f"{version}: {t}" for t in r["remarks"]]
        judged = [(q, e) for q, e in zip(r["requirements"], self.sheet["requirements"]) if "margin" in q]
        if not judged:
            raise _NotRanked("none of the requirements of its spec sheet could be checked: "
                             + r["requirements"][0]["not_checked"][0]["reason"])

        def share(q: dict, e: dict) -> float:
            """The margin as a part of the limit, so that different quantities compare."""
            size = e.get("tolerance") or max(abs(e.get("min", 0.0)), abs(e.get("max", 0.0))) or 1.0
            return q["margin"] / size

        tightest, row = min(((share(q, e), q) for q, e in judged), key=lambda x: x[0])
        failed = [q["id"] for q in r["requirements"] if q["status"] == "fail"]
        unchecked = [q["id"] for q in r["requirements"] if q["status"] == "not_checked"]
        return {"verdict": r["verdict"], "failed": failed, **({"not_checked": unchecked} if unchecked else {}),
                "tightest": {**{k: row[k] for k in ("id", "limit", "value", "margin")}, "margin_percent": round(100 * tightest, 1)},
                "score": (len(failed), len(unchecked), -tightest)}

    # -- as built -----------------------------------------------------------------

    def _take_tolerances(self) -> None:
        """With tolerances_from: that version's tolerances and compensators, entry by entry."""
        try:
            self._open(self.source)
            r = self._do(lambda ops: {**toldata._read(ops), "pattern": _pattern(ops)})
        except _NotRanked as exc:
            raise _Failed(f"The tolerances of {self.source} could not be read: {exc}.") from exc
        if not r["tolerances"]:
            raise _Failed(f"{self.source} has no tolerances of its own. Give it some with set_tolerances, or leave tolerances_from out for "
                          "CODE V's default set.")
        self.common = r

    def _set_tolerances(self, ops: Ops) -> dict:
        last = int(ops.cv.SurfaceCount) - 1
        if self.common and _pattern(ops) != self.common["pattern"]:
            return {"ok": False, "error_detail": f"its surfaces are not those of {self.source}, so the tolerances of that lens do not fit it"}
        commands = [f"DEL TOL S0..{last} ALL"] if ops.eva("(NUM TOL)") else []
        commands += [f"DEL CMP S0..{last}"] if ops.eva("(NUM CMP)") else []
        if self.common:
            wanted, compensators = self.common["tolerances"], self.common["compensators"]
            commands += [_entry("", t) for t in wanted] + [_entry("CMP ", c) for c in compensators]
        else:
            commands += [f"DEF TOL S1..{last - 1}", f"CMP DLZ S{last}"]
        for text in commands:
            if errors := ops.cmd(text)["errors"] or ops.soft(lambda: ops.eva("(NUM S)"))[1]:
                return {"ok": False, "error_detail": f"CODE V did not accept {text}: {'; '.join(errors)}"}
        now = toldata._read(ops)
        if not self.common:
            wanted = [{**t, "value": self.sizes.get(t["type"], self.used.setdefault(t["type"], t["value"]))} for t in now["tolerances"]]
            for t, has in zip(wanted, now["tolerances"]):
                self.used[t["type"]] = t["value"]
                if not toldata._same(t["value"], has["value"]):
                    ops.cmd(_entry("", t))
            now, compensators = toldata._read(ops), now["compensators"]
        if not wanted or _values(now["tolerances"]) != _values(wanted) or _values(now["compensators"]) != _values(compensators):
            return {"ok": False, "error_detail": "the common tolerances could not be entered as they should be"}
        return {"compensators": [toldata.describe(c) for c in now["compensators"]]}

    def _as_built(self, version: str) -> dict[str, Any]:
        self.compensators = self._do(self._set_tolerances)["compensators"]
        r = tolerance.run(self.beside, self.asked["criterion"], self.asked["frequency"], self.asked["azimuth"], 3, TOR_WAIT_S)
        if self.stopping:
            raise _NotRanked("the ranking was stopped")
        if r.get("executing"):
            self.beside.end()
            self.beside = self.engine.beside("ranking", str(self.folder))
            raise _NotRanked(f"the tolerance analysis took longer than {TOR_WAIT_S / 60:g} minutes")
        if not r["ok"]:
            raise _NotRanked(f"the tolerance analysis failed: {_reason(r)}")
        fields = r["fields"]
        if any(f.get("with_tolerances_97_7") is None for f in fields):
            raise _NotRanked("the tolerance analysis has no value with tolerances for every field")
        self.warnings += [f"{version}: {' '.join(w.split())}" for w in r["warnings"]]
        sign = -1 if self.asked["criterion"] == "mtf" else 1
        numbers = _field_numbers(fields)
        i = max(range(len(fields)), key=lambda k: sign * fields[k]["with_tolerances_97_7"])
        worst = fields[i]
        return {"worst": worst["with_tolerances_97_7"], "nominal": worst.get("nominal"), "zoom": worst["zoom"], "field": numbers[i],
                "fields": [{"zoom": f["zoom"], "field": n, "nominal": f.get("nominal"), "with_tolerances": f["with_tolerances_97_7"]}
                           for f, n in zip(fields, numbers)],
                "most_sensitive": [t["tolerance"] for t in worst["top_sensitivities"]],
                "score": (sign * worst["with_tolerances_97_7"],)}

    # -- the report -----------------------------------------------------------------

    def report(self) -> dict[str, Any]:
        rows = [dict(r) for r in list(self.rows.values())]
        if self.failed:
            return {"ok": False, "error_detail": self.failed}
        if self.stopping:
            rows += [{"version": v, "title": self.titles.get(v), "not_ranked": dict.fromkeys(("nominal", "as_built"), "the ranking was stopped")}
                     for v in self.versions if v not in self.rows]
        for key in ("nominal", "as_built"):
            ranks = _ranks({r["version"]: r[key]["score"] for r in rows if key in r})
            for r in rows:
                r[f"{key}_rank"] = ranks.get(r["version"])
                if key in r:
                    r[key] = {k: v for k, v in r[key].items() if k != "score"}
        far = len(rows) + 1
        rows.sort(key=lambda r: (r["as_built_rank"] or far, r["nominal_rank"] or far))
        out: dict[str, Any] = {"ok": True, "executing": self.busy, "done": len(self.rows), "of": len(self.versions)}
        if self.busy:
            out["hint"] = "Still going on. Call rank_versions again with the same arguments to wait for it, or with stop to end it here."
        order = ("version", "title", "nominal_rank", "as_built_rank", "nominal", "as_built", "elements", "overall_length", "total_track",
                 "manufacturability", "not_ranked")
        best = {key: next((r["version"] for r in rows if r[f"{key}_rank"] == 1), None) for key in ("nominal", "as_built")}
        out.update(
            versions=[{**{k: r[k] for k in order if k in r}, **{k: v for k, v in r.items() if k not in order}} for r in rows],
            best_nominal=best["nominal"], best_as_built=best["as_built"], ranked_by=self._ranked_by(), tolerances=self._tolerances(),
            note=NOTE, warnings=list(dict.fromkeys(self.warnings)))
        if self.released is not None:
            out["session_released"] = self.released
        return out

    def _ranked_by(self) -> dict[str, str]:
        if self.sheet:
            nominal = (f"the spec sheet of {self.sheet['lens']!r}: fewest requirements failed, then fewest not checked, then the largest "
                       "smallest margin, as a part of its limit")
        else:
            m = self._measures()
            name = " ".join(str(m[0][k]) for k in ("quantity", "frequency", "azimuth") if k in m[0]).replace(".0 ", " ")
            name = re.sub(r"\.0$", "", name)
            nominal = f"{name}, at its worst field and zoom position" + (
                "; the other measures are shown and do not count" if len(m) > 1 else "")
        what = "RMS wavefront (waves)" if self.asked["criterion"] == "rms" else \
            f"MTF at {self.asked['frequency']:g} cycles/mm, {'tangential' if self.asked['azimuth'] == 'tan' else 'radial'}"
        return {"nominal": nominal, "as_built": f"{what} with tolerances, at its worst field and zoom position, from CODE V's TOR"}

    def _tolerances(self) -> dict[str, Any]:
        if self.common:
            return {"from": f"the tolerances of {self.source}", "compensators": self.compensators,
                    "list": [f"{toldata.describe(t)} {t['value']:g}" for t in self.common["tolerances"]]}
        unused = [k for k in self.sizes if self.used and k not in self.used]
        return {"from": "CODE V's default set for every element and surface, with focus as the compensator", "sizes": dict(self.used),
                "units": {k: toldata.units_of(k) for k in self.used}, **({"given": self.sizes} if self.sizes else {}),
                "compensators": self.compensators,
                **({"not_used": unused, "not_used_note": "CODE V's default set has no tolerance of these types for these lenses. To use "
                    "them, enter them with set_tolerances and pass tolerances_from."} if unused else {})}


def _done(r: dict) -> dict:
    if not r["ok"]:
        raise _Failed(_reason(r))
    return r


def _reason(r: dict) -> str:
    return " ".join(str(r.get("error_detail") or r.get("exception") or "; ".join(dict.fromkeys(r.get("errors", []))) or "CODE V did not "
                        "do it").split())


def _entry(prefix: str, row: dict) -> str:
    """A row of toldata's listing as the command that enters it, frozen if it was."""
    flag = "" if row.get("variable", True) else " F"
    return toldata._entry_command(prefix, {**row, "qualifiers": (row.get("qualifiers", "") + flag).strip()})


def _values(rows: list[dict]) -> dict[str, float]:
    return {toldata.describe(r): float(f"{r['value']:.6g}") for r in rows}


def _pattern(ops: Ops) -> list[bool]:
    """Which spaces are glass: tolerances by surface number fit only a lens where these agree."""
    return [s[2] not in ("", "AIR") for s in snapshots.fingerprint(ops)["surfaces"]]


def _field_numbers(fields: list[dict]) -> list[int]:
    """TOR lists each zoom position's fields in order, without their numbers."""
    seen: dict[int, int] = {}
    out = []
    for f in fields:
        seen[f["zoom"]] = seen.get(f["zoom"], 0) + 1
        out.append(seen[f["zoom"]])
    return out


def _place(missing: dict) -> str:
    where = " ".join(f"{k} {missing[k]}" for k in ("zoom", "field") if k in missing)
    return f"{where}: " if where else ""


def _ranks(scores: dict[str, tuple]) -> dict[str, int]:
    """1 for the lowest score. Those as good as equal share a rank, and the next one counts them all."""
    def close(a: tuple, b: tuple) -> bool:
        return all(abs(x - y) <= 1e-6 * max(abs(x), abs(y)) for x, y in zip(a, b))

    ordered = sorted(scores, key=functools.cmp_to_key(lambda a, b: 0 if close(scores[a], scores[b]) else
                                                      -1 if scores[a] < scores[b] else 1))
    ranks: dict[str, int] = {}
    for i, v in enumerate(ordered):
        ranks[v] = ranks[ordered[i - 1]] if i and close(scores[ordered[i - 1]], scores[v]) else i + 1
    return ranks
