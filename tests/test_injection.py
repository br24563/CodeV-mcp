"""Tools that are not on the ask list must not pass a second CODE V command through (#20).

CODE V runs several commands joined by `;`, so a tool that puts caller text
into a command line could run anything, without the prompt `run_command`
gets. Each test sends an attack through one argument and checks that it is
refused and that nothing after the `;` reached CODE V.
"""

import pytest

from test_envelope import call, fake_server  # noqa: F401 (fixture)


def _sent(engine):
    return [c for fake in engine._com_factory.instances for c in fake.commands]


def _start(engine):
    call("start_session")
    return len(_sent(engine))


@pytest.mark.parametrize("settings", [
    "MFR 100; GO; SAV injected",
    "NRD 41; CAN; IN injected",
    "SAV injected",
    'TIT "x"; SAV injected',
    "NRD 41 ! comment",
    "IN CV_MACRO:injected",
])
def test_plot_refuses_settings_that_leave_the_option(fake_server, settings):  # noqa: F811
    seen = _start(fake_server)
    r = call("plot", kind="spot", settings=settings)
    assert r["ok"] is False and "settings" in r["error_detail"]
    assert not any("INJECTED" in c.upper() for c in _sent(fake_server)[seen:])


def test_plot_still_passes_option_sub_commands(fake_server):  # noqa: F811
    seen = _start(fake_server)
    call("plot", kind="mtf", settings="MFR 100; FLD 1..2")
    assert "MTF; MFR 100; FLD 1..2; GO" in _sent(fake_server)[seen:]


@pytest.mark.parametrize("glass", ["NBK7; SAV injected", "NBK7 ! x", "NBK7 SAV injected", "'NBK7'; IN injected"])
@pytest.mark.parametrize("tool", ["set_surface", "insert_surface"])
def test_glass_names_cannot_carry_a_command(fake_server, tool, glass):  # noqa: F811
    seen = _start(fake_server)
    args = {"surface": 1} if tool == "set_surface" else {"at": 2}
    r = call(tool, glass=glass, **args)
    assert r["ok"] is False and "glass" in r["error_detail"].lower()
    assert not any("INJECTED" in c.upper() for c in _sent(fake_server)[seen:])


@pytest.mark.parametrize("glass", ["NBK7_SCHOTT", "F15", "1.5168:64.17", "517642", "AIR", ""])
def test_ordinary_glass_names_reach_codev(fake_server, glass):  # noqa: F811
    seen = _start(fake_server)
    call("set_surface", surface=1, glass=glass)
    assert any(c.upper().startswith("GLA ") and c.upper().endswith(glass.upper() or "AIR")
               for c in _sent(fake_server)[seen:])


@pytest.mark.parametrize("path", [
    "cv_lens:cooke1; SAV injected",
    "cv_lens:cooke1 ! x",
    r'C:\lenses\a.len"; SAV "injected',
    "C:\\lenses\\a.len\nSAV injected",
    "a.len; SAV injected",
])
def test_open_lens_refuses_paths_that_carry_a_command(fake_server, path):  # noqa: F811
    seen = _start(fake_server)
    r = call("open_lens", path=path)
    assert r["ok"] is False and "path" in r["error_detail"]
    assert not any("INJECTED" in c.upper() for c in _sent(fake_server)[seen:])


@pytest.mark.parametrize("path,command", [
    ("cv_lens:cooke1", "res cv_lens:cooke1"),
    (r"C:\My Lenses\double gauss.len", r'res "C:\My Lenses\double gauss.len"'),
    ("lenses/a.seq", 'res "lenses/a.seq"'),
])
def test_open_lens_still_opens_files_and_library_lenses(fake_server, path, command):  # noqa: F811
    seen = _start(fake_server)
    call("open_lens", path=path)
    assert command in _sent(fake_server)[seen:]
