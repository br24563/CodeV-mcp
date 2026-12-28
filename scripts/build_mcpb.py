"""Build the Claude Desktop extension (.mcpb) for the version in pyproject.toml.

    .venv\\Scripts\\python.exe scripts\\build_mcpb.py [--out dist] [--schema mcpb-manifest-v0.4.schema.json]
    .venv\\Scripts\\python.exe scripts\\build_mcpb.py --dev-wheel    # test build from this checkout

The bundle uses MCPB's ``uv`` server type (manifest 0.4): Claude Desktop
provides uv, which fetches a Python and installs the dependencies. The bundle
holds no codev-mcp source. Its ``pyproject.toml`` pins ``codev-mcp`` at this
version from PyPI, and ``src/server.py`` starts it, so Desktop runs exactly the
published package. That means the version must be on PyPI before the bundle
works, as the release workflow ensures.

The manifest's tool list is read from the server itself, so it cannot drift.
With ``--schema`` the manifest is also checked against MCPB's JSON schema
(needs ``jsonschema``).

With ``--dev-wheel`` the bundle instead carries a wheel built from this
checkout and installs codev-mcp from it, for testing unreleased changes in
Claude Desktop. Never attach a dev build to a release.

Prints the bundle's path and SHA-256 (the MCP Registry's ``fileSha256``).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/br24563/CodeV-mcp"

SERVER_PY = '''\
"""Start codev-mcp, installed by uv from PyPI (see pyproject.toml)."""

from codev_mcp.server import main

main()
'''

PYPROJECT = '''\
# Installed by Claude Desktop's uv; no build system, so this folder is not
# packaged itself. codev-mcp is pinned to the release this bundle belongs to.
[project]
name = "codev-mcp-desktop-extension"
version = "{version}"
description = "Claude Desktop extension wrapper for codev-mcp {version}"
requires-python = ">=3.11"
dependencies = ["codev-mcp=={version}"]

[tool.uv]
# The dependency versions this release was tested with (constraints.txt,
# exported from uv.lock).
constraint-dependencies = {constraints}
'''

DEV_PYPROJECT = '''\
# DEV BUILD: codev-mcp comes from the wheel in this bundle, built from a
# checkout, not from PyPI. For testing only.
[project]
name = "codev-mcp-desktop-extension"
version = "{version}"
description = "Claude Desktop extension wrapper for codev-mcp (dev build)"
requires-python = ">=3.11"
dependencies = ["codev-mcp"]

[tool.uv]
constraint-dependencies = {constraints}

[tool.uv.sources]
codev-mcp = {{ path = "wheels/{wheel}" }}
'''

LONG_DESCRIPTION = """\
codev-mcp lets Claude drive your own licensed CODE V install over its COM API: \
open and edit lenses with every change read back, run analyses (spot size, \
wavefront, MTF, distortion), optimize with typed constraints, tolerance with TOR \
and Monte Carlo, and plot.

Windows only. Needs CODE V installed with its COM server registered. Any tool \
that needs CODE V takes a licence seat, released after the idle timeout.

Searching your CODE V manual, glass and vendor lens catalogs is off by default: it sends their \
text to Claude, which Keysight's CODE V licence (EULA section 4.4) may not allow. \
Turn on the "Manual and glass tools" setting only if your licence permits it, then \
ask Claude to build the reference data (a few minutes, no licence). Ask Claude to \
run `diagnose` if something does not work. See SECURITY.md for what the agent can \
change and what leaves your machine.

