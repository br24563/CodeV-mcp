"""The server's settings, all read from environment variables.

Every channel (the plugin, the Desktop Extension, a hand-written MCP config)
passes the same four user settings:

- ``CODEV_IDLE_MINUTES``  idle timeout before CODE V is stopped (default 20, 0 = off)
- ``CODEV_MCP_DATA``      data folder (default ``%USERPROFILE%\\codev-mcp``)
- ``CODEV_DIR``           CODE V install folder, where the reference data and vendor catalogs are read from
- ``CODEV_REFERENCE_TOOLS`` turn on the manual, glass and vendor catalog tools (default off; EULA §4.4)

and two advanced ones, ``CODEV_PROGID`` and ``CODEV_START_DIR``. The Desktop
Extension also sets ``CODEV_REQUIRE_APPROVAL`` (see ``server._ask_meta``).

An extension manifest passes an empty string, or sometimes the unexpanded
``${user_config.x}`` placeholder, for an option the user left blank. Both mean
"use the default", so read settings through :func:`env`, never ``os.environ``.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_IDLE_MINUTES = 20.0
DEFAULT_PROGID = "CodeV.Application"
# Where CODE V's licensing (FlexNet, Synopsys' vendor daemon) looks for its licence server.
LICENSE_VARS = ("SNPSLMD_LICENSE_FILE", "LM_LICENSE_FILE")


def env(name: str) -> str | None:
    """The setting's value, or None when it is unset, blank or an unexpanded placeholder."""
    raw = os.environ.get(name)
    if raw is None:
        return None
    value = raw.strip().strip('"').strip()
    if not value or (value.startswith("${") and value.endswith("}")):
        return None
    return value


def restore_license_env() -> list[str]:
    """Set the licence variables this process lacks from the ones stored in Windows; return their names.

    CODE V inherits this process's environment and finds its licence server
    there. Some MCP clients start servers with a trimmed environment, which
    drops the variables, and CODE V then looks for a server on this machine.
    A variable the client did pass is left alone.
    """
    restored = []
    for name in LICENSE_VARS:
        if name not in os.environ:
            value = _stored_env(name)
            if value:
                os.environ[name] = value
                restored.append(name)
    return restored


def _env_keys() -> tuple:
    """Registry keys holding the user's and the machine's variables; the user's win, as in Windows."""
    import winreg

    return ((winreg.HKEY_CURRENT_USER, "Environment"),
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))


def _stored_env(name: str) -> str | None:
    """A variable's value as Windows stores it, or None. Always None off Windows."""
    try:
        import winreg
    except ImportError:
        return None
    for hive, path in _env_keys():
        try:
            with winreg.OpenKey(hive, path) as key:
                value, _ = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        if value:
            return winreg.ExpandEnvironmentStrings(str(value))
    return None


def idle_minutes() -> tuple[float, str | None]:
    """(minutes, warning): CODEV_IDLE_MINUTES, 0 or less meaning off; a bad value gives the default."""
    raw = env("CODEV_IDLE_MINUTES")
    if raw is None:
        return DEFAULT_IDLE_MINUTES, None
    try:
        return float(raw), None
    except ValueError:
        return DEFAULT_IDLE_MINUTES, (f"CODEV_IDLE_MINUTES={raw!r} is not a number; "
                                      f"using {DEFAULT_IDLE_MINUTES:g} minutes")


def require_approval() -> bool:
    """CODEV_REQUIRE_APPROVAL: mark the risky tools as needing the user's approval on every call."""
    return _on("CODEV_REQUIRE_APPROVAL")


def _on(name: str) -> bool:
    return (env(name) or "").lower() in ("1", "true", "yes", "on")


def reference_tools() -> bool:
    """CODEV_REFERENCE_TOOLS: the tools that read what ships with CODE V are on (default off).

    Keysight's EULA (§4.4) bars using CODE V's documentation and data as
    prompt input to generative AI, and these tools send exactly that, so the
    user has to choose to turn them on.
    """
    return _on("CODEV_REFERENCE_TOOLS")


def progid() -> str:
    return env("CODEV_PROGID") or DEFAULT_PROGID


def data_dir() -> Path:
    value = env("CODEV_MCP_DATA")
    return Path(value).expanduser() if value else Path.home() / "codev-mcp"


def start_dir() -> Path:
    value = env("CODEV_START_DIR")
    return Path(value).expanduser() if value else data_dir() / "work"


def codev_dir() -> Path | None:
    value = env("CODEV_DIR")
    return Path(value).expanduser() if value else None


def under_appdata(path: Path) -> bool:
    """True if the path is under %LOCALAPPDATA% or %APPDATA%.

    Inside a packaged (MSIX) app such as the Claude desktop app, folders
    created there are redirected into the app's private store, where CODE V,
    which COM starts outside the package, cannot see them.
    """
    for var in ("LOCALAPPDATA", "APPDATA"):
        root = os.environ.get(var)
        if not root:
            continue
        try:
            path.resolve().relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            pass
    return False


def warnings() -> list[str]:
    """Problems with the current settings that a user should fix."""
    out = []
    _, idle_warning = idle_minutes()
    if idle_warning:
        out.append(idle_warning)
    for name, path in (("data folder", data_dir()), ("starting directory", start_dir())):
        if under_appdata(path):
            out.append(f"The {name} {path} is under %LOCALAPPDATA% or %APPDATA%. Inside the Claude desktop app "
                       "Windows redirects it where CODE V cannot see it; choose a folder elsewhere.")
    folder = codev_dir()
    if folder is not None and not folder.is_dir():
        out.append(f"The CODE V install folder {folder} does not exist; the reference build will fail.")
    return out
