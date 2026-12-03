"""Compare two CODE V installs for anything that could affect the tools. No licence needed.

    .venv\\Scripts\\python.exe scripts\\version_check.py OLD_DIR NEW_DIR
    .venv\\Scripts\\python.exe scripts\\version_check.py C:\\CODEV202503 C:\\CODEV2026_Update_0_1

Reads the installs only. Checks:

- the COM type library: every method and property the tools call
- the manual pages the tools rely on (API methods, RMSSPOT, the database
  items, FIE's default output)
- the sample lenses that were added or removed
- the glass catalogs, catalog by catalog

It cannot check listing formats (LIS, FIE tables) or numerical behaviour;
those need a licensed session and the live tests in scripts/.
Exit code 1 if a method the tools use is missing or changed.
"""

from __future__ import annotations

import difflib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codev_mcp.build_data import _PageText  # noqa: E402

# (help section, file-name prefix or "", title prefix, optional keyword for a section of the page)
PAGES = [
    ("api", "", "Method MTF_1FLD", None),
    ("api", "", "Method RMS_1FLD", None),
    ("api", "", "Method PSF_1FLD", None),
    ("api", "", "Method EvaluateExpression", None),
    ("api", "", "Method Wait", None),
    ("api", "", "Property IsExecutingCommand", None),
    ("api", "", "Property MaxTextBufferSize", None),
    ("api", "", "Asynchronous CODE", None),
    ("macroplus", "LanguageRef", "Optical Functions", "RMSSPOT"),
    ("macroplus", "DatabaseRef", "From LDM Input Commands", None),
    ("diagnostic", "fie", "Default Operation", None),
]
# Database items the tools read; changes on lines mentioning them are flagged.
ITEMS = ["RDY", "THI", "GLA", "CIR", "SD ", "TYP SOL", "STO", "EFL", "FNO", "EPD", "OAL", "TIT", "WL ",
         "YAN", "AFC", "ADM", "NUM", "CVV", "PID"]


def used_members(src: Path) -> set[str]:
    text = " ".join(p.read_text(encoding="utf-8") for p in src.glob("*.py"))
    # cv.X, ops.cv.X and self._cv.X alike
    return set(re.findall(r"cv\.([A-Z][A-Za-z_0-9]+)", text)) | {"StartingDirectory", "MaxTextBufferSize"}


def typelib(install: Path) -> dict:
    import pythoncom

    lib = pythoncom.LoadTypeLib(str(install / "cvgui.tlb"))
    out = {}
    for i in range(lib.GetTypeInfoCount()):
        iface = lib.GetDocumentation(i)[0]
        info = lib.GetTypeInfo(i)
        for j in range(info.GetTypeAttr().cFuncs):
            fd = info.GetFuncDesc(j)
            out[(iface, info.GetNames(fd.memid)[0], fd.invkind)] = (tuple(a[0] for a in fd.args), fd.rettype[0])
    return out


def page_text(install: Path, section: str, prefix: str, title: str, keyword: str | None) -> str | None:
    for path in sorted((install / "help" / section).glob(f"{prefix}*.html")):
        raw = path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<title>(.*?)</title>", raw, re.S)
        if not m or not m.group(1).replace("&nbsp;", " ").replace("\xa0", " ").strip().startswith(title):
            continue
        parser = _PageText()
        parser.feed(raw)
        text = parser.text()
        if keyword:
            # The section from the keyword's own heading line to the next heading-like line.
            lines = text.splitlines()
            starts = [i for i, ln in enumerate(lines) if ln.strip() == keyword]
            if not starts:
                return None
            i = starts[-1]
            j = next((k for k in range(i + 1, len(lines)) if re.fullmatch(r"[A-Z][A-Z0-9_]{3,}", lines[k].strip())
                      and lines[k].strip() != keyword), len(lines))
            text = "\n".join(lines[i:j])
        return re.sub(r"[ \t]+", " ", text)
    return None


