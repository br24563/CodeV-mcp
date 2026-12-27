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
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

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


def _wait_for(folder: Path, stem: str, timeout_s: float = 20.0) -> None:
    """Wait until the image ``stem`` exists and has stopped growing.

    A drawing of several pages, such as one per zoom position, becomes
    ``stem_P1``, ``stem_P2`` and so on; nothing says how many, so those must be
    quiet for longer.
    """
    deadline, last, since = time.time() + timeout_s, {}, time.time()
    while time.time() < deadline:
        sizes = {p.name: p.stat().st_size for p in folder.glob(f"{stem}*.png")}
        if sizes != last:
            last, since = sizes, time.time()
        elif sizes and all(sizes.values()) and time.time() - since >= (0.3 if f"{stem}.png" in sizes else 1.5):
            return
        time.sleep(0.3)


@contextmanager
def _only(ops: Ops, zoom: int | None) -> Iterator[None]:
    """Have CODE V's options use one zoom position; afterwards, those they used before."""
    count = int(ops.cv.ZoomCount)
    if zoom is None or count == 1:
        yield
        return
    active = [float(ops.eva(f"(POS Z{z})")) != 0 for z in range(1, count + 1)]
    say = lambda want: ops.cmd("; ".join(f"POS Z{z} {'YES' if on else 'NO'}" for z, on in enumerate(want, 1)))  # noqa: E731
    try:
        say([z == zoom for z in range(1, count + 1)])
        yield
    finally:
        say(active)


def _shrink(path: Path, max_pixels: int) -> tuple[bytes, list[int], list[int]]:
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        full = list(im.size)
        im = im.convert("RGB")
        im.thumbnail((max_pixels, max_pixels))
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), full, list(im.size)


def render(engine: CodeVEngine, kind: str, settings: str | None, max_pixels: int, zoom: int | None = None) -> dict:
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
        if zoom is not None and not 1 <= zoom <= int(ops.cv.ZoomCount):
            return {"ok": False, "kind": kind, "error_detail": f"There is no zoom position {zoom}: they go from 1 to "
                    f"{int(ops.cv.ZoomCount)}."}
        with _only(ops, zoom):
            return draw(ops)

    def draw(ops: Ops) -> dict:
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
                _wait_for(folder, stem)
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
        if at := re.search(r"_Z(\d+)(?:_F\d+)?$", p.stem):  # charts are named by position, drawings show it
            info["zoom"] = int(at.group(1))
        images.append((data, info))
    _prune(folder)
    result["images"] = images
    return result


def describe_kinds() -> dict[str, Any]:
    return {k: v[2] for k, v in KINDS.items()}
