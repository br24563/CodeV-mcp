"""Build the local reference database from your own CODE V install.

    codev-mcp-build-data            # or: python -m codev_mcp.build_data

or, from inside Claude, the ``build_reference_data`` tool, which runs the same
build in a background thread (:data:`background`).

Indexes the HTML help for full-text search and loads the glass catalogs into
one SQLite file. Nothing vendor-derived ships with this package; the database
is written under ~/codev-mcp (see paths.py) and stays on your machine. No CODE V session
is started and no licence is used.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
import threading
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from codev_mcp.reference import SCHEMA_VERSION, build_path, find_install_dir

# Fraunhofer lines, micrometres
LAMBDA_D, LAMBDA_F, LAMBDA_C = 0.5875618, 0.4861327, 0.6562725

_BLOCK_TAGS = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "table", "pre"}
_SKIP_TAGS = {"script", "style", "noscript"}


class _PageText(HTMLParser):
    """Pull the title and the text of ``<div id="page_content">`` from a help page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.parts: list[str] = []
        self._in_title = False
        self._depth = 0  # >0 while inside page_content
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in _SKIP_TAGS:
            self._skip += 1
        if self._depth:
            if tag == "div":
                self._depth += 1
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")
            elif tag == "td":
                self.parts.append("  ")
        elif tag == "div" and dict(attrs).get("id") == "page_content":
            self._depth = 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        if self._depth and tag == "div":
            self._depth -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._depth and not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        text = "".join(self.parts).replace("\xa0", " ")
        text = re.sub(r"[ \t]+", " ", text)
        return re.sub(r"\s*\n\s*", "\n", text).strip()