def _changes(diff: list[str]) -> list[str]:
    """Pair removed and added lines and show just the part that differs."""
    minus = [ln[1:] for ln in diff if ln.startswith("-")]
    plus = [ln[1:] for ln in diff if ln.startswith("+")]
    out = []
    for a, b in zip(minus, plus):
        i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        start = max(0, i - 40)
        out.append(f"...{a[start:i + 60]}...  ->  ...{b[start:i + 60]}...")
    out += [f"removed: {a[:140]}" for a in minus[len(plus):]] + [f"added: {b[:140]}" for b in plus[len(minus):]]
    return out


def catalogs(install: Path) -> dict[str, tuple[str, int]]:
    out = {}
    for path in sorted((install / "glass").glob("*.xml")):
        root = ET.parse(path).getroot()
        out[root.findtext("Name") or path.stem] = (root.findtext("Version") or "?", sum(1 for _ in root.iter("Glass")))
    return out


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    old, new = Path(sys.argv[1]), Path(sys.argv[2])
    problems = 0
    print(f"Comparing {old} -> {new}\n")

    # 1. COM type library
    a, b = typelib(old), typelib(new)
    used = used_members(Path(__file__).resolve().parents[1] / "src" / "codev_mcp")
    changed = sorted({k[1] for k in set(a) & set(b) if a[k] != b[k]})
    missing = sorted(u for u in used if not any(k[1] == u for k in b))
    used_changed = sorted(set(changed) & used)
    added = sorted({k[1] for k in set(b) - set(a)})
    removed = sorted({k[1] for k in set(a) - set(b)})
    print(f"COM type library: {len(a)} -> {len(b)} members")
    print(f"  used by the tools: {len(used)}; missing in new: {missing or 'none'}; changed: {used_changed or 'none'}")
    print(f"  added: {added or 'none'}; removed: {removed or 'none'}; other changed: {sorted(set(changed) - used) or 'none'}")
    problems += len(missing) + len(used_changed)

    # 2. Manual pages the tools rely on
    print("\nManual pages the tools rely on:")
    for section, prefix, title, keyword in PAGES:
        label = f"{section}/{title}" + (f" [{keyword}]" if keyword else "")
        ta, tb = page_text(old, section, prefix, title, keyword), page_text(new, section, prefix, title, keyword)
        if ta is None or tb is None:
            print(f"  {'not found':<10} {label} (old {'found' if ta else 'missing'}, new {'found' if tb else 'missing'})")
            continue
        if ta == tb:
            print(f"  {'same':<10} {label}")
            continue
        diff = [ln for ln in difflib.unified_diff(ta.splitlines(), tb.splitlines(), lineterm="", n=0)
                if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
        relevant = [ln for ln in diff if any(item in ln for item in ITEMS)] if "LDM" in title else diff
        print(f"  {'CHANGED':<10} {label}: {len(diff)} changed lines" + (f", {len(relevant)} mention items the tools read" if "LDM" in title else ""))
        for ln in _changes(relevant)[:8]:
            print(f"             {ln}")

    # 3. Sample lenses
    la = {p.stem for p in (old / "lens").glob("*.len")}
    lb = {p.stem for p in (new / "lens").glob("*.len")}
    print(f"\nSample lenses: {len(la)} -> {len(lb)}; added {sorted(lb - la) or 'none'}; removed {sorted(la - lb) or 'none'}")

    # 4. Glass catalogs
    ca, cb = catalogs(old), catalogs(new)
    print(f"\nGlass catalogs: {len(ca)} -> {len(cb)}; glasses {sum(n for _, n in ca.values())} -> {sum(n for _, n in cb.values())}")
    for name in sorted(set(ca) | set(cb)):
        va, vb = ca.get(name), cb.get(name)
        if va != vb:
            print(f"  {name:<12} {va[1] if va else '-':>5} -> {vb[1] if vb else '-':<5} glasses (catalog version {va[0] if va else '-'} -> {vb[0] if vb else '-'})")

    print("\nVERSION CHECK", "FOUND PROBLEMS" if problems else "PASSED (no change to anything the tools call)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
