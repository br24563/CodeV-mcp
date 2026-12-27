"""Which CODE V this server started: never the user's window, another server's or another program's."""

import os
import subprocess
import sys
import textwrap
import threading

import pytest

from codev_mcp import engine as engine_module
from codev_mcp import orphans, ownership, procs
from codev_mcp.engine import CodeVEngine
from fake_codev import FakeCodeV

COM, WINDOW = r'"C:\CODEV\cvgui.exe" -Embedding', r"C:\CODEV\cvgui.exe"
BIG = 0x10000  # process ids above 16 bits, of which a COM proxy names only the low half


class Machine:
    """The CODE V processes of a pretend computer, and what the server records and ends."""

    def __init__(self):
        self.running = {8832: (1, WINDOW)}  # pid: (creation time, command line)
        self.clock = 1
        self.recorded, self.ended = [], []
        self.on_launch = lambda: None  # what else starts while COM launches a CODE V
        self.on_start = lambda fake: None  # what happens in StartCodeV
        self.names_process = True  # False: the proxy does not tell which process serves it
        self.launched = []

    def open(self, pid, line):
        self.clock += 1
        self.running[pid] = (self.clock, line)
        return pid

    def end(self, pid, created):
        if self.running.get(pid, (None,))[0] == created:
            del self.running[pid]
            self.ended.append(pid)
        return [pid]


@pytest.fixture
def machine(monkeypatch, tmp_path):
    m = Machine()
    lock = threading.Lock()
    monkeypatch.setattr(procs, "pids", lambda name: set(m.running))
    monkeypatch.setattr(procs, "creation_time", lambda pid: m.running.get(pid, (None,))[0])
    monkeypatch.setattr(procs, "exe_name", lambda pid: "cvgui.exe" if pid in m.running else None)
    monkeypatch.setattr(procs, "command_line", lambda pid: m.running.get(pid, (0, None))[1], raising=False)
    monkeypatch.setattr(procs, "terminate_tree", lambda pid, created=None: m.end(
        pid, created or m.running.get(pid, (None,))[0]))
    monkeypatch.setattr(orphans, "reap", lambda: [])
    monkeypatch.setattr(orphans, "clear", lambda session: None)
    monkeypatch.setattr(orphans, "record", lambda codev, session: m.recorded.append(set(codev)))
    monkeypatch.setattr(ownership, "_pid_word", lambda cv: cv.pid & 0xFFFF if m.names_process else None)
    monkeypatch.setattr(engine_module.time, "sleep", lambda s: None)

    class Started(FakeCodeV):
        def StartCodeV(self):
            m.on_start(self)
            super().StartCodeV()

        def StopCodeV(self):
            super().StopCodeV()
            m.running.pop(self.pid, None)

    def dispatch(progid, handler):
        with lock:
            fake = Started(handler)
            fake.pid = m.open(BIG + 4 * (len(m.launched) + 100), COM)
            fake.values["(PID UI)"] = float(fake.pid)
            m.launched.append(fake)
        m.on_launch()
        return fake

    import win32com.client
    monkeypatch.setattr(win32com.client, "DispatchWithEvents", dispatch)
    m.engine = lambda **kw: CodeVEngine(start_dir=str(tmp_path / "w"), idle_seconds=None, **kw)
    return m


def test_a_window_opened_during_the_start_is_not_claimed(machine):
    machine.on_launch = lambda: machine.open(500, WINDOW)
    eng = machine.engine()
    try:
        assert eng.start()["ok"]
        ours = machine.launched[0].pid
        assert set(eng._codev_pids) == {ours} and machine.recorded == [{ours}]
        eng._end_session()  # as when CODE V hangs
        assert machine.ended == [ours] and {8832, 500} <= set(machine.running)
    finally:
        eng.stop()


def test_two_servers_starting_together_each_claim_their_own(machine):
    both = threading.Barrier(2)
    machine.on_launch = both.wait  # neither looks before both have launched
    engines = [machine.engine(), machine.engine()]
    try:
        threads = [threading.Thread(target=e.start) for e in engines]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        claimed = [set(e._codev_pids) for e in engines]
        assert [len(c) for c in claimed] == [1, 1] and claimed[0] != claimed[1]
        assert claimed == [{int(e._cv.pid)} for e in engines]
    finally:
        [e.stop() for e in engines]


def test_a_failed_start_ends_only_its_own(machine):
    machine.on_launch = lambda: (machine.open(500, WINDOW), machine.open(504, COM))  # the other: another program's

    def fail(fake):
        raise OSError("the start failed")
    machine.on_start = fail
    eng = machine.engine()
    try:
        assert not eng.start()["ok"]
        assert {8832, 500, 504} <= set(machine.running) and machine.launched[0].pid not in machine.running
    finally:
        eng.stop()


