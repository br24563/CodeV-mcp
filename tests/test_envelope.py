"""Every tool returns the envelope INSTRUCTIONS promise: ok, errors and warnings, and error_detail on failure.

Tools are called through the MCP server (as a client would), against the fake
CODE V, on success and failure paths.
"""

import asyncio
import json

import pytest

from codev_mcp import build_data, doctor, reference, server
from codev_mcp.engine import CodeVEngine
from fake_codev import Factory
from test_attach import Locator
from test_parsers import BK7
from test_reference import GLASS, ONE_GLASS, PAGE


def call(tool, /, **args):
    """Call a tool over MCP and return its JSON result (plot: the summary item).

    Checks the MCP rule that a failed call is marked isError (#27): is_error is
    true exactly when the envelope's ok is false.
    """
    r = asyncio.run(server.mcp.call_tool(tool, args))
    body = r.structured_content if r.structured_content is not None else json.loads(r.content[0].text)
    assert r.is_error == (body.get("ok") is False), (tool, r.is_error, body)
    return body


def assert_envelope(name, r):
    assert isinstance(r, dict), name
    assert isinstance(r.get("ok"), bool), (name, r)
    assert isinstance(r.get("errors"), list), (name, r)
    assert isinstance(r.get("warnings"), list), (name, r)
    if not r["ok"]:
        assert isinstance(r.get("error_detail"), str) and r["error_detail"], (name, r)


@pytest.fixture
def install(tmp_path):
    root = tmp_path / "CODEV"
    help_dir = root / "help" / "optimization"
    help_dir.mkdir(parents=True)
    (help_dir / "a.html").write_text(PAGE.format(
        title="Defining General Constraints",
        body="<p>MXT sets the maximum center thickness of elements during optimization.</p>" * 3))
    (root / "glass").mkdir()
    coeffs = "".join(f"<Coefficient>{c}</Coefficient>" for c in BK7)
    (root / "glass" / "TESTCAT.xml").write_text(GLASS.format(
        glasses=ONE_GLASS.format(name="TESTBK7", avail="0", coeffs=coeffs, replacement="")))
    return root