def build_manual(con: sqlite3.Connection, help_dir: Path) -> dict:
    con.executescript(
        """
        DROP TABLE IF EXISTS pages;
        DROP TABLE IF EXISTS pages_fts;
        CREATE TABLE pages (id INTEGER PRIMARY KEY, section TEXT, path TEXT, title TEXT, body TEXT);
        CREATE VIRTUAL TABLE pages_fts USING fts5(
            title, body, content='pages', content_rowid='id', tokenize='porter unicode61'
        );
        """
    )
    count = skipped = 0
    for section_dir in sorted(p for p in help_dir.iterdir() if p.is_dir()):
        for page in sorted(section_dir.glob("*.html")):
            parser = _PageText()
            try:
                parser.feed(page.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                skipped += 1
                continue
            body = parser.text()
            if len(body) < 40:  # navigation stubs and empty pages
                skipped += 1
                continue
            con.execute(
                "INSERT INTO pages (section, path, title, body) VALUES (?, ?, ?, ?)",
                (section_dir.name, f"{section_dir.name}/{page.name}", parser.title.strip(), body),
            )
            count += 1
    con.execute("INSERT INTO pages_fts (rowid, title, body) SELECT id, title, body FROM pages")
    return {"pages": count, "skipped": skipped}


# -- glass ------------------------------------------------------------------


def _index(equation: str, c: list[float], lam: float) -> float | None:
    """Refractive index at ``lam`` micrometres, for the equation forms we know."""
    try:
        l2 = lam * lam
        if "Sellmeier" in equation and "Standard" not in equation:
            # n^2 - 1 = sum K_i l^2 / (l^2 - L_i), coefficients stored K1, L1, K2, L2, ...
            n2 = 1.0 + sum(c[i] * l2 / (l2 - c[i + 1]) for i in range(0, len(c) - 1, 2))
        elif "Laurent" in equation:
            # n^2 = A0 + A1 l^2 + A2 l^-2 + A3 l^-4 + A4 l^-6 + ...
            n2 = c[0] + c[1] * l2 + sum(c[i] * l2 ** -(i - 1) for i in range(2, len(c)))
        else:
            return None
        return math.sqrt(n2) if n2 > 1.0 else None
    except (ZeroDivisionError, IndexError, ValueError, OverflowError):
        return None


def _from_code(code: str) -> tuple[float | None, float | None]:
    """nd and Vd from a six-digit glass code such as 517642."""
    digits = re.sub(r"\D", "", code or "")
    if len(digits) != 6:
        return None, None
    return 1.0 + int(digits[:3]) / 1000.0, int(digits[3:]) / 10.0


def _num(text: str | None) -> float | None:
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _cte_factor(text: str | None) -> float | None:
    """Catalogs write the CTE factor as ``10e-6`` meaning 10^-6, not 1e-5."""
    m = re.fullmatch(r"\s*10[eE]-(\d+)\s*", text or "")
    return 10.0 ** -int(m.group(1)) if m else _num(text)


def build_glass(con: sqlite3.Connection, glass_dir: Path) -> dict:
    con.executescript(
        """
        DROP TABLE IF EXISTS glasses;
        CREATE TABLE glasses (
            catalog TEXT, name TEXT, glass_code TEXT, nd REAL, vd REAL, index_source TEXT,
            equation TEXT, coefficients TEXT, wl_low_nm REAL, wl_high_nm REAL,
            availability_code TEXT, replacement TEXT, cte REAL, cte_range TEXT,
            properties TEXT
        );
        CREATE INDEX glasses_name ON glasses (name COLLATE NOCASE);
        CREATE INDEX glasses_nd ON glasses (nd);
        """
    )
    stats = {"catalogs": 0, "glasses": 0, "index_computed": 0, "index_from_code": 0, "index_unknown": 0}
    for path in sorted(glass_dir.glob("*.xml")):
        root = ET.parse(path).getroot()
        catalog = root.findtext("Name") or path.stem
        stats["catalogs"] += 1
        for g in root.iter("Glass"):
            equation = g.findtext("EquationType") or ""
            coeffs = [float(x.text) for x in g.iter("Coefficient") if x.text]
            code = g.findtext("NumericName") or ""
            code_nd, code_vd = _from_code(code)

            nd = vd = None
            source = "unknown"
            n_d, n_f, n_c = (_index(equation, coeffs, lam) for lam in (LAMBDA_D, LAMBDA_F, LAMBDA_C))
            if n_d and n_f and n_c and n_f != n_c:
                calc_vd = (n_d - 1.0) / (n_f - n_c)
                # Trust the computed value only where it agrees with the catalog's
                # own glass code; otherwise the equation form was not what we assumed.
                if code_nd is None or (abs(n_d - code_nd) < 0.0015 and abs(calc_vd - code_vd) < 0.2):
                    nd, vd, source = n_d, calc_vd, "computed" if code_nd is not None else "computed, unchecked"
            if nd is None and code_nd is not None:
                nd, vd, source = code_nd, code_vd, "glass code"
            key = "index_computed" if source.startswith("computed") else (
                "index_from_code" if source == "glass code" else "index_unknown"
            )
            stats[key] += 1

            cte = g.find("LowCTE")
            if cte is None:
                cte = g.find("HighCTE")
            cte_value = cte_range = None
            if cte is not None:
                value, factor = _num(cte.findtext("Value")), _cte_factor(cte.findtext("ExpansionCoeffFactor"))
                if value is not None and factor is not None:
                    cte_value = value * factor
                    cte_range = f"{cte.findtext('LowerTemperatureLimit')} to {cte.findtext('UpperTemperatureLimit')} C"
            props = {
                p.findtext("Name"): _num(p.findtext("Value"))
                for p in g.iter("Property")
                if _num(p.findtext("Value"))  # catalogs store 0 for "not given"
            }
            con.execute(
                "INSERT INTO glasses VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    catalog, g.findtext("GlassName"), code, nd, vd, source, equation,
                    json.dumps(coeffs), _num(g.findtext("LowWavelength")), _num(g.findtext("HighWavelength")),
                    g.findtext("Availability"), g.findtext("ReplacementGlass"), cte_value, cte_range,
                    json.dumps(props),
                ),
            )
            stats["glasses"] += 1
    return stats


