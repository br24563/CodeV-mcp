"""Render CODE V plots to PNG so an agent can look at them.

CODE V has two kinds of graphics, and they leave a background session in
different ways:

- Legacy vector plots (VIE, RIM, FIE, SPO) are sent to a .plt file with
  ``GRA file`` and converted with ``GCV PNG file``.
- Charts (MTF, PSF) are exported directly with ``WGF PNG file w h``; PSF
  writes one image per field (``name_F1.png``, ...).

Without either, background plots are written to a temporary file and deleted
as soon as the plot event returns. Full-size images are kept on disk; the
copy returned to the agent is scaled down so it is cheap to look at.
"""

from __future__ import annotations

import io
import os
import time
from pathlib import Path
from typing import Any

from codev_mcp.engine import CodeVEngine, Ops
from codev_mcp.inputs import plot_settings_error

# kind -> (route, option command, what it shows)
KINDS: dict[str, tuple[str, str, str]] = {
    "layout": ("legacy", "VIE", "2D lens drawing with ray bundles"),
    "ray_fan": ("legacy", "RIM", "transverse ray aberration fans per field and wavelength"),
    "field_curves": ("legacy", "FIE", "astigmatic field curves, distortion and lateral colour"),
    "spot": ("legacy", "SPO", "spot diagrams per field"),
    "mtf": ("chart", "MTF", "MTF versus spatial frequency per field"),
    "psf": ("chart", "PSF", "point spread function, one image per field"),
}
KEEP_FILES = 60
MAX_GRA_PATH = 78  # CODE V cut "...-layout.plt" to "...-layout.p" at about 80 characters


def _dir(engine: CodeVEngine) -> Path:
    d = Path(engine.start_dir) / "plots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("*.png"), key=lambda p: p.stat().st_mtime)
    for f in files[:-KEEP_FILES]:
        f.unlink(missing_ok=True)


def _wait_for(path: Path, timeout_s: float = 20.0) -> bool:
    """Wait until ``path`` exists and its size has stopped changing."""
    deadline, last = time.time() + timeout_s, -1
    while time.time() < deadline:
        size = path.stat().st_size if path.is_file() else -1
        if size > 0 and size == last:
            return True
        last = size
        time.sleep(0.3)
    return path.is_file()


def _shrink(path: Path, max_pixels: int) -> tuple[bytes, list[int], list[int]]:
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        full = list(im.size)
        im = im.convert("RGB")
        im.thumbnail((max_pixels, max_pixels))
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), full, list(im.size)


def render(engine: CodeVEngine, kind: str, settings: str | None, max_pixels: int) -> dict:
    """Render one plot. Returns the envelope plus ``images``: [(png bytes, info)]."""
    if kind not in KINDS:
        return {"ok": False, "error_detail": f"kind must be one of {sorted(KINDS)}."}
    if settings and settings.strip() and (problem := plot_settings_error(settings)):
        return {"ok": False, "error_detail": problem}
    route, option, _ = KINDS[kind]
    max_pixels = max(400, min(int(max_pixels), 3000))
    extra = f"; {settings.strip().strip(';')}" if settings and settings.strip() else ""
    folder = _dir(engine)
    stem = f"{time.strftime('%m%d%H%M%S')}{int(time.time() * 1000) % 1000:03d}-{kind}"
    # CODE V truncates GRA file names beyond about 80 characters, so pass
    # short paths relative to its starting directory, not absolute ones. An
    # attached window has its own working folder, so there the path must be
    # absolute, and it has to fit.
    if engine.mode == "attached":
        rel = str(folder / stem)
        if len(rel) + 4 > MAX_GRA_PATH:
            return {"ok": False, "error_detail": f"The plot folder path is too long for CODE V while attached to a "
                    f"window ({len(rel) + 4} characters; CODE V truncates beyond {MAX_GRA_PATH}). Set "
                    "CODEV_START_DIR to a shorter folder, or detach to plot from a background session."}
    else:
        rel = os.path.join("plots", stem)

    def fn(ops: Ops) -> dict:
        errors: list[str] = []
        if route == "legacy":
            plt = folder / f"{stem}.plt"
            r = ops.cmd(f'GRA "{rel}.plt"')
            errors += r["errors"]
            try:
                r = ops.cmd(f"{option}{extra}; GO")
                errors += r["errors"]
            finally:
                ops.cmd("GRA T")  # always send graphics back to the default
            if plt.is_file() and plt.stat().st_size > 0:
                errors += ops.cmd(f'GCV PNG "{rel}.plt"')["errors"]
                # GCV returns before the PNG is written (about 2 s for a layout).
                _wait_for(folder / f"{stem}.png")
            plt.unlink(missing_ok=True)
        else:
            r = ops.cmd(f'WGF PNG "{rel}.png" 1600 1200')
            errors += r["errors"]
            try:
                r = ops.cmd(f"{option}{extra}; GO")
                errors += r["errors"]
            finally:
                ops.cmd("WGF NO")
        produced = sorted(folder.glob(f"{stem}*.png"))
        if not produced:
            return {"ok": False, "kind": kind, "error_detail": "CODE V produced no image.",
                    "codev_errors": errors}
        return {"kind": kind, "files": [str(p) for p in produced]}

    result = engine.with_ops(fn)
    images: list[tuple[bytes, dict]] = []
    for f in result.get("files", []):
        p = Path(f)
        data, full, shown = _shrink(p, max_pixels)
        info = {"file": str(p), "full_size": full, "returned_size": shown}
        if p.stem.rsplit("_", 1)[-1].startswith("F") and p.stem.rsplit("_", 1)[-1][1:].isdigit():
            info["field"] = int(p.stem.rsplit("_", 1)[-1][1:])
        images.append((data, info))
    _prune(folder)
    result["images"] = images
    return result


def describe_kinds() -> dict[str, Any]:
    return {k: v[2] for k, v in KINDS.items()}
