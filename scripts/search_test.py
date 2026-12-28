"""Exercise global_search and rank_versions against a live CODE V.

    .venv\\Scripts\\python.exe scripts\\search_test.py [part ...]

Parts, each on its own and able to run beside the others:

- search   a 24-second search on the Cooke triplet: progress, the session used, released and its lens unchanged
           meanwhile, solutions as snapshots; the ranking of them, with one as-built value worked out by hand with
           set_tolerances and tolerance_analysis; the spec sheet as the nominal rank; discarding
- end      a 5-minute search stopped early, one whose CODE V is killed, and one whose server goes, collected by the next
- zoom     the search and the ranking on a zoom lens, with a focal length per position
- refuse   settings that must not start a search, and a search in the session's own licence seat

Takes two licence seats per part. CODE V can take a minute to start, so a part takes two to five minutes.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import codev_mcp  # noqa: E402
from codev_mcp import procs, ranking, search, server, snapshots  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402
from codev_mcp.server import Constraint, Measure, Requirement, SurfaceRange, ThicknessLimits, ToleranceEntry, VariableChange  # noqa: E402

failures: list[str] = []
T0 = time.time()
LIMITS = ThicknessLimits(max_center=6, min_center=1, min_edge=1, min_air_axial=0.5)
TRIPLET = [VariableChange(surface=s, parameter="radius", vary=True) for s in range(1, 7)] + [
    VariableChange(surface=s, parameter="thickness", vary=True) for s in (2, 4)]


def check(label: str, condition: bool, detail=None) -> None:
    print(f"{time.time() - T0:6.0f} s  " + ("ok   " if condition else "FAIL ") + label, flush=True)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:3000], flush=True)


def lens() -> dict:
    """Everything about the session's lens that a search or ranking must not change."""
    return {"surfaces": server.engine.with_ops(lambda ops: {"fp": snapshots.fingerprint(ops)})["fp"],
            "variables": server.list_variables()["variables"], "tolerances": server.list_tolerances()["tolerances"]}


def wait(limit_s: float = 300) -> dict:
    until = time.time() + limit_s
    while True:
        r = server.get_global_search_result(wait_s=20)
        if not r.get("executing") or time.time() > until:
            return r