@pytest.fixture
def fake_server(tmp_path, monkeypatch):
    """The server's engine replaced by the fake, with its own data folder and no real system checks."""
    monkeypatch.setenv("CODEV_MCP_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("CODEV_DIR", raising=False)
    monkeypatch.setenv("CODEV_REFERENCE_TOOLS", "true")  # off by default (#21); test_reference_gate covers off
    monkeypatch.setattr(build_data, "background", build_data.BackgroundBuild())
    monkeypatch.setattr(doctor, "run", lambda engine=False: [doctor.Check("python", "PASS", "fine")])
    eng = CodeVEngine(start_dir=str(tmp_path / "work"), com_factory=Factory(), locator_factory=Locator())
    monkeypatch.setattr(server, "engine", eng)
    yield eng
    eng.shutdown()
    eng.stop()


# (tool, arguments, expected ok or None when the fake's answer does not matter).
# Order matters: later calls rely on the state earlier ones left.
SCRIPT = [
    # engine-free, before anything exists
    ("session_status", {}, True),
    ("list_snapshots", {}, True),
    ("delete_snapshot", {"label": "nope"}, False),
    ("reference_status", {}, True),
    ("search_manual", {"query": "thickness"}, False),  # not built
    ("read_manual_page", {"page_id": 1}, False),
    ("lookup_glass", {"name": "TESTBK7"}, False),
    ("search_glass", {"nd": 1.5168, "vd": 64.17}, False),
    ("get_optimization_result", {}, False),
    ("get_monte_carlo_result", {"wait_s": 0}, False),
    ("get_global_search_result", {}, False),
    # engine via the fake
    ("start_session", {}, True),
    ("attach_to_window", {}, False),  # refused while a background session runs
    ("run_command", {"command": "WARN"}, True),
    ("run_command", {"command": "BOGUS"}, False),
    ("evaluate", {"expression": "(EFL)"}, True),
    ("evaluate", {"expression": "(NOTANITEM)"}, False),
    ("open_lens", {"path": "cv_lens:cooke1"}, True),
    ("get_system_summary", {}, None),
    ("get_surface_table", {}, True),
    ("get_system_data", {}, None),
    ("set_fields", {"y": [0.0, 1.0], "field_type": "object_height"}, False),  # object at infinity
    ("set_fields", {"y": [0.0, 10.0, 14.0]}, None),
    ("set_wavelengths", {"nm": [656.3, 587.6, 486.1]}, None),
    ("set_aperture", {"kind": "nao", "value": 0.1}, False),  # object at infinity
    ("set_aperture", {"kind": "epd", "value": 10.0}, None),
    ("set_surface", {"surface": 1}, False),  # nothing to change
    ("set_surface", {"surface": 1, "thickness": 2.5}, None),
    ("replace_glass", {"new": "HF1"}, False),  # neither surfaces nor old
    ("replace_glass", {"new": "HF1", "surfaces": [1]}, True),
    ("set_asphere", {"surface": 1}, False),  # nothing to change
    ("set_decenter", {"surface": 1, "tilt_alpha": 5}, False),  # the fake cannot write its lens here
    ("set_zoom", {}, False),  # nothing to change
    ("set_zoom", {"positions": 2}, False),  # the fake cannot write its lens here
    ("check_manufacturability", {"min_edge": -1}, False),
    ("check_manufacturability", {}, True),
    ("set_variables", {"changes": []}, False),
    ("set_variables", {"changes": [{"surface": 1, "parameter": "radius", "vary": True}]}, None),
    ("list_variables", {}, None),
    ("insert_surface", {"at": 2}, None),
    ("delete_surface", {"surface": 2}, None),
    ("set_stop", {"surface": 2}, None),
    ("reverse_system", {}, False),  # the fake cannot write its lens here
    ("get_mtf_through_focus", {"frequencies": [20.0], "steps": 1}, False),
    ("get_mtf_through_focus", {"frequencies": [20.0], "steps": 5}, None),
    ("list_requirements", {}, True),
    ("check_requirements", {}, False),  # none recorded
    ("set_requirements", {}, False),  # nothing to do
    ("set_requirements", {"requirements": [{"quantity": "fno", "max": 5.0}]}, True),
    ("list_requirements", {"lens": "nope"}, False),
    ("check_requirements", {}, True),
    ("compare_versions", {"snapshots": ["nope"]}, False),
    ("save_snapshot", {"label": "bad label!"}, False),  # raises inside the engine: `exception`
    ("save_snapshot", {"label": "s1"}, True),
    ("list_snapshots", {}, True),
    ("global_search", {"minutes": 0}, False),
    ("global_search", {"minutes": 1}, None),
    ("rank_versions", {"snapshots": ["nope"]}, False),
    ("rank_versions", {"snapshots": ["s1"], "include_current": True}, True),  # not rankable by the fake, which says why
    ("restore_snapshot", {"label": "nope"}, False),
    ("restore_snapshot", {"label": "s1"}, None),
    ("delete_snapshot", {"label": "s1"}, True),
    ("get_rms_spot", {}, None),
    ("get_wavefront_error", {}, None),
    ("get_field_aberrations", {}, None),
    ("get_mtf", {"frequencies": [10.0]}, None),
    ("plot", {"kind": "layout"}, None),
    ("list_tolerances", {}, None),
    ("set_tolerances", {"defaults": {"first": 1, "last": 2}}, None),
    ("delete_tolerances", {"everything": True}, None),
    ("tolerance_analysis", {"wait_s": 1}, None),
    ("monte_carlo", {"wait_s": 1}, None),
    ("optimize", {"wait_s": 1}, None),
    ("fit_test_plates", {"plates": "{tmp}/none.csv"}, False),
    ("find_catalog_lens", {"part": "1001"}, False),
    ("insert_catalog_lens", {"part": "1001", "at": 2}, False),
    ("write_handoff_report", {"path": "{tmp}/report.pdf"}, False),
    ("save_lens", {"path": "{tmp}/lens.len"}, True),
    ("start_long_command", {"command": "AUT; GO", "snapshot": False}, True),
    ("poll_long_command", {"wait_s": 1}, True),
    ("stop_long_command", {}, None),
    ("stop_session", {}, True),
    ("attach_to_window", {"pid": 99}, False),  # no such window
    ("attach_to_window", {}, True),
    ("detach_from_window", {}, True),
    ("stop_session", {}, True),
    ("session_status", {}, True),
]


def test_every_tool_returns_the_envelope(fake_server, install, tmp_path, monkeypatch):
    seen = set()
    for name, args, expect_ok in SCRIPT:
        args = {k: v.format(tmp=tmp_path.as_posix()) if isinstance(v, str) else v for k, v in args.items()}
        r = call(name, **args)
        assert_envelope(name, r)
        if expect_ok is not None:
            assert r["ok"] is expect_ok, (name, args, r)
        seen.add(name)

    # engine-free tools with reference data: failure, then build, then success
    r = call("build_reference_data", codev_dir=str(tmp_path / "missing"))
    assert_envelope("build_reference_data", r)
    assert r["ok"] is False and "CODEV_DIR" in r["error"] and r["error_detail"] == r["error"]
    r = call("build_reference_data", codev_dir=str(install), wait_seconds=30)
    assert_envelope("build_reference_data", r)
    assert r["ok"] is True and r["state"] == "done", r
    for name, args, expect_ok in [
        ("reference_status", {}, True),
        ("search_manual", {"query": "thickness"}, True),
        ("search_manual", {"query": "  "}, False),
        ("read_manual_page", {"page_id": 999999}, False),
        ("lookup_glass", {"name": "TESTBK7"}, True),
        ("lookup_glass", {"name": "NOSUCHGLASS"}, False),
        ("search_glass", {"nd": 1.5168, "vd": 64.17}, True),
        ("search_glass", {"nd": 1.5168, "vd": 64.17, "nd_tolerance": -1.0}, False),
    ]:
        r = call(name, **args)
        assert_envelope(name, r)
        assert r["ok"] is expect_ok, (name, args, r)
    page = call("search_manual", query="thickness")["results"][0]["page_id"]
    r = call("read_manual_page", page_id=page)
    assert_envelope("read_manual_page", r)
    assert r["ok"] is True
    seen |= {"build_reference_data"}

    r = call("diagnose")
    assert_envelope("diagnose", r)
    assert r["ok"] is True
    monkeypatch.setattr(doctor, "run", lambda engine=False: [doctor.Check("codev", "FAIL", "", "fix it")])
    r = call("diagnose")
    assert_envelope("diagnose", r)
    assert r["ok"] is False and "codev" in r["error_detail"]
    seen.add("diagnose")

    r = call("export_support_bundle")
    assert_envelope("export_support_bundle", r)
    assert r["ok"] is True
    seen.add("export_support_bundle")

    registered = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert seen == registered, f"not exercised: {sorted(registered - seen)}"


def test_engine_start_failure_has_the_envelope(tmp_path, monkeypatch):
    eng = CodeVEngine(start_dir=str(tmp_path / "work"), com_factory=Factory(start_error=RuntimeError("no licence")))
    monkeypatch.setattr(server, "engine", eng)
    try:
        r = call("start_session")
        assert_envelope("start_session", r)
        assert r["ok"] is False and "no licence" in r["error_detail"]
    finally:
        eng.shutdown()


def test_failure_message_comes_from_the_older_keys_which_are_kept():
    assert server._envelope({"ok": False, "error": "a"}) == {
        "ok": False, "error": "a", "errors": [], "warnings": [], "error_detail": "a"}
    r = server._envelope({"ok": False, "exception": "com_error: boom", "errors": ["Error: x"]})
    assert r["exception"] == "com_error: boom" and r["error_detail"] == "com_error: boom"
    assert server._envelope({"ok": False, "errors": ["Error: x", "Error: y", "Error: x"]})["error_detail"] == "Error: x; Error: y"
    assert server._envelope({"ok": False})["error_detail"]


def test_existing_values_are_never_changed():
    r = {"ok": False, "error_detail": "kept", "error": "other", "errors": ["e"], "warnings": ["w"], "x": 1}
    assert server._envelope(dict(r)) == r
    assert server._envelope({"ok": True, "value": 2}) == {"ok": True, "value": 2, "errors": [], "warnings": []}


def test_plot_summary_is_completed_and_images_left_alone():
    image = object()
    out = server._envelope([{"ok": True, "kind": "layout"}, image])
    assert out[0] == {"ok": True, "kind": "layout", "errors": [], "warnings": []} and out[1] is image


def test_calling_a_tool_directly_gives_the_same_envelope(fake_server):
    r = server.delete_snapshot("nope")
    assert r == {"ok": False, "error_detail": "No snapshot named 'nope'.", "errors": [], "warnings": []}
