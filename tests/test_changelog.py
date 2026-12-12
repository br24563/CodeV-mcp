"""CHANGELOG.md covers every release, and a release's notes come from its entry (#24)."""

import importlib.util
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASED = ["0.1.0", "0.2.0", "0.2.1", "0.3.0"]


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def headings() -> list[str]:
    return re.findall(r"^## \[([^\]]+)\]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)


@pytest.fixture(scope="module")
def release_notes():
    spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release_notes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_release_and_the_current_version_has_an_entry():
    found = headings()
    assert found[0] == "Unreleased"
    assert set(RELEASED) | {version()} <= set(found)


def test_entries_are_newest_first_and_dated():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    dated = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})$", text, re.M)
    versions = [tuple(map(int, v.split("."))) for v, _ in dated]
    assert versions == sorted(versions, reverse=True) and len(dated) == len(headings()) - 1


def test_notes_are_the_versions_entry_plus_install_lines(release_notes):
    notes = release_notes.notes("0.3.0")
    assert "Turn on the \"Manual and glass tools\" setting" in notes or "CODEV_REFERENCE_TOOLS" in notes
    assert "## [0.2.1]" not in notes and "## [0.3.0]" not in notes  # only the body, only this entry
    assert "codev-mcp-0.3.0.mcpb" in notes and "https://pypi.org/project/codev-mcp/0.3.0/" in notes
    assert "not affiliated with Keysight" in notes


def test_notes_for_a_version_with_no_entry_fail(release_notes):
    with pytest.raises(SystemExit):
        release_notes.notes("9.9.9")


def test_release_workflow_uses_the_changelog():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "scripts/release_notes.py" in text and "--notes-file" in text


def test_readme_states_support_and_versions():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    section = text.split("\n## Support", 1)[1].split("\n## ", 1)[0]
    for phrase in ("two latest CODE V releases", "Windows 10 and 11", "best effort", "consulting", "CHANGELOG.md"):
        assert phrase in section, phrase