def part_search() -> None:
    server.open_lens("cv_lens:cooke1")
    before = lens()
    r = server.global_search(minutes=0.4, constraints=[Constraint(quantity="EFL", equals=50), Constraint(quantity="OAL", max=25)],
                             variables=TRIPLET, thickness_limits=LIMITS, wait_s=0)
    check("the search started", r["ok"] and r["state"] == "searching", r)
    check("the session answers while it runs", server.evaluate("(EFL)").get("value", 0) > 49)
    check("session_status names it", server.session_status().get("global_search", {}).get("search") == r["search"])
    engine = server.engine
    engine.on_idle_stop, engine.on_restart = server._snapshot_before_idle_stop, lambda ops, label: snapshots.restore_in(engine, ops, label)
    check("the session can be released meanwhile", engine.release()["released"] and not engine.running)
    polls = [server.get_global_search_result(wait_s=0.2) for _ in range(20)]
    check("twenty looks at it", all(p["ok"] for p in polls), polls[-1])
    r = wait()
    check("it ended at its time limit with solutions", r["ok"] and "time limit" in r["ended_because"] and len(r["solutions"]) >= 2, r)
    values = [s["error_function"] for s in r["solutions"]]
    check("best first, and better than the start", values == sorted(values) and values[0] < r["start_error_function"], r)
    check("the best meets the constraints", "constraints_unmet" not in r["solutions"][0], r)
    check("the session's lens, variables and tolerances are unchanged", lens() == before)

    # Not all are tolerable: a solution can be so poor that TOR fails. Those must be listed with the reason.
    labels = [s["label"] for s in r["solutions"]]
    ranked = server.rank_versions(["search-1-*"], include_current=True)
    while ranked.get("executing"):
        ranked = server.rank_versions(["search-1-*"], include_current=True)
    rows = {v["version"]: v for v in ranked.get("versions", [])}
    check("every version is in the ranking", ranked["ok"] and set(rows) == {*labels, "(current lens)"}, ranked)
    check("each is ranked, or the reason is given", all(
        v[f"{k}_rank"] or v["not_ranked"][k] for v in rows.values() for k in ("nominal", "as_built")), ranked)
    check("elements, length and manufacturability", all(
        v["elements"] == 3 and v["total_track"] > 40 and v["manufacturability"]["verdict"] for v in rows.values()), ranked)
    for v in ranked["versions"]:
        print(f"          {v['version']:<15} as designed {v['nominal_rank']}  as built {v['as_built_rank']}  "
              f"{(v.get('as_built') or {}).get('nominal')} -> {(v.get('as_built') or {}).get('worst')} waves  "
              f"{v['manufacturability']['verdict']}  {v.get('not_ranked', '')}")
    check("the session's lens is still unchanged", lens() == before)

    # By hand, on the best solution as built.
    best = next(v for v in labels if v in rows and rows[v]["as_built_rank"])
    server.restore_snapshot(best)
    server.set_tolerances(defaults=SurfaceRange(first=1, last=6), compensators=[ToleranceEntry(type="DLZ", surface=7)])
    hand = server.tolerance_analysis()
    mine = [f["with_tolerances_97_7"] for f in hand["fields"]]
    check("as built agrees with tolerance_analysis by hand, in every field",
          hand["ok"] and mine == [f["with_tolerances"] for f in rows[best]["as_built"]["fields"]] and max(mine) == rows[best]["as_built"]["worst"],
          (mine, rows[best]))
    spots = server.get_wavefront_error()["results"]
    check("as designed agrees with get_wavefront_error", abs(max(f["rms_waves"] for f in spots) - rows[best]["nominal"]["measures"][0]["value"]) < 1e-9,
          (spots, rows[best]))
    server.set_tolerances(tolerances=[ToleranceEntry(type=t["type"], surface=t["surface"], end_surface=t.get("end_surface"), value=0.005)
                                      for t in server.list_tolerances()["tolerances"] if t["type"] in ("DSX", "DSY")])
    hand = server.tolerance_analysis()

    server.restore_snapshot(labels[0])
    server.set_requirements([Requirement(quantity="efl", target=50, tolerance=0.5), Requirement(quantity="rms_wavefront", max=0.4)])
    tight = server.rank_versions([labels[0], best, labels[1]] if best != labels[0] else labels[:2], tolerance_sizes={"DSX": 0.005, "DSY": 0.005})
    row = next(v for v in tight["versions"] if v["version"] == best)
    check("sizes given by type agree with the same by hand",
          tight["tolerances"]["sizes"]["DSY"] == 0.005 and row["as_built"]["worst"] == max(f["with_tolerances_97_7"] for f in hand["fields"]),
          (row, hand["worst_field"]))
    check("tighter tolerances are better", row["as_built"]["worst"] < rows[best]["as_built"]["worst"])
    check("the spec sheet decides the nominal rank", "spec sheet" in tight["ranked_by"]["nominal"] and "verdict" in row["nominal"], tight)
    r = server.delete_snapshot("search-1-*")
    check("discarded with its files", r["ok"] and r["deleted"] == labels and r["search_files_deleted"]
          and not [s for s in server.list_snapshots()["snapshots"] if s["label"].startswith("search-")], r)


def _found(at_least: int, limit_s: float = 60) -> dict:
    until = time.time() + limit_s
    while True:
        r = server.get_global_search_result(wait_s=1)
        if r.get("solutions_found", 0) >= at_least or time.time() > until:
            return r


def part_end() -> None:
    server.open_lens("cv_lens:cooke1")
    server.set_variables(TRIPLET)
    before = lens()
    spec = dict(minutes=5, constraints=[Constraint(quantity="EFL", equals=50)], thickness_limits=LIMITS, wait_s=0)

    server.global_search(**spec)
    _found(2)
    began = time.time()
    r = server.get_global_search_result(stop=True, wait_s=0)
    own = search._jobs[id(server.engine)]
    check("stopping does not wait for CODE V", time.time() - began < 5, r)
    r = wait()
    check("stopped early, and the solutions kept", r["ok"] and "asked" in r["ended_because"] and len(r["solutions"]) >= 2, r)
    check("the session is as it was", server.engine.running and lens() == before)

    server.global_search(**spec)
    _found(2)
    own = search._jobs[id(server.engine)].beside
    for pid, created in dict(own._codev_pids).items():
        procs.terminate_tree(pid, created)
    r = wait()
    check("a CODE V that dies loses no solution", r["ok"] and "unexpectedly" in r["ended_because"] and len(r["solutions"]) >= 2, r)

    server.global_search(**spec)
    _found(2)
    pids = dict(search._jobs[id(server.engine)].beside._codev_pids)
    began = time.time()
    search.shutdown(server.engine)  # what the server does when its client goes
    check("the server leaves at once", time.time() - began < 0.3, time.time() - began)
    check("with the search's CODE V", pids and not any(procs.creation_time(p) == c for p, c in pids.items()), pids)
    record = Path(server.engine.start_dir) / "searches" / "search-3" / "search.json"
    kept = json.loads(record.read_text("utf-8"))
    record.write_text(json.dumps({**kept, "server": {"pid": 4, "created": 1}}), "utf-8")
    server.get_global_search_result()
    r = wait()
    check("the next server collects what it found", r["ok"] and r["search"] == "search-3" and len(r["solutions"]) >= 2, r)
    check("the session is as it was at the end", lens() == before)


