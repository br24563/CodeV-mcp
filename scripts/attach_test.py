"""Exercise attaching to an open CODE V window, through the server's own tools.

    .venv\\Scripts\\python.exe scripts\\attach_test.py PID_UI

Open a CODE V window you do not mind being changed first (this test
restores the Cooke triplet in it and edits it), and pass its PID UI, shown by
`eva (pid ui)` in its command window. The window must stay open throughout:
detaching only ends the connection.
"""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp import server  # noqa: E402
from codev_mcp.engine import CodeVEngine  # noqa: E402
from codev_mcp.server import Constraint, VariableChange  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail=None) -> None:
    print(("ok   " if condition else "FAIL ") + label)
    if not condition:
        failures.append(label)
        if detail is not None:
            print("     " + json.dumps(detail, default=str)[:1500])


def window_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    pid = int(sys.argv[1])
    server.engine = CodeVEngine(idle_seconds=None)
    try:
        check("starts in background mode", server.session_status()["mode"] == "background")
        a = server.attach_to_window(pid)
        check("attached to the window", a["ok"] and a["window"]["pid"] == pid
              and server.session_status()["mode"] == "attached", a)
        print(f"     CODE V {a.get('window', {}).get('version')}, lens: {a.get('window', {}).get('lens')!r}")

        o = server.open_lens("cv_lens:cooke1")
        check("open a lens in the window", o["ok"] and o["summary"]["title"] == "Cooke Triplet f/4.5", o)
        e = server.set_surface(2, thickness=5.5)
        check("edit confirmed by read-back", e["ok"] and e["after"]["thickness"] == 5.5, e)
        s = server.get_rms_spot()
        check("analysis in the window", s["ok"] and len(s["results"]) == 3, s)
        p = server.plot("layout", max_pixels=600)
        check("plot from the window (absolute path)", p[0]["ok"] and len(p) == 2, p[0])
        snap = server.save_snapshot("attach-test", overwrite=True)
        opt = server.optimize(variables=[VariableChange(surface=1, parameter="radius", vary=True)],
                              constraints=[Constraint(quantity="EFL", equals=50)], cycles=3)
        check("optimize in the window", opt["ok"] and opt["constraints"][0]["status"] == "met", opt)
        back = server.restore_snapshot("attach-test")
        check("snapshot save and restore in the window", snap["ok"] and back["ok"], back)
        server.delete_snapshot("attach-test")
        bad = server.run_command("thisisnotacommand")
        check("CODE V errors still captured", not bad["ok"] and bad["errors"], bad)

        d = server.detach_from_window()
        check("detach reports the window", d["detached"] and d["window"]["pid"] == pid, d)
        check("window still open after detach", window_alive(pid))

        again = server.attach_to_window(0)
        check("attach with PID 0 finds the window", again["ok"] and again["window"]["pid"] == pid, again)
        stop = server.stop_session()
        check("stop_session while attached only detaches", stop.get("detached") is True, stop)
        check("window still open after stop_session", window_alive(pid))

        server.start_session()
        refused = server.attach_to_window(pid)
        check("attach refused while a background session runs", not refused["ok"]
              and "stop_session" in refused.get("error_detail", ""), refused)
        server.stop_session()
    finally:
        server.engine.shutdown()
        server.engine.stop()

    print("ATTACH TEST", "FAILED" if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
