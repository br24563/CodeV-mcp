"""Check a codev-mcp install and say how to fix what is wrong.

    codev-mcp-doctor            # checks that need no CODE V session
    codev-mcp-doctor --engine   # also starts CODE V once (takes a licence seat)
    codev-mcp-doctor --json     # machine-readable

Exit code 1 if any check fails (or warns, with --strict).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from codev_mcp import settings

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"
PROGID_DEFAULT = "CodeV.Application"


@dataclass
class Check:
    name: str
    status: str
    detail: str
    remedy: str = ""


# -- individual checks -----------------------------------------------------------


def check_python() -> Check:
    v = sys.version_info
    ok = v >= (3, 11)
    return Check("python", PASS if ok else FAIL, f"{platform.python_version()} at {sys.executable}",
                 "" if ok else "Use Python 3.11 or later.")


def check_platform() -> Check:
    ok = sys.platform == "win32"
    return Check("platform", PASS if ok else FAIL, platform.platform(),
                 "" if ok else "CODE V's COM API is Windows-only.")


def check_packages() -> list[Check]:
    out = []
    from importlib import metadata

    def version(dist: str) -> str | None:
        try:
            return metadata.version(dist)
        except metadata.PackageNotFoundError:
            return None

    mcp = version("mcp")
    major_minor = tuple(int(p) for p in (mcp or "0.0").split(".")[:2])
    ok = mcp is not None and (2, 3) <= major_minor < (3, 0)
    out.append(Check("package: mcp", PASS if ok else FAIL, mcp or "not installed",
                     "" if ok else 'Install a supported SDK: pip install "mcp>=2.3,<3".'))
    try:
        import win32com.client  # noqa: F401

        out.append(Check("package: pywin32", PASS, version("pywin32") or "installed"))
    except ImportError:
        out.append(Check("package: pywin32", FAIL, "not importable", "pip install pywin32"))
    pil = version("pillow")
    out.append(Check("package: pillow", PASS if pil else FAIL, pil or "not installed",
                     "" if pil else "pip install pillow (needed by the plot tool)."))
    return out


def com_registrations(progid: str) -> list[dict]:
    """Every registration of the ProgID's COM server, per-user first (that one wins)."""
    try:
        import winreg
    except ImportError:
        return []
    found = []
    for hive, hive_name in ((winreg.HKEY_CURRENT_USER, "per-user"), (winreg.HKEY_LOCAL_MACHINE, "machine-wide")):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            def read(sub: str) -> str | None:
                try:
                    with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | view) as key:
                        return winreg.QueryValue(key, None)
                except OSError:
                    return None

            clsid = read(rf"Software\Classes\{progid}\CLSID")
            if not clsid:
                continue
            exe = read(rf"Software\Classes\CLSID\{clsid}\LocalServer32")
            if exe:
                path = exe.strip().strip('"').split('"')[0]
                entry = {"scope": hive_name, "clsid": clsid, "server": path, "exists": Path(path).is_file()}
                if entry not in found:
                    found.append(entry)
    return found


def check_com(progid: str) -> list[Check]:
    regs = com_registrations(progid)
    if not regs:
        return [Check("CODE V COM registration", FAIL, f"{progid} is not registered",
                      "Install CODE V, or set CODEV_PROGID if your install registers a different name.")]
    active = regs[0]
    status = PASS if active["exists"] else FAIL
    detail = f"{progid} -> {active['server']} ({active['scope']})"
    checks = [Check("CODE V COM registration", status, detail,
                    "" if active["exists"] else "The registered server is missing; repair or reinstall CODE V.")]
    others = [r for r in regs[1:] if r["server"].lower() != active["server"].lower()]
    if others:
        listed = "; ".join(f"{r['server']} ({r['scope']}{'' if r['exists'] else ', missing'})" for r in others)
        stale = any(not r["exists"] for r in others)
        checks.append(Check("other registrations", WARN if stale else INFO, listed,
                            "A registration points at a CODE V that is no longer installed. It is unused while "
                            "the per-user one exists, but would break COM if that were removed; reinstalling "
                            "or repairing CODE V fixes it." if stale else
                            "The per-user registration wins, so the server drives the install above."))
    return checks