def part_zoom() -> None:
    server.open_lens("cv_lens:movie")
    counts = server.get_system_summary()
    zooms, last = counts["counts"]["zooms"], counts["counts"]["surfaces"] - 1
    efl = [row["efl"] for row in counts["by_zoom"]]
    server.run_command("CCY SA 100; THC SA 100; CCY S1..6 0")
    before = lens()
    each = [Constraint(quantity="EFL", qualifiers=f"Z{z}", equals=v) for z, v in enumerate(efl, 1)]
    r = server.global_search(minutes=0.6, constraints=each, wait_s=0)
    check("a zoom lens is searched", r["ok"] and not any("position 1 only" in w for w in r["warnings"]), r)
    check("missing edge limits are pointed out", any("min_edge" in w for w in r["warnings"]), r)
    r = wait()
    check("it has a solution that holds every focal length", r["ok"] and "constraints_unmet" not in r["solutions"][0], r)
    ranked = server.rank_versions(["search-1-*"], include_current=True, criterion="mtf", frequency=20,
                                  measures=[Measure(quantity="mtf", frequency=20), Measure(quantity="distortion")])
    while ranked.get("executing"):
        ranked = server.rank_versions(["search-1-*"], include_current=True, criterion="mtf", frequency=20,
                                      measures=[Measure(quantity="mtf", frequency=20), Measure(quantity="distortion")])
    now = next(v for v in ranked["versions"] if v["version"] == "(current lens)")
    fields = counts["counts"]["fields"]
    check("every position and field is toleranced", len(now["as_built"]["fields"]) == zooms * fields and
          {f["zoom"] for f in now["as_built"]["fields"]} == set(range(1, zooms + 1)), now)
    check("the nominal measure names its zoom position", "zoom" in now["nominal"]["measures"][0]["worst"], now)
    for v in ranked["versions"]:
        print(f"          {v['version']:<15} as designed {v['nominal_rank']}  as built {v['as_built_rank']}  "
              f"{(v.get('as_built') or {}).get('nominal')} -> {(v.get('as_built') or {}).get('worst')} MTF at 20/mm")
    check("the zoom lens is unchanged", lens() == before)
    # The same by hand: movie has no tolerances of its own, so TOR's default set is the common one.
    server.set_tolerances(defaults=SurfaceRange(first=1, last=last - 1), compensators=[ToleranceEntry(type="DLZ", surface=last)])
    hand = server.tolerance_analysis(criterion="mtf", frequency=20)
    check("as built agrees by hand on the zoom lens", [f["with_tolerances_97_7"] for f in hand["fields"]] ==
          [f["with_tolerances"] for f in now["as_built"]["fields"]], (hand["worst_field"], now["as_built"]))


def part_refuse() -> None:
    server.open_lens("cv_lens:cooke1")
    before = lens()
    searches = Path(server.engine.start_dir) / "searches"
    r = server.global_search(minutes=1, variables=TRIPLET, constraints=[Constraint(quantity="BFL", max=60)])
    check("a constraint CODE V does not know is refused", r["ok"] is False and "BFL" in r["error_detail"] and not list(searches.glob("*")), r)
    engine = server.engine
    engine.on_idle_stop, engine.on_restart = server._snapshot_before_idle_stop, lambda ops, label: snapshots.restore_in(engine, ops, label)
    r = server.global_search(minutes=0.2, variables=TRIPLET, constraints=[Constraint(quantity="EFL", equals=50)], thickness_limits=LIMITS,
                             release_session=True, wait_s=0)
    check("the session's seat is given to the search", r["ok"] and r["session_released"] and not engine.running, r)
    r = wait()
    check("which finds solutions", r["ok"] and r["solutions"], r)
    check("and the session's lens comes back", lens() == before)


PARTS = {"search": part_search, "end": part_end, "zoom": part_zoom, "refuse": part_refuse}


def main() -> int:
    names = sys.argv[1:] or list(PARTS)
    print("codev_mcp from", codev_mcp.__file__)
    for name in names:
        print(f"-- {name}")
        tmp = tempfile.mkdtemp(prefix="codev-search-")
        server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
        try:
            PARTS[name]()
        finally:
            search.shutdown(server.engine)
            ranking.shutdown(server.engine)
            server.engine.stop()
            server.engine.shutdown()
            for _ in range(20):  # CODE V keeps its starting directory open briefly after stopping
                shutil.rmtree(tmp, ignore_errors=True)
                if not Path(tmp).exists():
                    break
                time.sleep(0.5)
    print("FAILED: " + "; ".join(failures) if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
