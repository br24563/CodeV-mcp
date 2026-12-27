"""Query the local reference database: manual search and glass lookup.

Engine-free and licence-free. The database is built by ``codev-mcp-build-data``
from the user's own CODE V install; until then every function returns a typed
"unavailable" result and the rest of the server keeps working.
"""

from __future__ import annotations

import functools
import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from codev_mcp import settings
from codev_mcp.paths import LEGACY_DATA_DIR, data_dir

SCHEMA_VERSION = 1
BUILD_HINT = ("Build it from your CODE V install with the `build_reference_data` tool "
              "(or `codev-mcp-build-data` in a terminal); it takes a few minutes and no licence.")


def build_path() -> Path:
    """Where codev-mcp-build-data writes the database."""
    return data_dir() / "reference.db"


def db_path() -> Path:
    """The database to read: the current location, else one built before the move."""
    current = build_path()
    legacy = LEGACY_DATA_DIR / "reference.db"
    if not current.is_file() and not settings.env("CODEV_MCP_DATA") and legacy.is_file():
        return legacy
    return current


def find_install_dir(progid: str | None = None) -> Path | None:
    """Locate CODE V from CODEV_DIR, else from where the COM server is registered."""
    configured = settings.codev_dir()
    if configured:
        return configured
    try:
        import winreg
    except ImportError:
        return None
    progid = progid or settings.progid()
    views = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)
    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)  # per-user wins, as in COM

    def read(hive, sub, view):
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | view) as key:
                return winreg.QueryValue(key, None)
        except OSError:
            return None

    clsid = next(
        (v for h in hives for w in views if (v := read(h, rf"Software\Classes\{progid}\CLSID", w))), None
    )
    if not clsid:
        return None
    for hive in hives:
        for view in views:
            exe = read(hive, rf"Software\Classes\CLSID\{clsid}\LocalServer32", view)
            if exe:
                folder = Path(exe.strip().strip('"').split('"')[0]).parent
                if folder.is_dir():
                    return folder
    return None


_opened = threading.local()


def _connect() -> sqlite3.Connection | None:
    """A read-only connection, closed when the public function that opened it returns.

    ``with con:`` only ends a transaction; it does not close. An open
    connection on Windows stops a rebuild from replacing the file, so every
    public function that connects is wrapped in :func:`_closes_connections`.
    """
    path = db_path()
    if not path.is_file():
        return None
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    opened = getattr(_opened, "cons", None)
    if opened is not None:
        opened.append(con)
    return con