def check_installs() -> Check:
    installs = sorted(str(p.parent) for p in Path("C:/").glob("CODEV*/cvgui.exe"))
    if not installs:
        return Check("CODE V installs", WARN, "none found under C:\\CODEV*",
                     "Fine if CODE V is installed elsewhere; set CODEV_DIR for the reference build.")
    return Check("CODE V installs", INFO, ", ".join(installs))


def appdata_redirected() -> str | None:
    """The package whose private store receives this process's new %LOCALAPPDATA% folders.

    Checked by experiment: a uniquely named folder is created and looked for
    in the Packages folder under %LOCALAPPDATA%, then removed. The package-identity API
    (GetCurrentPackageFullName) misses this case: child processes of the Claude
    desktop app report no package, yet their AppData writes are redirected.
    """
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    probe = Path(local) / f"codev-mcp-doctor-probe-{os.getpid()}"
    try:
        probe.mkdir(exist_ok=True)
        hits = list(Path(local, "Packages").glob(f"*/LocalCache/Local/{probe.name}"))
        return hits[0].parts[-4] if hits else None
    except OSError:
        return None
    finally:
        try:
            probe.rmdir()
        except OSError:
            pass


def _under(path: Path, root: str | None) -> bool:
    if not root:
        return False
    try:
        path.resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def check_folders() -> list[Check]:
    from codev_mcp import paths

    start = settings.start_dir()
    data = paths.data_dir()
    checks = []
    pkg = appdata_redirected()
    if pkg:
        checks.append(Check("AppData redirection", INFO, f"new %LOCALAPPDATA% folders go to the private store of {pkg}"))
    redirected = [str(p) for p in (start, data)
                  if _under(p, os.environ.get("LOCALAPPDATA")) or _under(p, os.environ.get("APPDATA"))]
    if redirected:
        status = FAIL if pkg else WARN
        checks.append(Check("folder location", status, "under %LOCALAPPDATA% or %APPDATA%: " + ", ".join(redirected),
                            "Inside a packaged app such as the Claude desktop app these folders are redirected "
                            "where CODE V cannot see them. Point CODEV_MCP_DATA / CODEV_START_DIR elsewhere."))
    if redirected and pkg:
        return checks  # do not create folders where CODE V cannot see them
    try:
        start.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=start, prefix="doctor-", delete=True):
            pass
        checks.append(Check("working folder", PASS, str(start)))
    except OSError as exc:
        checks.append(Check("working folder", FAIL, f"{start}: {exc}", "Make it writable or set CODEV_START_DIR."))
    return checks


def check_reference() -> Check:
    from codev_mcp import reference

    st = reference.status()
    if st.get("damaged"):
        return Check("reference data", WARN, f"damaged ({st['database']})",
                     "Build it again with the build_reference_data tool or codev-mcp-build-data; until then manual "
                     "search and glass lookup are unavailable.")
    if not st.get("built"):
        return Check("reference data", WARN, f"not built ({st['database']})",
                     "Use the build_reference_data tool or run codev-mcp-build-data; until then manual search and "
                     "glass lookup are unavailable.")
    return Check("reference data", PASS,
                 f"{st.get('manual_pages', 0)} manual pages, {st.get('glasses', 0)} glasses; built {st.get('built_at')} "
                 f"from {st.get('install_dir')} ({st['database']})")


