"""Exercise the idle timeout with a 4-second limit against a live engine.

    .venv\\Scripts\\python.exe scripts\\idle_test.py

Takes a CODE V licence seat on and off for about a minute.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import compliance, edits, requirements, snapshots  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402

IDLE = 4.0
failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def codev_processes() -> int:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cvgui.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if line.startswith('"cvgui.exe"'))


def wire(eng: CodeVEngine) -> None:
    """The same hooks the server installs."""
    def save(ops):
        r = snapshots.save_in(eng, ops, "auto-idle-test", "idle test", True)
        return r.get("label") if r.get("ok", True) else None
    eng.on_idle_stop = save
    eng.on_restart = lambda ops, label: snapshots.restore_in(eng, ops, label)


def wait_until(predicate, timeout: float) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.25)
    return predicate()


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="codev-idle-")
    baseline = codev_processes()
    eng = CodeVEngine(start_dir=tmp, idle_seconds=IDLE)
    wire(eng)
    try:
        eng.command("res cv_lens:cooke1; THI S2 6")
        edits.set_variables(eng, [{"surface": 1, "parameter": "radius", "vary": True}])
        requirements.set_requirements(eng, [{"quantity": "total_track", "max": 100}])
        check("session running and holds a seat", eng.running and codev_processes() == baseline + 1)
        st = eng.idle_status()
        check("status reports the timeout and countdown", st["idle_timeout_minutes"] == round(IDLE / 60, 2)
              and "releases_in_minutes" in st, st)

        # 1. Idle long enough: the seat is released, with a snapshot.
        check("released after the idle time", wait_until(lambda: not eng.running, IDLE + 10), eng.idle_status())
        check("CODE V process exited", wait_until(lambda: codev_processes() == baseline, 10), codev_processes())
        st = eng.idle_status()
        check("last_idle_stop records the snapshot", (st["last_idle_stop"] or {}).get("snapshot") == "auto-idle-test", st)
        check("status says what will be restored", st.get("will_restore_on_next_call") == "auto-idle-test", st)

        # 2. The next call restarts CODE V and restores the lens, with a notice.
        r = eng.evaluate("(THI S2)")
        check("next call carries a session_notice", "session_notice" in r, r)
        check("edited value is back (THI S2 = 6)", r.get("value") == 6.0, r)
        check("notice says the lens was restored", "Restored" in r.get("session_notice", {}).get("lens", ""), r)
        got = {(v["surface"], v["parameter"]) for v in edits.list_variables(eng)["variables"]}
        check("variables survive the round trip", (1, "radius") in got, got)
        r = compliance.check(eng)
        check("requirements still belong to the lens", r["ok"] and r["verdict"] == "pass", r)
        check("notice is shown once", "session_notice" not in eng.evaluate("(EFL)"))

        # 3. A long command is never interrupted, even when nobody polls it.
        # 2e7 rays runs for over a minute on cooke1 (1e6 finishes in ~6 s,
        # after which releasing the seat is correct).
        eng.async_start("lum; nra 2e7; go")
        time.sleep(IDLE + 6)
        still = eng.running
        if eng.running:
            eng.async_stop()
            wait_until(lambda: not eng.async_poll(500).get("executing"), 60)
        check("not released while a long command runs", still)

        # 4. A failed snapshot keeps the seat rather than lose the lens.
        eng.on_idle_stop = lambda ops: None
        eng.evaluate("(EFL)")
        time.sleep(IDLE + 6)
        check("seat kept when the snapshot fails", eng.running, eng.idle_status())
        wire(eng)

        # 5. An explicit stop is not undone by the next start.
        eng.stop()
        r = eng.start()
        check("explicit stop: no restore on next start", "session_notice" not in r, r)
        eng.stop()

        # 6. Timeout off: never released.
        off = CodeVEngine(start_dir=tmp, idle_seconds=None)
        off.start()
        time.sleep(IDLE + 3)
        check("timeout disabled keeps the session", off.running and off.idle_status()["idle_timeout_minutes"] is None)
        off.stop()
        off.shutdown()
    finally:
        eng.shutdown()
        eng.stop()
        for _ in range(20):
            shutil.rmtree(tmp, ignore_errors=True)
            if not Path(tmp).exists():
                break
            time.sleep(0.5)

    print("IDLE TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