def _closes_connections(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        outer = getattr(_opened, "cons", None)
        _opened.cons = []
        try:
            return fn(*args, **kwargs)
        except sqlite3.OperationalError:  # a locked file or a bad query, not damage
            raise
        except sqlite3.DatabaseError as exc:
            return _damaged(exc)
        finally:
            for con in _opened.cons:
                con.close()
            _opened.cons = outer
    return wrapper


def _unavailable(what: str) -> dict:
    return {"ok": False, "unavailable": True, "error": f"The {what} reference data is not built. {BUILD_HINT}"}


def _damaged(exc: Exception) -> dict:
    return {"ok": False, "built": False, "damaged": True, "database": str(db_path()),
            "error_detail": f"The reference database {db_path()} is damaged ({exc}). Build it again with the "
                            "`build_reference_data` tool (or `codev-mcp-build-data` in a terminal); it takes a few "
                            "minutes and no licence."}


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


@_closes_connections
def status() -> dict:
    con = _connect()
    if con is None:
        return {"ok": True, "built": False, "database": str(db_path()), "hint": BUILD_HINT}
    with con:
        if not _has_table(con, "meta"):  # an empty or foreign file; every build has it
            return _damaged(ValueError("it holds no reference data"))
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        out: dict[str, Any] = {
            "ok": True,
            "built": True,
            "database": str(db_path()),
            "built_at": meta.get("built"),
            "install_dir": meta.get("install_dir"),
        }
        if _has_table(con, "pages"):
            out["manual_pages"] = con.execute("SELECT count(*) FROM pages").fetchone()[0]
            out["manual_sections"] = [r[0] for r in con.execute("SELECT DISTINCT section FROM pages ORDER BY 1")]
        if _has_table(con, "glasses"):
            out["glasses"] = con.execute("SELECT count(*) FROM glasses").fetchone()[0]
            out["glass_catalogs"] = [r[0] for r in con.execute("SELECT DISTINCT catalog FROM glasses ORDER BY 1")]
    return out


# -- manual -------------------------------------------------------------------


def _fts_query(query: str, joiner: str) -> str:
    terms = re.findall(r"[A-Za-z0-9_]+", query)
    return joiner.join(f'"{t}"' for t in terms)


@_closes_connections
def search_manual(query: str, section: str | None = None, limit: int = 8) -> dict:
    con = _connect()
    if con is None or not _has_table(con, "pages"):
        return _unavailable("manual")
    if not re.search(r"[A-Za-z0-9]", query or ""):
        return {"ok": False, "error": "Give at least one word to search for."}
    limit = max(1, min(int(limit), 25))
    sql = """
        SELECT p.id, p.section, p.title, length(p.body) AS chars,
               snippet(pages_fts, 1, '[', ']', ' ... ', 24) AS snippet
        FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid
        WHERE pages_fts MATCH ? {section}
        ORDER BY bm25(pages_fts, 8.0, 1.0) LIMIT ?
    """.format(section="AND p.section = ?" if section else "")
    with con:
        matched = "all words"
        for joiner, label in ((" AND ", "all words"), (" OR ", "any word")):
            args: list[Any] = [_fts_query(query, joiner)]
            if section:
                args.append(section)
            rows = con.execute(sql, [*args, limit]).fetchall()
            matched = label
            if rows:
                break
    return {
        "ok": True,
        "query": query,
        "matched": matched,
        "results": [
            {"page_id": r["id"], "section": r["section"], "title": r["title"],
             "chars": r["chars"], "snippet": r["snippet"].replace("\n", " ")}
            for r in rows
        ],
    }


@_closes_connections
def read_manual_page(page_id: int, offset: int = 0, max_chars: int = 6000) -> dict:
    con = _connect()
    if con is None or not _has_table(con, "pages"):
        return _unavailable("manual")
    with con:
        row = con.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
    if row is None:
        return {"ok": False, "error": f"No manual page with id {page_id}."}
    offset = max(0, int(offset))
    max_chars = max(200, min(int(max_chars), 20000))
    body = row["body"]
    chunk = body[offset : offset + max_chars]
    out = {
        "ok": True, "page_id": page_id, "section": row["section"], "title": row["title"],
        "path": row["path"], "total_chars": len(body), "offset": offset, "text": chunk,
    }
    if offset + len(chunk) < len(body):
        out["next_offset"] = offset + len(chunk)
    return out


# -- glass --------------------------------------------------------------------


TIERS = ("preferred", "standard", "inquiry", "unknown", "discontinued")  # in the order that ranking puts them
# What the availability codes of different catalogs say, in one scale. The wording is matched whole: a phrase that is
# not here has the tier "unknown", since a word alone can mislead ("not a preferred glass").
_TIER_WORDING = {
    "preferred": r"preferred( glass)?|highest frequency melt|high volume production",
    "standard": r"standard( glass)?|frequent production",
    "inquiry": r"low frequency melt|((available )?(on|upon|by) )?(special )?(inquiry|request)",
    "discontinued": r"discontinued\b.*",
}


def availability_tier(meaning: str | None) -> str:
    """The tier for the meaning CODE V's help gives an availability code; "unknown" if it is not one listed here."""
    text = " ".join((meaning or "").lower().split()).rstrip(".")
    return next((tier for tier, wording in _TIER_WORDING.items() if re.fullmatch(wording, text)), "unknown")


def _availability(con: sqlite3.Connection) -> dict[str, str]:
    if not _has_table(con, "availability"):
        return {}
    return dict(con.execute("SELECT code, meaning FROM availability").fetchall())


def _glass_row(row: sqlite3.Row, full: bool, avail: dict[str, str]) -> dict:
    out: dict[str, Any] = {
        "catalog": row["catalog"],
        "name": row["name"],
        "glass_code": row["glass_code"],
        "nd": None if row["nd"] is None else round(row["nd"], 6),
        "vd": None if row["vd"] is None else round(row["vd"], 3),
        "index_source": row["index_source"],
        "availability_code": row["availability_code"],
    }
    if row["availability_code"] in avail:
        out["availability"] = avail[row["availability_code"]]
    out["availability_tier"] = availability_tier(out.get("availability"))
    if row["replacement"]:
        out["replacement"] = row["replacement"]
    if full:
        out.update(
            wavelength_range_nm=[row["wl_low_nm"], row["wl_high_nm"]],
            cte_ppm_per_K=None if row["cte"] is None else round(row["cte"] * 1e6, 3),
            cte_range=row["cte_range"],
            dispersion_equation=row["equation"],
            dispersion_coefficients=json.loads(row["coefficients"]),
            properties=json.loads(row["properties"]),
        )
    return out


@_closes_connections
def lookup_glass(name: str, catalog: str | None = None) -> dict:
    con = _connect()
    if con is None or not _has_table(con, "glasses"):
        return _unavailable("glass")
    # Accept CODE V's NAME_CATALOG form as well as a bare name.
    wanted = (name or "").strip()
    if not catalog and "_" in wanted:
        head, _, tail = wanted.rpartition("_")
        with con:
            if con.execute("SELECT 1 FROM glasses WHERE catalog = ? COLLATE NOCASE", (tail,)).fetchone():
                wanted, catalog = head, tail
    sql, args = "SELECT * FROM glasses WHERE name = ? COLLATE NOCASE", [wanted]
    if catalog:
        sql += " AND catalog = ? COLLATE NOCASE"
        args.append(catalog)
    # Names differ in punctuation between vendors and CODE V (N-BK7 vs NBK7).
    squeezed = re.sub(r"[^A-Za-z0-9]", "", wanted)
    with con:
        rows = con.execute(sql + " ORDER BY catalog", args).fetchall()
        if not rows and squeezed != wanted:
            args[0] = squeezed
            rows = con.execute(sql + " ORDER BY catalog", args).fetchall()
        avail = _availability(con)
        if rows:
            return {"ok": True, "matches": [_glass_row(r, full=True, avail=avail) for r in rows]}
        near = con.execute(
            "SELECT * FROM glasses WHERE replace(replace(name, '-', ''), ' ', '') LIKE ? ORDER BY length(name) LIMIT 10",
            (f"%{squeezed}%",),
        ).fetchall()
    return {
        "ok": False,
        "error": f"No glass named {name!r}" + (f" in {catalog}" if catalog else "") + ".",
        "similar": [_glass_row(r, full=False, avail=avail) for r in near],
    }


@_closes_connections
def search_glass(
    nd: float, vd: float, nd_tolerance: float, vd_tolerance: float,
    catalogs: list[str] | None, limit: int, include_discontinued: bool = False, rank_by: str = "distance",
) -> dict:
    con = _connect()
    if con is None or not _has_table(con, "glasses"):
        return _unavailable("glass")
    limit = max(1, min(int(limit), 50))
    sql = "SELECT * FROM glasses WHERE nd BETWEEN ? AND ? AND vd BETWEEN ? AND ?"
    args: list[Any] = [nd - nd_tolerance, nd + nd_tolerance, vd - vd_tolerance, vd + vd_tolerance]
    if catalogs:
        sql += f" AND upper(catalog) IN ({','.join('?' * len(catalogs))})"
        args += [c.upper() for c in catalogs]
    if nd_tolerance <= 0 or vd_tolerance <= 0:
        return {"ok": False, "error": "Tolerances must be positive."}
    with con:
        rows = con.execute(sql, args).fetchall()
        avail = _availability(con)
    skipped = 0
    if not include_discontinued and avail:
        kept = [r for r in rows if "discontinued" not in avail.get(r["availability_code"], "").lower()]
        skipped, rows = len(rows) - len(kept), kept

    # Rank by distance in the glass map, each axis scaled by its tolerance.
    def distance(r: sqlite3.Row) -> float:
        return ((r["nd"] - nd) / nd_tolerance) ** 2 + ((r["vd"] - vd) / vd_tolerance) ** 2

    def tier(r: sqlite3.Row) -> int:
        return TIERS.index(availability_tier(avail.get(r["availability_code"])))

    rows.sort(key=(lambda r: (tier(r), distance(r))) if rank_by == "availability" else distance)
    return {
        "ok": True,
        "target": {"nd": nd, "vd": vd},
        "found": len(rows),
        "discontinued_skipped": skipped,
        "results": [_glass_row(r, full=False, avail=avail) for r in rows[:limit]],
    }
