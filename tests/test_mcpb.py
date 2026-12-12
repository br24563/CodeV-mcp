"""The Desktop extension bundle: contents, manifest, and reproducible bytes."""

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def build_mcpb():
    spec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bundle_contents_and_manifest(build_mcpb, tmp_path):
    path, sha = build_mcpb.build(tmp_path / "a")
    version = build_mcpb.project_version()
    assert path.name == f"codev-mcp-{version}.mcpb"
    z = zipfile.ZipFile(path)
    assert set(z.namelist()) == {"manifest.json", "pyproject.toml", "src/server.py", "README.md",
                                 "SECURITY.md", "LICENSE", "NOTICE"}
    m = json.loads(z.read("manifest.json"))
    assert m["manifest_version"] == "0.4" and m["version"] == version
    assert m["server"]["type"] == "uv" and m["compatibility"]["platforms"] == ["win32"]
    assert f'"codev-mcp=={version}"' in z.read("pyproject.toml").decode()
    env = dict(m["server"]["mcp_config"]["env"])
    assert env.pop("CODEV_REQUIRE_APPROVAL") == "1"
    assert set(env) == {"CODEV_IDLE_MINUTES", "CODEV_MCP_DATA", "CODEV_DIR", "CODEV_REFERENCE_TOOLS"}
    assert {v.removeprefix("${user_config.").removesuffix("}") for v in env.values()} == set(m["user_config"])
    names = [t["name"] for t in m["tools"]]
    assert len(names) == 48 and "diagnose" in names and "build_reference_data" in names
    assert "Keysight" in m["long_description"]


def test_description_says_the_manual_and_glass_tools_start_off(build_mcpb):
    # Off by default since 0.3.0 (#21): the description must not tell users to build the reference data first.
    text = build_mcpb.LONG_DESCRIPTION
    assert "Manual and glass tools" in text and "off by default" in text and "4.4" in text
    assert "run `build_reference_data` once" not in text


def test_bundle_is_reproducible(build_mcpb, tmp_path):
    _, sha1 = build_mcpb.build(tmp_path / "a")
    _, sha2 = build_mcpb.build(tmp_path / "b")
    assert sha1 == sha2
