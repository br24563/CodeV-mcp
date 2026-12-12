"""A failed tool call is marked isError, as the MCP spec says, and keeps its envelope (#27).

The spec reports tool execution errors "in tool results with isError: true".
Clients and audit logs that key on it would otherwise show failed CODE V calls
as successes. The envelope stays the content, so an agent still reads
error_detail.
"""

import asyncio
import json

from codev_mcp import server
from test_envelope import fake_server  # noqa: F401 (fixture)


def raw(tool, **args):
    return asyncio.run(server.mcp.call_tool(tool, args))


def test_a_failed_call_is_marked_and_keeps_its_envelope(fake_server):  # noqa: F811
    r = raw("delete_snapshot", label="nope")
    assert r.is_error is True
    assert r.structured_content["ok"] is False and r.structured_content["error_detail"]
    assert json.loads(r.content[0].text)["error_detail"] == r.structured_content["error_detail"]


def test_a_successful_call_is_not_marked(fake_server):  # noqa: F811
    r = raw("session_status")
    assert not r.is_error and r.structured_content["ok"] is True


def test_a_failed_plot_is_marked_with_its_summary_first(fake_server):  # noqa: F811
    raw("start_session")
    r = raw("plot", kind="spot", settings="SAV x")
    assert r.is_error is True
    summary = json.loads(r.content[0].text)
    assert summary["ok"] is False and "settings" in summary["error_detail"]
