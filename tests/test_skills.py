"""The skills in skills/ still match the server they drive.

A skill names tools, arguments and result fields in backticks. Renaming any of
them on the server leaves the skill pointing at nothing, and no other test
notices, so every backticked name is checked against the live tool list, the
tool schemas and the source.
"""

import asyncio
import re
from pathlib import Path

import pytest

from codev_mcp import server

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
SOURCE = ROOT / "src" / "codev_mcp"

SKILL_FILES = sorted(SKILLS.glob("*/SKILL.md"))

# Words a skill uses in backticks that name nothing on the server: example
# snapshot labels the agent chooses itself.
EXAMPLE_LABELS = {"baseline"}

# A lowercase name in backticks, optionally followed by ": value" (an argument
# written with its value, e.g. `qualifiers: "R"`).
NAME = re.compile(r"^([a-z][a-z0-9_]*)(?::.*)?$")


def _frontmatter(text):
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, "SKILL.md must start with a --- frontmatter block"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def _backticked(text):
    body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    return re.findall(r"`([^`\n]+)`", body)


def _schema_words(schema, out):
    """Property names, enum values and consts anywhere in a JSON schema."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                out.update(value)
            elif key == "enum" and isinstance(value, list):
                out.update(str(v) for v in value)
            elif key == "const":
                out.add(str(value))
            _schema_words(value, out)
    elif isinstance(schema, list):
        for item in schema:
            _schema_words(item, out)
    return out


@pytest.fixture(scope="module")
def tools():
    yield {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    server.engine.shutdown()


@pytest.fixture(scope="module")
def schema_words(tools):
    words = set()
    for tool in tools.values():
        _schema_words(tool.input_schema, words)
        _schema_words(tool.output_schema or {}, words)
    return words


@pytest.fixture(scope="module")
def source_strings():
    """Every quoted lowercase identifier in the server's source: result keys and values."""
    found = set()
    for path in SOURCE.glob("*.py"):
        found.update(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", path.read_text(encoding="utf-8")))
    return found


def test_there_are_skills():
    assert SKILL_FILES


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_frontmatter(path):
    fields = _frontmatter(path.read_text(encoding="utf-8"))
    assert fields.get("name") == path.parent.name
    assert re.fullmatch(r"[a-z0-9-]{1,64}", fields["name"])
    description = fields.get("description", "")
    assert 40 < len(description) <= 1024
    assert "Use when" in description, "the description should say when to reach for the skill"


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_named_skills_exist(path):
    names = {p.parent.name for p in SKILL_FILES}
    for token in _backticked(path.read_text(encoding="utf-8")):
        if token.startswith("codev-"):
            assert token in names, f"{path.parent.name} refers to a skill that does not exist: {token}"


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_tool_names_are_real_tools(path, tools, schema_words):
    """A name shaped like a tool (it starts with a tool's verb) must be a tool, or an argument such as `tolerance_sizes`."""
    verbs = {name.split("_")[0] for name in tools if "_" in name}
    for token in _backticked(path.read_text(encoding="utf-8")):
        if re.fullmatch(r"[a-z]+_[a-z0-9_]+", token) and token.split("_")[0] in verbs:
            assert token in tools or token in schema_words, f"{path.parent.name} names a tool the server does not have: {token}"


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_every_name_is_known_to_the_server(path, tools, schema_words, source_strings):
    """Arguments and result fields a skill mentions exist in a schema or the source."""
    unknown = []
    for token in _backticked(path.read_text(encoding="utf-8")):
        match = NAME.match(token)
        if not match:
            continue  # CODE V syntax such as `(EFL)` or `DLZ`, glass names, skill names
        name = match.group(1)
        if name in tools or name in schema_words or name in source_strings or name in EXAMPLE_LABELS:
            continue
        unknown.append(name)
    assert not unknown, f"{path.parent.name} mentions names the server does not know: {sorted(set(unknown))}"