def test_a_start_that_hangs_is_ended_and_nothing_else(machine):
    machine.on_launch = lambda: machine.open(500, WINDOW)

    def hang(fake):
        fake.killed.wait(20)
        raise OSError("(-2147023170, 'The remote procedure call failed.', None, None)")
    machine.on_start = hang

    def kill(cv, pids):
        engine_module._end_processes(cv, pids)
        cv.killed.set()
    eng = machine.engine(call_deadline_s=0.5, kill_codev=kill)
    try:
        r = eng.start()
        assert r["timed_out"] and "ended it" in r["error_detail"] and "codev_left_running" not in r
        assert machine.recorded == [set(machine.ended)]  # noted before StartCodeV, which is what hangs
        assert machine.ended == [machine.launched[0].pid] and 500 in machine.running
    finally:
        eng.stop()


def test_codev_names_itself_when_the_connection_does_not(machine):
    machine.names_process = False
    seen = []
    machine.on_start = lambda fake: seen.append(dict(eng._codev_pids))
    eng = machine.engine()
    try:
        assert eng.start()["ok"]
        ours = machine.launched[0].pid
        assert seen == [{}] and set(eng._codev_pids) == {ours} and machine.recorded == [{ours}]
    finally:
        eng.stop()


def test_nothing_is_claimed_without_proof_and_the_result_says_so(machine):
    machine.names_process = False
    machine.on_start = lambda fake: fake.killed.wait(20)
    eng = machine.engine(call_deadline_s=0.5, kill_codev=lambda cv, pids: (
        engine_module._end_processes(cv, pids), cv.killed.set()))
    try:
        r = eng.start()
        assert r["timed_out"] and "without ending it" in r["error_detail"] and "ended none" in r["codev_left_running"]
        assert machine.recorded == [] and machine.ended == []
    finally:
        eng.stop()


@pytest.mark.parametrize("line, before", [
    (WINDOW, False),  # COM would connect us to a window the user opened
    (None, False),    # the command line cannot be read
    (COM, True),      # it was running before this start
])
def test_a_process_that_is_not_ours_is_not_claimed(machine, line, before):
    earlier = ownership.running()
    machine.open(600, line)
    cv = FakeCodeV(type("H", (), {}))
    cv.pid, cv.values["(PID UI)"] = 600, 600.0
    if before:
        earlier = ownership.running()
    assert ownership.of_connection(cv, earlier) == {} == ownership.of_session(cv, earlier, {})


def test_a_reused_process_id_is_not_ended():
    me = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        created = procs.creation_time(me.pid)
        assert procs.terminate_tree(me.pid, created - 1) == [] and me.poll() is None
        assert me.pid in procs.terminate_tree(me.pid, created)
        me.wait(10)
    finally:
        me.kill()


def test_a_codevm_left_by_a_crashed_codev_is_ended(monkeypatch):
    left = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        created, gone = procs.creation_time(left.pid), 0xFFFFFFF0  # an id that no process has
        exe = ["other.exe"]
        monkeypatch.setattr(procs, "processes", lambda: [(left.pid, gone, exe[0])])
        assert procs.terminate_tree(gone, created) == []
        exe[0] = "codevm.exe"
        assert procs.terminate_tree(gone, created + 1) == [] and left.poll() is None  # older than that CODE V
        assert procs.terminate_tree(gone, created) == [left.pid]
    finally:
        left.kill()


def test_the_command_line_of_a_process():
    assert "pytest" in procs.command_line(os.getpid())
    assert procs.command_line(0) is None


SERVER = textwrap.dedent('''
    import os, sys
    sys.coinit_flags = 0  # answer calls on any thread, not only on this one, which waits
    import pythoncom, win32com.server.policy, win32com.server.util
    class Thing:
        _public_methods_ = ["Pid"]
        def Pid(self): return os.getpid()
    # What pywin32's factory calls; its own looks the class up in the registry.
    win32com.server.policy.CreateInstance = lambda clsid, iid: win32com.server.util.wrap(Thing(), iid)
    factory = pythoncom.MakePyFactory(sys.argv[1])
    token = pythoncom.CoRegisterClassObject(sys.argv[1], factory,
                                            pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.REGCLS_MULTIPLEUSE)
    print("ready", flush=True)
    input()
''')


def test_the_process_behind_a_real_com_connection():
    """Against a small COM server in another process, whose own answer it must match."""
    import pythoncom
    import win32com.client

    def ask():
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)  # on a thread of its own, as the engine does
        thing = win32com.client.dynamic.Dispatch(pythoncom.CoCreateInstance(
            clsid, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch))
        said.extend([ownership._pid_word(thing), thing.Pid(), ownership._pid_word(thing)])  # still connected after

    said = []
    clsid = str(pythoncom.CreateGuid())
    server = subprocess.Popen([sys.executable, "-c", SERVER, clsid], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert server.stdout.readline().strip() == b"ready"
        asking = threading.Thread(target=ask)
        asking.start()
        asking.join(20)
        assert len(said) == 3 and said[1] != os.getpid()
        assert said[0] == said[2] == said[1] & 0xFFFF
    finally:
        server.kill()


def test_no_process_is_named_by_something_that_is_not_a_connection():
    assert ownership._pid_word(object()) is None
