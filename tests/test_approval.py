"""CODEV_REQUIRE_APPROVAL marks exactly the risky tools as needing approval on every call."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KEY = "anthropic/requiresUserInteraction"

# Lists the tools in a fresh interpreter, since the setting is read when the tools are registered.
LIST = """
import asyncio, json
from codev_mcp import server
tools = asyncio.run(server.mcp.list_tools())
print(json.dumps({t.name: t.model_dump(by_alias=True).get("_meta") for t in tools}))
server.engine.shutdown()
"""


def tool_meta(value):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    env.pop("CODEV_REQUIRE_APPROVAL", None)
    if value is not None:
        env["CODEV_REQUIRE_APPROVAL"] = value
    out = subprocess.run([sys.executable, "-c", LIST], env=env, capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("value", ["1", "true"])
def test_on_marks_exactly_the_ask_tools(value):
    from codev_mcp.server import ASK_TOOLS

    meta = tool_meta(value)
    marked = {name for name, m in meta.items() if m and m.get(KEY) is True}
    assert marked == set(ASK_TOOLS)


@pytest.mark.parametrize("value", [None, "", "0", "${user_config.require_approval}"])
def test_off_marks_nothing(value):
    assert not any(m and KEY in m for m in tool_meta(value).values())
