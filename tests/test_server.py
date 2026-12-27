"""The MCP surface: tool list, annotations, and that importing starts nothing."""

import asyncio

import pytest

from codev_mcp import server

READ_ONLY = {
    "session_status", "evaluate", "get_system_summary", "get_surface_table", "list_variables",
    "get_rms_spot", "get_wavefront_error", "get_field_aberrations", "get_mtf", "get_mtf_through_focus", "reference_status",
    "search_manual", "read_manual_page", "lookup_glass", "search_glass", "list_snapshots",
    "poll_long_command", "get_optimization_result", "get_system_data", "tolerance_analysis",
    "list_tolerances", "diagnose", "list_requirements", "check_requirements",
}
DESTRUCTIVE = {
    "run_command", "open_lens", "save_lens", "stop_session", "set_surface", "set_variables",
    "delete_surface", "set_stop", "restore_snapshot", "delete_snapshot", "start_long_command", "optimize",
    "set_fields", "set_wavelengths", "set_aperture", "set_tolerances", "delete_tolerances", "set_requirements",
    "replace_glass", "set_asphere", "set_decenter", "reverse_system", "set_zoom",
}


@pytest.fixture(scope="module")
def tools():
    yield {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    server.engine.shutdown()


def test_tool_count(tools):
    assert len(tools) == 60


def test_every_tool_is_annotated(tools):
    for name, tool in tools.items():
        a = tool.annotations
        assert a is not None, name
        assert a.open_world_hint is False, name
        assert a.read_only_hint == (name in READ_ONLY), name
        if name not in READ_ONLY:
            assert a.destructive_hint == (name in DESTRUCTIVE), name


def test_importing_the_server_does_not_start_codev():
    assert server.engine.running is False


def test_every_tool_has_a_description(tools):
    for name, tool in tools.items():
        assert tool.description and len(tool.description) > 40, name
