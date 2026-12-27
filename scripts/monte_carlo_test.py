"""Exercise tolerance setup, TOR modes and Monte Carlo against a live engine.

    .venv\\Scripts\\python.exe scripts\\monte_carlo_test.py

Cooke triplet and a zoom lens. Takes a CODE V licence seat for about two minutes.
"""

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def lens_state() -> list:
    return [(r["radius"], r["thickness"], r["glass"]) for r in server.get_surface_table()["surfaces"]]


def nominals(report: dict) -> tuple[list, list]:
    fields = report.get("fields", [])
    return [f["nominal"] for f in fields], [f.get("session_nominal") for f in fields]


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-montecarlo-")
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    try:
        server.open_lens("cv_lens:cooke1")
        empty = server.list_tolerances()
        check("fresh lens has no tolerances", empty["ok"] and empty["tolerance_count"] == 0 and not empty["tolerances"], empty)

        # TOR on a lens without tolerances: defaults are used, then removed.
        r = server.tolerance_analysis(top=3)
        check("sensitivity run on TOR's defaults", r["ok"] and r["mode"] == "sensitivity"
              and "removed after" in r.get("tolerances_used", ""), r)
        check("... and the lens still has none", server.list_tolerances()["tolerance_count"] == 0)

        s = server.set_tolerances(defaults=server.SurfaceRange(first=1, last=6),
                                  tolerances=[server.ToleranceEntry(type="DLT", surface=2, value=0.05),
                                              server.ToleranceEntry(type="DSY", surface=3, end_surface=4, value=0.01)],
                                  compensators=[server.ToleranceEntry(type="DLZ", surface=7)])
        check("set defaults, two tolerances and a compensator", s["ok"] and s["defaults_added"] == 53
              and len(s["applied"]) == 3 and s["compensator_count"] == 1, s)
        listed = server.list_tolerances()
        dlt = [t for t in listed["tolerances"] if t["type"] == "DLT" and t["surface"] == 2]
        check("read back DLT S2 = 0.05", dlt and dlt[0]["value"] == 0.05, dlt)
        bad = server.set_tolerances(tolerances=[server.ToleranceEntry(type="QQQ", surface=2, value=0.1)])
        check("an unknown tolerance code is reported", not bad["ok"], bad)

        sens = server.tolerance_analysis(top=50)
        row = [x for f in sens["fields"][:1] for x in f["top_sensitivities"] if x["tolerance"] == "DLT S2"]
        check("sensitivity mode evaluates the lens's own DLT S2 = 0.05", sens["ok"] and row and row[0]["value"] == 0.05,
              row or sens)

        before = server.list_tolerances()["tolerances"]
        inv = server.tolerance_analysis(mode="inverse", top=50)
        sized = [x for x in inv["fields"][0]["top_sensitivities"] if x["tolerance"] == "DLT S2"]
        after = server.list_tolerances()["tolerances"]
        check("inverse mode sizes DLT S2 differently", inv["ok"] and sized and sized[0]["value"] != 0.05, sized or inv)
        check("... and leaves the lens's tolerances as they were", before == after,
              [(a, b) for a, b in zip(before, after) if a != b][:3])
        inv2 = server.tolerance_analysis(mode="inverse", degradation=0.05, top=50)
        sized2 = [x for x in inv2["fields"][0]["top_sensitivities"] if x["tolerance"] == "DLT S2"]
        print(f"     DLT S2 sized for 0.01: {sized[0]['value'] if sized else None}; "
              f"for 0.05: {sized2[0]['value'] if sized2 else None}")
        check("a larger degradation gives larger tolerances", inv2["ok"] and sized2 and sized
              and sized2[0]["value"] > sized[0]["value"], sized2 or inv2)

        state = lens_state()
        variables = server.list_variables()["variables"]
        mc = server.monte_carlo(trials=30, threshold=0.06)
        f = mc.get("fields", [])
        check("Monte Carlo on spot size, 30 trials", mc["ok"] and mc["trials"] == 30 and len(f) == 3
              and mc["compensators"] == ["THI S6"], mc)
        check("yield reported per field and overall", all("yield" in x for x in f) and 0 <= mc["yield_all_fields"] <= 1, mc)
        if f:
            print(f"     yield at 0.06 mm: {mc['yield_all_fields']}; on axis {f[0]['nominal']} -> "
                  f"84.1% of builds within {f[0]['builds_at_least_this_good']['84.1%']} ({mc['seconds']} s)")
        check("the lens and its variables are put back", lens_state() == state
              and server.list_variables()["variables"] == variables)
        check("... with its tolerances", server.list_tolerances()["tolerances"] == after)

        m = server.monte_carlo(trials=8, metric="mtf", frequency=30, compensators=[])
        check("MTF metric without compensators", m["ok"] and m["larger_is_worse"] is False and m["compensators"] == []
              and m["fields"][0]["nominal"] > 0.5, m)

        # cooke1 has a paraxial image solve, which moves the image in every trial.
        check("... and the image solve that still refocuses is named", "PIM on S6 thickness" in m["compensators_note"]
              and "No compensation" not in m["compensators_note"], m.get("compensators_note"))
        beside = server.monte_carlo(trials=2, compensators=[server.CompensatorVariable(surface=1, parameter="thickness")])
        check("... also beside a compensator on another surface", beside["ok"] and beside["compensators"] == ["THI S1"]
              and "PIM on S6 thickness" in beside.get("compensators_note", ""), beside.get("compensators_note", beside))
        check("the default compensator replaces the image solve, so there is nothing to name", "compensators_note" not in mc,
              mc.get("compensators_note"))
        solved = server.monte_carlo(trials=20, compensators=[])
        server.save_snapshot("with-pim", None, True)
        server.run_command("PIM No")
        fixed = server.monte_carlo(trials=20, compensators=[])
        server.restore_snapshot("with-pim")
        spread = [x["fields"][0]["mean"] / x["fields"][0]["nominal"] for x in (solved, fixed)]
        print(f"     on axis, mean spot over nominal: {spread[0]:.2f} with PIM, {spread[1]:.2f} at a fixed image distance")
        check("without the solve the trials are out of focus, and only then it says No compensation", fixed["ok"]
              and spread[1] > 1.5 * spread[0] and fixed["compensators_note"].startswith("No compensation"),
              (spread, fixed.get("compensators_note")))

        e = server.monte_carlo(trials=5, metric="encircled_energy", percent=80)
        check("encircled energy metric", e["ok"] and e["fields"][0]["nominal"] > 0, e)

        # Without compensators TOLMONTE does not refocus, so its nominal is the session's lens.
        plain = [m] + [server.monte_carlo(trials=2, metric=k, compensators=[])
                       for k in ("spot", "strehl", "encircled_energy")]
        check("session_nominal is TOLMONTE's nominal when nothing refocuses, on every metric",
              all(x["ok"] and nominals(x)[0] == nominals(x)[1] for x in plain), [nominals(x) for x in plain])
        refocused = server.monte_carlo(trials=2, metric="mtf", frequency=30)
        after_aut, own = nominals(refocused)
        tor = [x["nominal"] for x in server.tolerance_analysis(criterion="mtf", frequency=30, top=1)["fields"]]
        tool = [x["azimuth_90"]["modulation"] for x in server.get_mtf(frequencies=[30])["results"]]
        print(f"     MTF at 30: after AUT's refocus {after_aut}; session {own}; TOR {tor}; get_mtf {tool}")
        check("with the default focus, session_nominal still matches TOR and get_mtf",
              refocused["ok"] and all(abs(a - b) < 0.01 and abs(a - c) < 0.01 for a, b, c in zip(own, tor, tool)), refocused)
        check("... and nominal, after the refocus, does not", max(abs(a - b) for a, b in zip(after_aut, own)) > 0.02)

        d = server.delete_tolerances(tolerances=[server.ToleranceRef(type="DLT", surface=2)],
                                     compensators=[server.ToleranceRef(surface=7)])
        check("delete one tolerance and the compensator", d["ok"] and d["compensator_count"] == 0
              and d["tolerance_count"] == 52, d)
        gone = server.delete_tolerances(everything=True)
        check("delete everything", gone["ok"] and gone["tolerance_count"] == 0, gone)
        none = server.monte_carlo(trials=5)
        check("Monte Carlo refuses a lens without tolerances", not none["ok"] and "set_tolerances" in none["error_detail"])

        # Qualifiers, all-or-nothing changes and the inverse budget, on the double Gauss.
        server.open_lens("cv_lens:dbgauss")
        server.set_tolerances(defaults=server.SurfaceRange(first=1, last=11))
        rolls = [t for t in server.list_tolerances()["tolerances"] if t["type"] in ("RLX", "RLY")]
        check("default cemented rolls carry the R qualifier", rolls and all(t.get("qualifiers") == "R" for t in rolls), rolls)
        count = server.list_tolerances()["tolerance_count"]
        q = server.set_tolerances(tolerances=[server.ToleranceEntry(type="RLY", surface=7, end_surface=8,
                                                                    qualifiers="R", value=0.01)])
        rly = [t for t in server.list_tolerances()["tolerances"] if t["type"] == "RLY" and t["surface"] == 7]
        check("RLY S7..8 R resized in place", q["ok"] and q["tolerance_count"] == count and len(rly) == 1
              and rly[0]["value"] == 0.01, q)
        dup = server.set_tolerances(tolerances=[server.ToleranceEntry(type="RLY", surface=7, end_surface=8, value=0.02)])
        check("an unqualified duplicate is flagged", dup["ok"] and dup.get("notes") and "RLY S7..8 R" in dup["notes"][0], dup)
        server.delete_tolerances(tolerances=[server.ToleranceRef(type="RLY", surface=7, end_surface=8)])
        after_del = [t for t in server.list_tolerances()["tolerances"] if t["type"] == "RLY" and t["surface"] == 7]
        check("deleting the unqualified one keeps the R row", len(after_del) == 1 and after_del[0].get("qualifiers") == "R",
              after_del)
        before_bad = server.list_tolerances()["tolerances"]
        bad = server.set_tolerances(tolerances=[server.ToleranceEntry(type="DLT", surface=2, value=0.04),
                                                server.ToleranceEntry(type="QQQ", surface=3, value=0.1)])
        check("a rejected entry rolls the whole call back", not bad["ok"] and bad.get("rolled_back") is True
              and server.list_tolerances()["tolerances"] == before_bad, bad)
        inv = server.tolerance_analysis(criterion="mtf", frequency=20, mode="inverse", top=3)
        b = inv.get("budget", [])
        check("inverse mode returns the whole budget", inv["ok"] and len(b) == count, {"budget": len(b), "count": count})
        limited = [x for x in b if x.get("limited")]
        print(f"     budget: {len(b)} tolerances, {len(limited)} at a limit, e.g. "
              f"{[(x['tolerance'], x['sized_value'], x.get('lens_value')) for x in limited[:3]]}")
        check("budget entries feed set_tolerances", all("entry" in x for x in b)
              and server.set_tolerances(tolerances=[server.ToleranceEntry(**b[0]["entry"])])["ok"], b[:1])
        worst = inv["worst_field"]
        values = [f["with_tolerances_97_7"] for f in inv["fields"]]
        check("worst field is the lowest MTF with tolerances", worst["with_tolerances_97_7"] == min(values),
              {"worst": worst, "values": values})

        server.open_lens("cv_lens:orapho20")
        last = server.get_system_summary()["counts"]["surfaces"] - 1
        z = server.set_tolerances(defaults=server.SurfaceRange(first=1, last=last - 1))
        check("zoom lens: defaults generated", z["ok"] and z["defaults_added"] > 0, z)
        zl = server.list_tolerances()
        print(f"     zoom lens: {zl['tolerance_count']} tolerances, {len(zl['tolerances'])} parsed")
        check("zoom lens: every tolerance parsed", len(zl["tolerances"]) == zl["tolerance_count"], zl["tolerances"][:3])
        zm = server.monte_carlo(trials=4)
        zooms = sorted({x["zoom"] for x in zm.get("fields", [])})
        check("zoom lens Monte Carlo covers every zoom position", zm["ok"] and zooms == [1, 2, 3], zm)
        zp = server.monte_carlo(trials=2, compensators=[])
        check("zoom lens: session_nominal agrees at every zoom position", zp["ok"] and nominals(zp)[0] == nominals(zp)[1],
              nominals(zp))

        # Variables that radius, thickness and glass codes do not cover, and mirrors.
        for lens, what in (("bindoub", "aspheric and grating"), ("beamex", "per-zoom"), ("cassrc", "mirror")):
            server.open_lens(f"cv_lens:{lens}")
            last = server.get_system_summary()["counts"]["surfaces"] - 1
            server.set_tolerances(defaults=server.SurfaceRange(first=1, last=last - 1))
            x = server.monte_carlo(trials=2, compensators=[])
            check(f"{lens}: {what} variables are frozen too", x["ok"] and x["compensators"] == []
                  and nominals(x)[0] == nominals(x)[1], x)
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("MONTE CARLO TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