def build_availability(con: sqlite3.Connection) -> dict:
    """Read the glass availability-code table from the indexed manual page.

    Kept out of the source so no vendor text is committed; it comes from the
    user's own help files like everything else here.
    """
    con.executescript(
        "DROP TABLE IF EXISTS availability;"
        "CREATE TABLE availability (code TEXT PRIMARY KEY, meaning TEXT);"
    )
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'pages'").fetchone():
        return {"codes": 0, "note": "manual not indexed"}
    row = con.execute(
        "SELECT body FROM pages WHERE title LIKE '%Availability Codes%' ORDER BY length(body) LIMIT 1"
    ).fetchone()
    if not row:
        return {"codes": 0, "note": "availability page not found"}
    lines = [s.strip() for s in row[0].splitlines() if s.strip()]
    try:
        start = lines.index("Definition") + 1
    except ValueError:
        return {"codes": 0, "note": "availability table not recognised"}
    pairs = []
    for code, meaning in zip(lines[start::2], lines[start + 1 :: 2]):
        if not code.isdigit():
            break
        pairs.append((code, meaning))
    con.executemany("INSERT OR REPLACE INTO availability VALUES (?, ?)", pairs)
    return {"codes": len(pairs)}


def build(install_dir: Path, out: Path, on_phase=None) -> dict:
    """Build the database at ``out``; ``on_phase(name)`` is told as each part starts."""
    phase = on_phase or (lambda name: None)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    report: dict = {"install_dir": str(install_dir), "database": str(out)}
    try:
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        help_dir, glass_dir = install_dir / "help", install_dir / "glass"
        phase("manual")
        report["manual"] = build_manual(con, help_dir) if help_dir.is_dir() else "help folder not found; skipped"
        phase("glass")
        report["glass"] = build_glass(con, glass_dir) if glass_dir.is_dir() else "glass folder not found; skipped"
        phase("availability")
        report["availability"] = build_availability(con)
        meta = {
            "schema": str(SCHEMA_VERSION),
            "install_dir": str(install_dir),
            "built": time.strftime("%Y-%m-%d %H:%M:%S"),
            "report": json.dumps(report),
        }
        con.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
        con.commit()
    finally:
        con.close()
    _replace(tmp, out)
    return report


def _replace(tmp: Path, out: Path, tries: int = 20) -> None:
    """Move the new database into place; a reader holding it open on Windows makes this fail briefly."""
    for i in range(tries):
        try:
            tmp.replace(out)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.25)


class BackgroundBuild:
    """One build at a time in a background thread, for the ``build_reference_data`` tool.

    The build reads only the user's own help and glass files: no CODE V session,
    no licence seat. It takes a few minutes, so the tool starts it and returns,
    and later calls (or ``reference_status``) report its progress.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict = {"state": "not started"}
        self._t0 = 0.0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, install_dir: Path, out: Path) -> dict:
        with self._lock:
            if self.running:
                return {**self.status(), "started": False, "note": "A build is already running."}
            self._t0 = time.monotonic()
            self._state = {"state": "running", "phase": "starting", "install_dir": str(install_dir),
                           "database": str(out), "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            self._thread = threading.Thread(target=self._run, args=(install_dir, out),
                                            name="codev-mcp-reference-build", daemon=True)
            self._thread.start()
        return {**self.status(), "started": True}

    def _run(self, install_dir: Path, out: Path) -> None:
        def on_phase(name: str) -> None:
            self._state["phase"] = name

        try:
            report = build(install_dir, out, on_phase)
            self._state = {**self._state, "state": "done", "report": report}
        except Exception as exc:  # reported to the caller, never raised in the thread
            self._state = {**self._state, "state": "failed", "error": f"{type(exc).__name__}: {exc}"}
        self._state.pop("phase", None)
        self._state["seconds"] = round(time.monotonic() - self._t0, 1)

    def status(self) -> dict:
        out = dict(self._state)
        if out["state"] == "running":
            out["seconds"] = round(time.monotonic() - self._t0, 1)
        return out

    def wait(self, seconds: float) -> None:
        thread = self._thread
        if thread is not None and seconds > 0:
            thread.join(seconds)


background = BackgroundBuild()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--codev-dir", help="CODE V install folder (default: found from the COM registration)")
    args = ap.parse_args()
    install = Path(args.codev_dir) if args.codev_dir else find_install_dir()
    if not install or not install.is_dir():
        print("Could not find the CODE V install folder. Pass --codev-dir or set CODEV_DIR.", file=sys.stderr)
        return 1
    print(json.dumps(build(install, build_path()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
