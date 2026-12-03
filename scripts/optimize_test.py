"""Exercise the optimize tool against a live engine.

    .venv\\Scripts\\python.exe scripts\\optimize_test.py

Calls the server's own tool function, with the same typed models a client
sends. Takes a CODE V licence seat for about a minute.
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
from codev_mcp.server import Constraint, ThicknessLimits, VariableChange  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1800])


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-optimize-")
    server.engine = CodeVEngine(start_dir=tmp, idle_seconds=None)
    try:
        # 1. The trial's task, through the typed tool.
        server.open_lens("cv_lens:cooke1")
        original = server.get_surface_table()["surfaces"]
        variables = [VariableChange(surface=s, parameter="radius", vary=True) for s in range(1, 7)]
        variables += [VariableChange(surface=s, parameter="thickness", vary=True) for s in (2, 4)]
        r = server.optimize(
            constraints=[Constraint(quantity="EFL", equals=50), Constraint(quantity="OAL", max=25)],
            variables=variables,
            thickness_limits=ThicknessLimits(max_center=6, min_center=1, min_edge=1, min_air_axial=0.5),
            field_weights=[2, 1, 1],
            cycles=25,
        )
        check("optimize ran", r["ok"] and r["executing"] is False, r)
        h, erf = r.get("history", {}), r.get("error_function", {})
        check("error function fell", h.get("first") and h.get("last") and h["last"] < h["first"], h)
        check("history counts cycles once", h.get("cycles", 0) == len(h.get("values", [])) - 1 and h["cycles"] <= 25, h)
        check("final error function read from the database", erf.get("valid") is True
              and abs(erf.get("total", 0) - h.get("last", -1)) < 1e-3 * max(1, h.get("last", 1)), (erf, h))
        efl, oal = r.get("constraints", [{}, {}])
        check("EFL constraint met", efl.get("status") == "met" and abs(efl.get("value", 0) - 50) < 1e-4, efl)
        check("OAL bound met", oal.get("status") == "met" and oal.get("value", 99) <= 25, oal)
        changed = [k for k, v in r.get("variables", {}).items() if v["before"] != v["after"]]
        check("variables moved", len(changed) >= 4, r.get("variables"))
        check("snapshot named for undo", r.get("snapshot", "").startswith("auto-") and "restore_snapshot" in r.get("note", ""))

        # 2. Undo through the snapshot brings the original back.
        back = server.restore_snapshot(r["snapshot"])
        now = server.get_surface_table()["surfaces"]
        same = all(abs(a["radius"] - b["radius"]) < 1e-9 for a, b in zip(original, now) if abs(a["radius"]) < 1e10)
        check("restore undoes the optimization", back["ok"] and same, back)

        # 3. A keyword CODE V does not accept as a constraint (BFL sounds right but is not one):
        #    the run goes ahead without it, and the report says so on that row.
        server.open_lens("cv_lens:cooke1")
        bad = server.optimize(variables=variables[:6], constraints=[Constraint(quantity="EFL", equals=50),
                                                                    Constraint(quantity="BFL", max=60)], cycles=5)
        row = next((c for c in bad.get("constraints", []) if c["quantity"] == "BFL"), {})
        check("rejected constraint fails the run and is named", not bad["ok"]
              and row.get("status", "").startswith("rejected by CODE V") and "BFL" in bad.get("warning", ""), bad)

        # 4. Wavefront error function.
        server.open_lens("cv_lens:cooke1")
        w = server.optimize(variables=variables[:6], constraints=[Constraint(quantity="EFL", equals=50)],
                            error_function="wavefront", cycles=10)
        check("wavefront optimization ran", w["ok"] and w["error_function"].get("valid") is True
              and "WFR Yes" in w["command"], w)

        # 5. Nothing variable: refused before anything runs.
        server.open_lens("cv_lens:cooke1")
        server.set_variables([VariableChange(surface=7, parameter="thickness", vary=False)])
        none = server.optimize(cycles=3)
        check("nothing variable is refused", not none["ok"] and "Nothing is variable" in none.get("error_detail", ""), none)

        # 6. A zoom lens with its own variables.
        server.open_lens("cv_lens:orapho20")
        z = server.optimize(variables=[VariableChange(surface=s, parameter="radius", vary=True) for s in (1, 2, 3)],
                            cycles=5)
        check("zoom lens optimization ran", z["ok"] and z["history"].get("cycles", 0) >= 1, z)

        # 7. get_optimization_result repeats the last result.
        again = server.get_optimization_result()
        check("get_optimization_result returns the last run", again["ok"] and again["command"] == z["command"], again)
    finally:
        server.engine.shutdown()
        server.engine.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("OPTIMIZE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
