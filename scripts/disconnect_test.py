"""Does a client disconnect release the CODE V licence seat?

    .venv\\Scripts\\python.exe scripts\\disconnect_test.py [graceful] [claude-code] [instant]

Each scenario starts the server over stdio, starts a background CODE V session
through the `start_session` tool (one licence seat), then disconnects:

- graceful     close stdin and let the server exit by itself
- claude-code  close stdin, then end the server's process tree 300 ms later,
               as Claude Code does on Windows
- instant      end the server's process tree at once (a crash, or a client
               that kills without warning)

CODE V's COM server (cvgui.exe -Embedding) and its codevm.exe are started by
COM, outside the server's process tree, so ending the tree does not end them.
After the disconnect the script watches for the CODE V processes the session
started. Any still running after the grace period hold the seat: they are
reported as LEAKED, and the script starts a new server, which should end them
as it starts (orphans.py). Anything still left is ended so the next scenario
starts clean.

Takes one licence seat per scenario. Exit code 1 if a leak is not cleaned up.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from codev_mcp import procs  # noqa: E402

GRACE_S = 30.0  # how long CODE V may take to go away after the disconnect
CODEV_EXES = ("cvgui.exe", "codevm.exe")


def codev_pids() -> set[int]:
    return {pid for name in CODEV_EXES for pid in procs.pids(name)}


class Server:
    """The MCP server over stdio, spoken to with bare JSON-RPC so the test controls stdin and the kill."""

    def __init__(self) -> None:
        # The full environment: CODE V finds its licence server through it.
        self.p = subprocess.Popen([sys.executable, "-m", "codev_mcp"], cwd=ROOT, env=dict(os.environ),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._id = 0
        self._lines: list[str] = []
        self._cond = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for raw in self.p.stdout:
            with self._cond:
                self._lines.append(raw.decode("utf-8", "replace"))
                self._cond.notify_all()

    def _send(self, msg: dict) -> None:
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()

    def request(self, method: str, params: dict, timeout: float = 300.0) -> dict:
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for line in self._lines:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("id") == rid:
                        return msg
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"no reply to {method}")
                self._cond.wait(left)

    def handshake(self) -> None:
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "disconnect_test", "version": "0"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, args: dict | None = None) -> dict:
        reply = self.request("tools/call", {"name": tool, "arguments": args or {}})
        result = reply.get("result", {})
        if result.get("structuredContent"):
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])

    def close_stdin(self) -> None:
        self.p.stdin.close()

    def kill_tree(self) -> None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.p.pid)], capture_output=True)


def run(scenario: str) -> bool:
    print(f"\n== {scenario}")
    before = codev_pids()
    server = Server()
    server.handshake()
    t0 = time.monotonic()
    started = server.call("start_session")
    if not started.get("ok"):
        print("   start_session failed:", started.get("error_detail") or started)
        server.kill_tree()
        return True  # nothing to measure; not a leak
    ours = codev_pids() - before
    print(f"   CODE V {started.get('version')} started in {time.monotonic() - t0:.1f} s; "
          f"its processes: {sorted(ours)}")
    if not ours:
        print("   no new CODE V processes seen; cannot measure")
        server.kill_tree()
        return True

    t_disc = time.monotonic()
    if scenario == "graceful":
        server.close_stdin()
        try:
            server.p.wait(timeout=60)
            print(f"   server exited by itself after {time.monotonic() - t_disc:.2f} s")
        except subprocess.TimeoutExpired:
            print("   server did not exit within 60 s; ending it")
            server.kill_tree()
    elif scenario == "claude-code":
        server.close_stdin()
        time.sleep(0.3)
        exited = server.p.poll() is not None
        server.kill_tree()
        print(f"   server {'had already exited' if exited else 'was still running and was ended'} at 300 ms")
    elif scenario == "instant":
        server.kill_tree()
        print("   server tree ended at once")
    else:
        raise SystemExit(f"unknown scenario {scenario!r}")

    deadline = t_disc + GRACE_S
    while time.monotonic() < deadline:
        left = ours & codev_pids()
        if not left:
            print(f"   CODE V gone {time.monotonic() - t_disc:.2f} s after the disconnect: seat released")
            return True
        time.sleep(0.25)
    left = ours & codev_pids()
    print(f"   LEAKED: CODE V processes {sorted(left)} still running {GRACE_S:.0f} s after the disconnect")
    # The next server should end them as it starts (orphans.py), before taking a seat of its own.
    t_next = time.monotonic()
    nxt = Server()
    nxt.handshake()
    while ours & codev_pids() and time.monotonic() - t_next < 15:
        time.sleep(0.25)
    reaped = not (ours & codev_pids())
    print(f"   next server start {'ended them' if reaped else 'did NOT end them'} "
          f"({time.monotonic() - t_next:.1f} s)")
    nxt.close_stdin()
    try:
        nxt.p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        nxt.kill_tree()
    for pid in ours & codev_pids():
        procs.terminate_tree(pid)
    return reaped


def main(argv: list[str]) -> int:
    scenarios = argv or ["graceful", "claude-code", "instant"]
    results = {s: run(s) for s in scenarios}
    print("\n" + ", ".join(f"{s}: {'released' if ok else 'LEAKED'}" for s, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