Unofficial: codev-mcp is not made, endorsed or supported by Keysight Technologies \
(CODE V's owner since October 2025) or Synopsys (its previous owner). CODE V is a \
trademark of its owner."""


def constraints() -> list[str]:
    """The pins in constraints.txt, exported from uv.lock."""
    text = (ROOT / "constraints.txt").read_text(encoding="utf-8")
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _toml_list(items: list[str]) -> str:
    return "[\n" + "".join(f"    {json.dumps(i)},\n" for i in items) + "]"


def project_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def server_tools() -> list[dict]:
    sys.path.insert(0, str(ROOT / "src"))
    from codev_mcp import server

    try:
        tools = asyncio.run(server.mcp.list_tools())
    finally:
        server.engine.shutdown()
    return [{"name": t.name, "description": (t.description or "").strip().splitlines()[0]} for t in tools]


def manifest(version: str, tools: list[dict]) -> dict:
    return {
        "manifest_version": "0.4",
        "name": "codev-mcp",
        "display_name": "codev-mcp for CODE V",
        "version": version,
        "description": "Unofficial: lets Claude drive your licensed CODE V install over COM. Windows only.",
        "long_description": LONG_DESCRIPTION,
        "author": {"name": "Brendan Ryan", "url": REPO},
        "repository": {"type": "git", "url": REPO},
        "homepage": REPO,
        "documentation": f"{REPO}#readme",
        "support": f"{REPO}/issues",
        "license": "Apache-2.0",
        "keywords": ["code-v", "optical-design", "lens-design"],
        "privacy_policies": [f"{REPO}/blob/main/SECURITY.md"],
        "server": {
            "type": "uv",
            "entry_point": "src/server.py",
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", "src/server.py"],
                "env": {
                    # Ask before every call to the risky tools (Desktop has no ask hook).
                    "CODEV_REQUIRE_APPROVAL": "1",
                    "CODEV_IDLE_MINUTES": "${user_config.idle_minutes}",
                    "CODEV_MCP_DATA": "${user_config.data_folder}",
                    "CODEV_DIR": "${user_config.codev_dir}",
                    "CODEV_REFERENCE_TOOLS": "${user_config.reference_tools}",
                },
            },
        },
        "tools": tools,
        "tools_generated": False,
        "compatibility": {"platforms": ["win32"], "runtimes": {"python": ">=3.11"}},
        "user_config": {
            "idle_minutes": {
                "type": "number",
                "title": "Idle timeout (minutes)",
                "description": "Minutes without a tool call before CODE V is stopped to free the licence seat. "
                               "0 turns this off.",
                "default": 20,
                "min": 0,
                "required": False,
            },
            "data_folder": {
                "type": "directory",
                "title": "Data folder",
                "description": "Where snapshots, plots and the reference data go. Leave blank for codev-mcp in "
                               "your user folder. Not under AppData, which CODE V cannot see from here.",
                "required": False,
            },
            "codev_dir": {
                "type": "directory",
                "title": "CODE V install folder",
                "description": "Where the reference data and the vendor catalogs are read from. Leave blank to find it from CODE V's COM "
                               "registration.",
                "required": False,
            },
            "reference_tools": {
                "type": "boolean",
                "title": "Manual and glass tools",
                "description": "Off by default. Sends CODE V's manual and glass, vendor lens and test-plate catalog data to Claude, which "
                               "Keysight's CODE V licence (EULA section 4.4) may not allow. Turn on only if your "
                               "licence permits it.",
                "default": False,
                "required": False,
            },
        },
    }


def check_schema(doc: dict, schema_path: Path) -> None:
    import jsonschema

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.validators.validator_for(schema)(schema).validate(doc)


def dev_wheel() -> tuple[str, bytes]:
    """Build a wheel from this checkout: (file name, bytes)."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "build", "--wheel", "--outdir", tmp, str(ROOT)],
                       check=True, capture_output=True)
        [wheel] = Path(tmp).glob("*.whl")
        return wheel.name, wheel.read_bytes()


def build(out_dir: Path, schema: Path | None = None, dev: bool = False) -> tuple[Path, str]:
    version = project_version()
    if not re.fullmatch(r"\d+\.\d+\.\d+([a-z0-9.+-]*)?", version):
        raise SystemExit(f"unexpected version {version!r} in pyproject.toml")
    doc = manifest(version, server_tools())
    binary: dict[str, bytes] = {}
    if dev:
        wheel_name, wheel_bytes = dev_wheel()
        binary[f"wheels/{wheel_name}"] = wheel_bytes
        doc["display_name"] += " (dev build)"
        pyproject = DEV_PYPROJECT.format(version=version, wheel=wheel_name, constraints=_toml_list(constraints()))
    else:
        pyproject = PYPROJECT.format(version=version, constraints=_toml_list(constraints()))
    if schema:
        check_schema(doc, schema)
    files = {
        "manifest.json": json.dumps(doc, indent=2) + "\n",
        "pyproject.toml": pyproject,
        "src/server.py": SERVER_PY,
        "README.md": (ROOT / "README.md").read_text(encoding="utf-8"),
        "SECURITY.md": (ROOT / "SECURITY.md").read_text(encoding="utf-8"),
        "LICENSE": (ROOT / "LICENSE").read_text(encoding="utf-8"),
        "NOTICE": (ROOT / "NOTICE").read_text(encoding="utf-8"),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"codev-mcp-{version}{'-dev' if dev else ''}.mcpb"
    # Fixed timestamps and order, so the same inputs give the same bytes and SHA-256.
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        contents = {name: text.replace("\r\n", "\n").encode() for name, text in files.items()} | binary
        for name in sorted(contents):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, contents[name])
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="dist", help="output folder (default: dist)")
    ap.add_argument("--schema", type=Path, help="MCPB manifest JSON schema to validate against")
    ap.add_argument("--dev-wheel", action="store_true",
                    help="test build: install codev-mcp from a wheel of this checkout, not PyPI")
    args = ap.parse_args(argv)
    path, sha = build(Path(args.out), args.schema, args.dev_wheel)
    print(json.dumps({"path": str(path), "sha256": sha}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
