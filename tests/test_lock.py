"""Every channel installs the dependency versions in uv.lock, which CI tests (#22).

pyproject.toml gives ranges, so without a lock a new release of mcp, pydantic
or Pillow would change what users of an already-released codev-mcp run.
constraints.txt is exported from uv.lock (see CONTRIBUTING.md); the plugin
passes it to uvx and the Desktop extension carries it as constraint
dependencies.
"""

import importlib.util
import json
import re
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def runtime_closure() -> set[tuple[str, str]]:
    """(name, version) of every package codev-mcp needs at run time, from uv.lock."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    by_name: dict[str, list[dict]] = {}
    for p in lock["package"]:
        by_name.setdefault(p["name"], []).append(p)
    (root,) = by_name["codev-mcp"]
    seen: set[tuple[str, str]] = set()
    done: set[tuple[str, str, str]] = set()
    todo = list(root.get("dependencies", []))  # not root's optional-dependencies (test)
    while todo:
        dep = todo.pop()
        for p in by_name[dep["name"]]:
            seen.add((p["name"], p["version"]))
            # A dependency such as pyjwt[crypto] also brings in its extra's dependencies.
            for extra in ["", *dep.get("extra", [])]:
                if (p["name"], p["version"], extra) in done:
                    continue
                done.add((p["name"], p["version"], extra))
                todo += p.get("optional-dependencies", {}).get(extra, []) if extra else p.get("dependencies", [])
    return seen


def constraint_lines() -> list[str]:
    text = (ROOT / "constraints.txt").read_text(encoding="utf-8")
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def pins(lines: list[str]) -> set[tuple[str, str]]:
    out = set()
    for ln in lines:
        m = re.match(r"^([A-Za-z0-9._-]+)==([^\s;]+)", ln)
        assert m, f"not an exact pin: {ln!r}"
        out.add((m.group(1).lower().replace("_", "-"), m.group(2)))
    return out


def test_lock_matches_the_project_version():
    # A version bump without `uv lock` makes CI's `uv sync --locked` fail.
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    [codev] = [p for p in lock["package"] if p["name"] == "codev-mcp"]
    assert codev["version"] == project["version"]


def test_lock_covers_the_runtime_dependencies():
    names = {n for n, _ in runtime_closure()}
    assert {"mcp", "pillow", "pywin32", "pydantic"} <= names
    assert "pytest" not in names


def test_constraints_pin_exactly_the_locked_runtime_set():
    assert pins(constraint_lines()) == runtime_closure()


def test_plugin_installs_with_the_constraints():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    args = plugin["mcpServers"]["codev"]["args"]
    assert args[:2] == ["--constraints", "${CLAUDE_PLUGIN_ROOT}/constraints.txt"]


@pytest.fixture(scope="module")
def build_mcpb():
    spec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_desktop_extension_carries_the_constraints(build_mcpb, tmp_path):
    path, _ = build_mcpb.build(tmp_path)
    bundle = tomllib.loads(zipfile.ZipFile(path).read("pyproject.toml").decode())
    assert bundle["tool"]["uv"]["constraint-dependencies"] == constraint_lines()


def test_release_builds_the_extension_in_the_locked_environment():
    # build_mcpb imports the server, so it needs mcp: only the uv environment has it (0.4.0's first run failed).
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    [line] = [ln for ln in text.splitlines() if "scripts/build_mcpb.py" in ln and "--out" in ln]
    assert line.strip().startswith("uv run --frozen"), line


def test_ci_tests_the_locked_set():
    for workflow in ("ci.yml", "release.yml"):
        text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
        assert "uv sync --locked" in text, workflow