def com_launched_codev() -> int | None:
    """How many cvgui.exe processes COM started (-Embedding), or None if unknown."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "@(Get-CimInstance Win32_Process -Filter \"Name='cvgui.exe'\" | "
             "Where-Object { $_.CommandLine -match 'Embedding' }).Count"],
            capture_output=True, text=True, timeout=30)
        return int(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def check_processes() -> Check:
    n = com_launched_codev()
    if n is None:
        return Check("background CODE V processes", INFO, "could not count")
    if n <= 2:
        return Check("background CODE V processes", PASS, f"{n} running")
    return Check("background CODE V processes", WARN, f"{n} COM-launched CODE V sessions running",
                 "Each codev-mcp server runs at most one. If no server is in use, these are left over and may hold "
                 "licence seats; see the README for how to stop them.")


def check_orphans() -> Check:
    """CODE V sessions left running by a codev-mcp server that has stopped (see orphans.py)."""
    from codev_mcp import orphans

    try:
        found = orphans.find()
    except Exception as exc:  # report, never fail the doctor
        return Check("leftover CODE V sessions", INFO, f"could not check: {exc}")
    pids = [p["pid"] for e in found for p in e["running"]]
    unproven = [p["pid"] for e in found for p in e["unproven"]]
    if unproven and not pids:
        return Check("leftover CODE V sessions", WARN,
                     f"CODE V processes {unproven} may have been left by a codev-mcp server of version 0.5.0 or "
                     "earlier, or may be your own, so codev-mcp does not end them",
                     "If they have no window and no script of yours uses them, end those cvgui.exe processes in Task "
                     "Manager to free their licence seats.")
    if not pids:
        return Check("leftover CODE V sessions", PASS, "none")
    return Check("leftover CODE V sessions", WARN,
                 f"CODE V processes {pids} were started by a codev-mcp server that has stopped; "
                 "they may hold licence seats",
                 "The next codev-mcp server to start ends them. To free the seats now, end those "
                 "cvgui.exe processes in Task Manager.")


def check_settings() -> Check:
    from codev_mcp.engine import _idle_seconds_from_env

    idle = _idle_seconds_from_env()
    progid = settings.env("CODEV_PROGID") or PROGID_DEFAULT
    detail = f"progid {progid}; idle timeout " + (f"{idle / 60:g} min" if idle else "off")
    problems = settings.warnings()
    if problems:
        return Check("settings", WARN, detail + "; " + " ".join(problems),
                     "Change the setting in the extension or plugin settings, or the environment variable.")
    return Check("settings", INFO, detail)


def check_engine() -> Check:
    """Start CODE V once, the way the server does, and stop it."""
    from codev_mcp.engine import CodeVEngine

    print("Starting CODE V; if the licence server cannot be reached this can take a few minutes...",
          file=sys.stderr, flush=True)
    eng = CodeVEngine(idle_seconds=None)
    try:
        r = eng.start()
        if not r["ok"]:
            # CODE V's own messages (e.g. the licence error naming the version) say the most.
            codev = "; ".join(r.get("errors", []))
            detail = codev or r.get("exception", "")
            licence = "license" in detail.lower() or "licence" in detail.lower()
            return Check("engine start", FAIL, detail,
                         "No licence was available for this CODE V version: check the licence server and that it "
                         "serves this version, or point COM at an install you are licensed for."
                         if licence else
                         "A COM error at start usually means the working folder is not visible to CODE V "
                         "(see 'folder location').")
        return Check("engine start", PASS, f"CODE V {r['version']}, events {'on' if r['events_attached'] else 'off'}")
    finally:
        eng.shutdown()
        eng.stop()


def run(engine: bool = False) -> list[Check]:
    checks = [check_python(), check_platform(), *check_packages()]
    if sys.platform == "win32":
        progid = settings.env("CODEV_PROGID") or PROGID_DEFAULT
        checks += [*check_com(progid), check_installs(), *check_folders(), check_reference(),
                   check_processes(), check_orphans(), check_settings()]
        if engine:
            checks.append(check_engine())
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="codev-mcp-doctor", description=__doc__.splitlines()[0])
    ap.add_argument("--engine", action="store_true", help="also start CODE V once (takes a licence seat)")
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    args = ap.parse_args(argv)
    checks = run(engine=args.engine)
    if args.json:
        print(json.dumps([asdict(c) for c in checks], indent=2))
    else:
        width = max(len(c.name) for c in checks)
        for c in checks:
            print(f"{c.status:<5} {c.name:<{width}}  {c.detail}")
            if c.remedy and c.status in (WARN, FAIL):
                print(f"{'':<5} {'':<{width}}  -> {c.remedy}")
    bad = {FAIL, WARN} if args.strict else {FAIL}
    return 1 if any(c.status in bad for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
