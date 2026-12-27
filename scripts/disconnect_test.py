"""Does a client disconnect release the CODE V licence seat?

    .venv\\Scripts\\python.exe scripts\\disconnect_test.py [graceful] [claude-code] [instant] [together]

Each scenario starts the server over stdio, starts a background CODE V session
through the `start_session` tool (one licence seat), then disconnects:

- graceful     close stdin and let the server exit by itself
- claude-code  close stdin, then end the server's process tree 300 ms later,
               as Claude Code does on Windows
- instant      end the server's process tree at once (a crash, or a client
               that kills without warning)
- together     two servers start CODE V at the same moment, on two seats: each
               must claim its own CODE V and no other. One server is then
               ended at once, and the next must end that CODE V only

CODE V's COM server (cvgui.exe -Embedding) and its codevm.exe are started by
COM, outside the server's process tree, so ending the tree does not end them.
After the disconnect the script watches for the CODE V processes the session
started, which it takes from the ledger the server keeps (orphans.py), so
other CODE V sessions may run meanwhile; it checks that they still do. Any still running after the grace period hold the seat: they are
reported as LEAKED, and the script starts a new server, which should end them
as it starts (orphans.py). Anything still left is ended so the next scenario
starts clean.

Takes one licence seat at a time, and two in `together`. Exit code 1 if a leak is not cleaned up.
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

from codev_mcp import orphans, procs  # noqa: E402

GRACE_S = 30.0  # how long CODE V may take to go away after the disconnect
CODEV_EXES = ("cvgui.exe", "codevm.exe")


def codev_pids() -> set[int]:
    return {pid for name in CODEV_EXES for pid in procs.pids(name)}


def descendants(pid: int) -> set[int]:
    """``pid`` and the processes under it (a venv's python.exe runs the real one as a child)."""
    found, new = {pid}, True
    while new:
        new = {p for p, parent, _ in procs.processes() if parent in found} - found
        found |= new
    return found


def end(codev: dict[int, int]) -> None:
    for pid, created in codev.items():
        procs.terminate_tree(pid, created)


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

    def codev(self) -> dict[int, int]:
        """The CODE V this server says it started, {pid: creation time}, with the codevm.exe under it."""
        servers = descendants(self.p.pid)
        named = {}
        for path in orphans.ledger_dir().glob("*.json"):
            entry = json.loads(path.read_text(encoding="utf-8"))
            if entry["server"]["pid"] in servers and entry.get("proven"):
                named |= {c["pid"]: c["created"] for c in entry["codev"]}
        under = {p for pid in named for p in descendants(pid)} & codev_pids()
        return {p: procs.creation_time(p) for p in under}

    def close_stdin(self) -> None:
        self.p.stdin.close()

    def kill_tree(self) -> None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.p.pid)], capture_output=True)


def next_server_ends(ours: dict[int, int]) -> bool:
    """Start a server, which should end the CODE V of a dead one as it starts (orphans.py)."""
    t_next = time.monotonic()
    nxt = Server()
    nxt.handshake()
    while set(ours) & codev_pids() and time.monotonic() - t_next < 15:
        time.sleep(0.25)
    reaped = not (set(ours) & codev_pids())
    print(f"   next server start {'ended them' if reaped else 'did NOT end them'} "
          f"({time.monotonic() - t_next:.1f} s)")
    nxt.close_stdin()
    try:
        nxt.p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        nxt.kill_tree()
    return reaped


def together() -> bool:
    print("\n== together")
    before = codev_pids()
    servers = [Server(), Server()]
    started: list[dict] = [{}, {}]

    def start(i: int) -> None:
        servers[i].handshake()
        started[i] = servers[i].call("start_session")

    threads = [threading.Thread(target=start, args=(i,)) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ours = [s.codev() for s in servers]
    try:
        if not all(r.get("ok") for r in started):
            print("   start_session failed:", [r.get("error_detail") or r.get("errors") for r in started])
            return False
        said = [int(s.call("evaluate", {"expression": "(PID UI)"})["value"]) for s in servers]
        named = [{p for p in o if procs.exe_name(p) == "cvgui.exe"} for o in ours]
        print(f"   the CODE V each server drives: {said}; the ones it claims: {[sorted(n) for n in named]}")
        good = named == [{said[0]}, {said[1]}] and said[0] != said[1]
        servers[0].kill_tree()
        good &= next_server_ends(ours[0])
        kept = set(ours[1]) <= codev_pids()
        print(f"   the other server's CODE V {'was left alone' if kept else 'was ENDED'}")
        good &= kept and servers[1].call("evaluate", {"expression": "(PID UI)"}).get("value") == said[1]
        servers[1].close_stdin()
        servers[1].p.wait(timeout=60)
        print(f"   running before and gone now: {sorted(before - codev_pids()) or 'none'}")
        return good
    finally:
        for s in servers:
            s.kill_tree()
        for o in ours:
            end(o)


def run(scenario: str) -> bool:
    if scenario == "together":
        return together()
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
    claimed = server.codev()
    ours = set(claimed)
    print(f"   CODE V {started.get('version')} started in {time.monotonic() - t0:.1f} s; "
          f"its processes: {sorted(ours)}")
    if not ours or ours & before:
        print("   the server did not claim a CODE V of its own")
        server.close_stdin()
        server.p.wait(timeout=60)
        return False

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
    reaped = next_server_ends(claimed)
    end(claimed)
    return reaped


def main(argv: list[str]) -> int:
    scenarios = argv or ["graceful", "claude-code", "instant", "together"]
    results = {s: run(s) for s in scenarios}
    print("\n" + ", ".join(f"{s}: {'ok' if ok else 'FAILED'}" for s, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
