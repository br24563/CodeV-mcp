"""Checks on caller text that tools outside the ask list put into a CODE V command.

CODE V runs several commands joined by `;`, and `!` starts a comment, so
text placed in a command line could add a command of its own and skip the
prompt that `run_command` gets. Each check returns an error message, or
None when the text is safe to send.
"""

from __future__ import annotations

import re

# NAME, NAME_CATALOG, a glass code such as 517642 or 517.642, or a model
# glass such as 1.5168:64.17; optionally in single quotes.
_GLASS = re.compile(r"^'?[A-Za-z0-9][A-Za-z0-9_.:+-]{0,39}'?$")

# A CODE V library reference such as cv_lens:cooke1.
LIBRARY_REF = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*:[A-Za-z0-9_.-]+$")

# A plot sub-command: a command word and plain arguments (numbers, words,
# ranges such as S1..5 or F1, signs and commas). No quotes, paths, comments,
# macro variables or parentheses.
_SUB_COMMAND = re.compile(r"^([A-Za-z]{2,5})((?:\s+[A-Za-z0-9.,+-]+)*)$")

# Words that end or leave the plot option, or act outside the lens: running
# macros, reading or writing files, redirecting output, changing graphics.
_NOT_IN_PLOT = {
    "GO", "CAN", "END", "EXI", "EXIT", "QUI", "QUIT", "IN", "RUN", "SAV", "RES", "DEL", "OUT",
    "GRA", "WGF", "GCV", "BAT", "SYS", "SET", "WRI", "EVA", "BUF", "CMD", "LIB",
}


def one_line(text: str) -> tuple[str | None, str | None]:
    """The command text as one line, or an error message.

    CODE V runs only the first line of a command text and ignores the rest
    without an error, so lines are joined with ``;`` as if each had been typed
    on its own: ``!`` comments are dropped and a final ``&`` continues the
    line. Text without a line break is returned as it is.
    """
    if "\n" not in text and "\r" not in text:
        return text, None
    joined = ""
    continues = False
    for line in text.splitlines():
        quote = None
        for i, ch in enumerate(line):
            if quote:
                quote = None if ch == quote else quote
            elif ch in "\"'":
                quote = ch
            elif ch == "!":
                line = line[:i]
                break
        if quote:
            return None, (f"The line {line.strip()!r} has a quote ({quote}) that is not closed before the line break. "
                          "CODE V reads a quoted text on one line only.")
        line = line.strip()
        more = line.endswith("&")
        line = line.rstrip("&").rstrip() if more else line.strip("; \t")
        if line:
            joined += ("" if not joined else " " if continues else "; ") + line
            continues = more
    return joined, None


def glass_error(name: str) -> str | None:
    stripped = name.strip()
    if stripped == "" or _GLASS.match(stripped):
        return None
    return (f"Glass {name!r} is not a glass name. Give one name such as NBK7 or NBK7_SCHOTT, a glass code such as "
            "517642, or a model glass such as 1.5168:64.17, with no spaces, ';' or '!'.")


def lens_target(path: str) -> tuple[str | None, str | None]:
    """The argument for ``RES``, or an error message."""
    if any(ch in path for ch in '";!\r\n'):
        return None, (f"The path {path!r} contains a character CODE V would read as part of a command "
                      "(\", ;, ! or a line break). Rename the file, or open it with run_command.")
    if LIBRARY_REF.match(path.strip()):
        return path.strip(), None
    if ":" in path and not re.match(r"^[A-Za-z]:[\\/]", path):
        return None, (f"The path {path!r} is neither a file path nor a library reference such as cv_lens:cooke1.")
    return f'"{path}"', None


def plot_settings_error(settings: str) -> str | None:
    for part in (p.strip() for p in settings.strip().strip(";").split(";")):
        m = _SUB_COMMAND.match(part)
        if not m:
            return (f"Plot settings {part!r} are not a plain option sub-command (a command word and numbers or "
                    "words, e.g. MFR 100 or NRD 41). Quotes, paths, '!' and parentheses are not accepted.")
        if m.group(1).upper() in _NOT_IN_PLOT:
            return (f"Plot settings may only set the plot's own options; {m.group(1).upper()} would end the option "
                    "or act outside it. Use run_command for anything else.")
    return None
