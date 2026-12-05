"""Attaching to an open CODE V window, with a fake locator."""

import time

import pytest

from codev_mcp import plots
from codev_mcp.engine import CodeVEngine
from fake_codev import FakeCodeV, Factory


class Locator:
    """Stands in for CVLocator.Locator.GETCVAPI: one open window, PID UI 4242."""

    def __init__(self, found: bool = True):
        self.found = found
        self.windows: list[FakeCodeV] = []

    def __call__(self, pid: int, handler_cls: type):
        if not self.found or pid not in (0, 4242):
            return None
        window = FakeCodeV(handler_cls)
        window.values["(PID UI)"] = 4242.0
        self.windows.append(window)
        return window


@pytest.fixture
def engines(tmp_path):
    made = []

    def make(found=True, idle_seconds=None):
        locator, background = Locator(found), Factory()
        eng = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=idle_seconds,
                          com_factory=background, locator_factory=locator)
        made.append(eng)
        return eng, locator, background

    yield make
    for eng in made:
        eng.shutdown()
        eng.stop()


def test_attach_and_work_in_the_window(engines):
    eng, locator, background = engines()
    r = eng.attach(0)
    assert r["ok"] and r["window"] == {"pid": 4242, "version": "fake 0.1", "lens": "Fake test lens"}
    assert eng.mode == "attached" and background.instances == []  # no hidden session started
    assert eng.evaluate("(EFL)")["value"] == 50.0
    bad = eng.command("NOTACOMMAND")
    assert bad["ok"] is False and bad["errors"]  # events still reach the envelope


def test_attach_by_pid_and_unknown_pid(engines):
    eng, _, _ = engines()
    assert eng.attach(4242)["ok"]
    eng.detach()
    r = eng.attach(999)
    assert r["ok"] is False and "999" in r["error_detail"]


def test_no_window_found(engines):
    eng, _, _ = engines(found=False)
    r = eng.attach(0)
    assert r["ok"] is False and "No CODE V window found" in r["error_detail"] and eng.mode == "background"


def test_refused_while_a_background_session_runs(engines):
    eng, _, _ = engines()
    eng.start()
    r = eng.attach(0)
    assert r["ok"] is False and "stop_session" in r["error_detail"]


def test_detach_leaves_the_window_and_falls_back_to_background(engines):
    eng, locator, background = engines()
    eng.attach(0)
    r = eng.detach()
    assert r["detached"] and r["window"]["pid"] == 4242 and eng.mode == "background"
    assert locator.windows[0].stopped  # StopCodeV: in attached mode this only ends the connection
    eng.evaluate("(EFL)")
    assert len(background.instances) == 1  # a background session from now on


def test_stop_session_while_attached_only_detaches(engines):
    eng, _, _ = engines()
    eng.attach(0)
    r = eng.stop()
    assert r["detached"] and eng.mode == "background"


def test_idle_timeout_never_releases_an_attached_window(engines):
    eng, _, _ = engines(idle_seconds=0.3)
    eng.on_idle_stop = lambda ops: "auto-idle-x"
    eng.attach(0)
    time.sleep(1.2)
    assert eng.running and eng.mode == "attached"


def test_a_closed_window_is_reported_plainly(engines):
    eng, locator, _ = engines()
    eng.attach(0)

    def gone(text):
        raise OSError("(-2147023174, 'The RPC server is unavailable.', None, None)")

    locator.windows[0].Command = gone
    r = eng.command("WRI 'x'")
    assert r["ok"] is False and "closed or stopped responding" in r["error_detail"]
    again = eng.evaluate("(EFL)")
    assert again["ok"] is False and "no longer connected" in again["exception"]


def test_plot_paths_must_fit_when_attached(engines, tmp_path):
    eng, _, _ = engines()
    eng.attach(0)
    eng.start_dir = str(tmp_path / ("x" * 90))
    r = plots.render(eng, "layout", None, 800)
    assert r["ok"] is False and "too long" in r["error_detail"]
