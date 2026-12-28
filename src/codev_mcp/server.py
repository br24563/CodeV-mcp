"""MCP server exposing CODE V to a coding agent.

CODE V is not started when the server starts. The first tool call that needs
the engine launches it (and takes a licence seat); ``stop_session`` releases it.
"""

from __future__ import annotations

import functools
import json
import platform
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import Image, MCPServer

from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from codev_mcp import __version__
from codev_mcp import (analyses, build_data, catalog_lenses, compliance, doctor, edits, focus, handoff, inputs, logs, manufacturability, montecarlo,
                       orphans, plots, ranking, reference, requirements as spec_sheets, reverse, search, settings, shape_edits, shapes,
                       snapshots, support, sysdata, testplates, toldata, variables, zoom_edits, zooms as zoom_positions)
from codev_mcp import tolerance as tolerancing
from codev_mcp import optimize as optimizer
from codev_mcp.engine import CodeVEngine, collect_notices, gave_up

INSTRUCTIONS = """\
Tools for driving a CODE V optical design session.

Every tool returns an envelope with `ok`, `errors` and `warnings`. CODE V
often accepts a command and only prints a warning, so a call that returned is
not proof it did what you meant: check `ok`, read `warnings`, and confirm an
edit by reading the value back with `evaluate` or `get_surface_table`.
When `ok` is false, `error_detail` says why. What CODE V says about the lens's
glasses (discontinued, index data for another temperature) comes in
`lens_notices` instead of `warnings`, once per lens and again when it is opened.

Commands are CODE V command-line syntax; separate several with `;`. Values are
read with database items in parentheses, e.g. `(EFL)`, `(THI S2)`, `(GLA S1)`.
Surface 0 is the object and the last surface is the image.

To optimize, use `optimize` with structured constraints rather than raw AUT text.
Tolerancing: `list_tolerances`, `set_tolerances` and `delete_tolerances` manage the lens's
tolerances and compensators; `tolerance_analysis` (TOR) gives sensitivities and expected
as-built performance; `monte_carlo` (TOLMONTE) gives the spread over random builds and yield.
Read and change fields, wavelengths and the aperture with `get_system_data`, `set_fields`,
`set_wavelengths` and `set_aperture`.
To change the lens prefer `set_surface`, `replace_glass` (one glass on several
surfaces), `set_variables`, `insert_surface`, `delete_surface` and `set_stop`, which confirm each change by reading it back,
over raw commands. `list_variables` shows what optimization would vary.
Aspheres, conics, decenters and tilts: `get_surface_table` shows them, `set_asphere` and
`set_decenter` change them, and `set_variables` and `optimize` can vary them. Coefficients
are named by power of radial height (`r^4`), never by CODE V's letters.
To make a mirror use `set_surface` with `mirror`, and turn the sign of the thicknesses it
names in `thickness_signs`; to fold the axis, then use `set_decenter` with kind `bend`.
Zoom lenses and other configurations: `get_system_data` lists what differs between the zoom
positions, and `set_zoom` changes it, one position or all. The other edit tools refuse a zoomed
value; do not get round that with `run_command`, which sets every position without a word. The analyses take a
`zoom` position, 1 unless given, so measure each.
To put every radius on a shop's test plates use `fit_test_plates` after `optimize`, with the same
constraints. Off-the-shelf lenses: `find_catalog_lens`, then `insert_catalog_lens`; say which way round
it went in, and that catalog data can be out of date and availability was not checked.
To turn a lens end for end use `reverse_system`, never surface by surface: it keeps the light
cone and proves the result.
Take a `save_snapshot` before risky changes; long commands snapshot automatically.
When a design has stopped improving, `global_search` looks for different ones, for minutes or
overnight, beside the session; `get_global_search_result` tells how far it is and gives the solutions as
snapshots. `rank_versions` ranks them, or any snapshots, as designed and as built with the
same tolerances: say which tolerances, and choose by both ranks and the manufacturability verdict.

When the user says what a lens must do (focal length, MTF, distortion, length),
record it with `set_requirements`; it is kept on disk with that lens. After a
change, `check_requirements` gives pass or fail and the margin for each, and
`compare_versions` puts snapshots side by side on them. A requirement that is
`not_checked` is not a pass: tell the user.

After a change of shape, and before calling a design finished, run
`check_manufacturability`: edge and centre thicknesses, surfaces that cross,
extreme proportions, and with `snapshot` the diameters that grew. Its default
limits are rules of thumb. Its verdict covers only what was judged: give what is in
`not_judged` beside it, never as fine.

When the user is ready to have the lens quoted or made, `write_handoff_report` writes the page and
prescription file for the manufacturer. Run `check_requirements`, `tolerance_analysis` and `monte_carlo`
(with a threshold) on the final lens first: it shows them only for the very lens it is written for, and
says what is missing. Pass that on, and that it is a design summary, not a certified drawing.

Use `plot` to look at the design: `layout` shows element shapes, edge
thicknesses and ray paths that the numbers alone do not, and `ray_fan` or
`field_curves` show how the aberrations are balanced.

For image quality prefer `get_rms_spot`, `get_wavefront_error`, `get_mtf` and
`get_field_aberrations` (distortion and field curves),
which return numbers, over parsing listing text from SPO, WAV or MTF.
`get_mtf_through_focus` gives best focus, depth of focus and depth of field. When a
specification is written at the object, use `frequency_space` "object" rather than converting.

To work in the user's own CODE V window (they see every step), call `attach_to_window`;
`detach_from_window` ends the connection and leaves the window open.

CODE V is stopped after a period without tool calls to free the licence seat
(see `session_status`); the next call restarts it and restores the lens. If a
result carries `session_notice`, read it.

If something does not work (CODE V will not start, files go missing), call
`diagnose`; for a bug report, `export_support_bundle` zips the server's log and
a diagnosis for the user to send. The manual and glass tools (`search_manual`, `read_manual_page`,
`lookup_glass`, `search_glass`, `build_reference_data`), the vendor catalogs (`find_catalog_lens`,
`insert_catalog_lens`) and CODE V's own test-plate lists are off unless the user
turns on the CODEV_REFERENCE_TOOLS setting; while off they say so, and the
choice is the user's under their CODE V licence. When on, if they say the
reference data is not built, `build_reference_data` builds it in a few
minutes without a licence.

Use `run_command` for anything that finishes in seconds. Use
`start_long_command` then `poll_long_command` for optimization (AUT),
tolerancing (TOR) and other long runs.
"""

def _read_only() -> ToolAnnotations:
    """Reads only: no change to the lens, files or session state."""
    return ToolAnnotations(read_only_hint=True, open_world_hint=False)


def _changes(destructive: bool, idempotent: bool) -> ToolAnnotations:
    """Changes something. Destructive means it can overwrite or discard the
    lens, a file or a running session; otherwise it only adds or starts."""
    return ToolAnnotations(read_only_hint=False, destructive_hint=destructive,
                           idempotent_hint=idempotent, open_world_hint=False)


def _ask_meta() -> dict[str, Any] | None:
    """Tool metadata for the tools a user is asked about before they run.

    With CODEV_REQUIRE_APPROVAL set (the Desktop Extension sets it), these
    tools carry `anthropic/requiresUserInteraction`, which asks the client to
    get the user's approval before every call. The Claude Code plugin asks
    through its own hook instead, so it leaves this off.
    """
    return {"anthropic/requiresUserInteraction": True} if settings.require_approval() else None


ASK_TOOLS = ("run_command", "start_long_command", "save_lens", "restore_snapshot", "delete_snapshot")

# Older keys some modules still use for the failure message; error_detail is the canonical one.
_LEGACY_FAILURE_KEYS = ("error", "exception")


def _envelope(result: Any, notices: dict[str, Any] | None = None) -> Any:
    """Complete the envelope INSTRUCTIONS promise on a tool's result, in place.

    Every dict result gets `ok`, `errors` and `warnings` (lists; empty where
    CODE V was not involved), and a failed one (`ok` false) always has
    `error_detail`, the canonical failure message. Where a module used an older
    key (`error`, `exception`) its text is copied into `error_detail` and the
    old key is kept. Existing values are never changed. For `plot`, which
    returns a list of content items, the JSON summary (first item) is completed.

    ``notices`` are those the tool's engine calls carried (`session_notice`,
    `lens_notices` and the like); a tool that builds its result from several
    calls would drop them.
    """
    target = result[0] if isinstance(result, list) and result and isinstance(result[0], dict) else result
    if isinstance(target, dict):
        for key, value in (notices or {}).items():
            target.setdefault(key, value)
        if "lens_notices" in (notices or {}):
            target["lens_notices"] = notices["lens_notices"]  # of all the calls, not only the one returned
        target.setdefault("ok", True)
        target.setdefault("errors", [])
        target.setdefault("warnings", [])
        if not target["ok"] and not target.get("error_detail"):
            target["error_detail"] = _failure_message(target)
    return result


def _failure_message(result: dict[str, Any]) -> str:
    for key in _LEGACY_FAILURE_KEYS:
        if isinstance(result.get(key), str) and result[key]:
            return result[key]
    codev = result.get("errors") or result.get("codev_errors")
    if codev:
        return "; ".join(dict.fromkeys(str(e) for e in codev))  # each message once, in order
    return "The call failed; see the other fields of this result."


class _CodeVServer(MCPServer):
    """MCPServer whose tools all return the full envelope (see `_envelope`).

    The decorated name is the wrapped function, so calling a tool directly
    from Python gives the same result an MCP client sees.
    """

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        register = super().tool(*args, **kwargs)

        def decorator(fn: Any) -> Any:
            @functools.wraps(fn)
            def enveloped(*a: Any, **k: Any) -> Any:
                with collect_notices() as notices:
                    result = fn(*a, **k)
                return _envelope(result, notices)

            register(enveloped)
            return enveloped

        return decorator

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        """Mark a failed call isError, as the MCP spec asks for tool execution errors.

        The envelope stays the content (structured, and as text), so an agent
        still reads error_detail; clients and audit logs see the failure.
        """
        started = time.monotonic()
        try:
            result = await super().call_tool(name, arguments, context)
        except Exception as exc:
            logs.LOGGER.info("tool %s raised after %.2f s: %s", name, time.monotonic() - started, logs.clip(exc))
            raise
        body = _body(result) if isinstance(result, CallToolResult) else None
        failed = bool(getattr(result, "is_error", False)) or (isinstance(body, dict) and body.get("ok") is False)
        if failed and isinstance(result, CallToolResult) and not result.is_error:
            result = result.model_copy(update={"is_error": True})
        detail = f": {logs.clip(body.get('error_detail', ''))}" if failed and isinstance(body, dict) else ""
        logs.LOGGER.info("tool %s ok=%s %.2f s%s", name, not failed, time.monotonic() - started, detail)
        return result


def _body(result: CallToolResult) -> Any:
    """A converted result's envelope (plot: its first, JSON item), or None."""
    if result.structured_content is not None:
        return result.structured_content
    if result.content and isinstance(result.content[0], TextContent):
        try:
            return json.loads(result.content[0].text)
        except ValueError:
            return None
    return None


mcp = _CodeVServer("codev", instructions=INSTRUCTIONS, version=__version__)
engine = CodeVEngine()


def _snapshot_before_idle_stop(ops: Any) -> str | None:
    """Idle timeout hook: snapshot the lens so it can come back; None keeps the seat."""
    label = snapshots.AUTO_PREFIX + "idle-" + snapshots.auto_label()[len(snapshots.AUTO_PREFIX):]
    r = snapshots.save_in(engine, ops, label, "taken before releasing the licence after idle time", True)
    return r.get("label") if r.get("ok", True) else None


engine.on_idle_stop = _snapshot_before_idle_stop
engine.on_restart = lambda ops, label: snapshots.restore_in(engine, ops, label)


# -- session --------------------------------------------------------------


@mcp.tool(annotations=_read_only())
def session_status() -> dict[str, Any]:
    """Report whether a CODE V session is running, and the idle timeout. Never starts one.

    After `idle_timeout_minutes` without a tool call, CODE V is stopped to free
    the licence seat (never during a long command). The lens is snapshotted
    first and restored automatically by the next tool call, whose result then
    carries a `session_notice`. `global_search` appears while one is running: it
    holds a licence seat of its own, until it ends.
    """
    codev_dir = settings.codev_dir()
    return {
        "ok": True,
        "mode": engine.mode,
        "attached_window": engine.attached_window,
        "running": engine.running,
        "progid": engine.progid,
        "starting_directory": engine.start_dir,
        **engine.idle_status(),
        "settings": {
            "idle_timeout_minutes": settings.idle_minutes()[0],
            "data_folder": str(settings.data_dir()),
            "codev_install_folder": str(codev_dir) if codev_dir else None,
            "codev_install_folder_source": "setting" if codev_dir else "COM registration",
        },
        **({"global_search": running} if (running := search.status(engine)) else {}),
        "warnings": settings.warnings(),
    }


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def start_session() -> dict[str, Any]:
    """Start CODE V (takes a licence seat) and report its version.

    Other tools start it on demand, so this is only needed to check the
    connection or licence up front.
    """
    return engine.start()


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def stop_session() -> dict[str, Any]:
    """Stop the background CODE V session and release the licence (unsaved lens changes are lost).

    While attached to a window, this only ends the connection; the window stays open.
    """
    return engine.stop()


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def attach_to_window(pid: int = 0) -> dict[str, Any]:
    """Drive an open CODE V window instead of a hidden background session.

    `pid` is the window's PID UI (shown by `eva (pid ui)` in its command
    window); 0 attaches to the first open window. Every tool then acts on
    that window and its current lens, so the user sees each command run, and
    the window's own version and licence are used. Refused while a background
    session is running (stop it first). The idle timeout does not apply.
    detach_from_window (or stop_session) ends the connection and leaves the
    window open.
    """
    return engine.attach(pid)


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def detach_from_window() -> dict[str, Any]:
    """End the connection to the attached CODE V window. The window stays open; later tool calls
    use a background session again."""
    return engine.detach()


# -- commands and values ----------------------------------------------------


@mcp.tool(annotations=_changes(destructive=True, idempotent=False), meta=_ask_meta())
def run_command(command: str, timeout_s: float = 120.0) -> dict[str, Any]:
    """Run CODE V command-line text and return its listing output.

    Several commands may be joined with `;` or given on separate lines. `ok` is false if CODE V raised
    an error while it ran. `timeout_s` is CODE V's own limit for this command;
    use `start_long_command` for anything that takes minutes. If CODE V does
    not answer at all, the call returns `timed_out` and the session is
    restarted (see the README's troubleshooting).
    """
    return engine.command(command, timeout_s)


@mcp.tool(annotations=_read_only())
def evaluate(expression: str) -> dict[str, Any]:
    """Evaluate a CODE V expression, e.g. `(EFL)`, `(THI S3)`, `(RDY S1)*2`.

    Returns a number when the result is numeric, otherwise text.
    """
    return engine.evaluate(expression)


# -- lens -----------------------------------------------------------------


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def open_lens(path: str) -> dict[str, Any]:
    """Restore a lens file and read back its title and first-order data.

    `path` is a file path or a CODE V library reference such as
    `cv_lens:cooke1`. The current lens is replaced.
    """
    target, problem = inputs.lens_target(path)
    if problem:
        return {"ok": False, "error_detail": problem}
    result = engine.command(f"res {target}")
    if result["ok"]:
        result["summary"] = _summary_values()
    return result


@mcp.tool(annotations=_changes(destructive=True, idempotent=True), meta=_ask_meta())
def save_lens(path: str) -> dict[str, Any]:
    """Save the current lens to `path` (a .len file), overwriting any file already there.

    Use an absolute path. For a restorable copy inside this session, prefer `save_snapshot`.
    """
    return engine.command(f'sav "{path}"')


@mcp.tool(annotations=_read_only())
def get_system_summary() -> dict[str, Any]:
    """Title, focal length, f-number, counts, wavelengths and field angles.

    For a zoomed lens these are at zoom position 1, and `by_zoom` gives the
    first-order values at every position.
    """
    counts = engine.counts()
    if not counts["ok"]:
        return counts
    exprs = {
        "title": "(TIT)",
        "efl": "(EFL)",
        "fno": "(FNO)",
        "epd": "(EPD)",
        "overall_length": "(OAL)",
    }
    for w in range(1, counts["wavelengths"] + 1):
        exprs[f"wavelength_nm_{w}"] = f"(WL W{w})"
    for f in range(1, counts["fields"] + 1):
        exprs[f"field_y_angle_{f}"] = f"(YAN F{f})"
    result = engine.evaluate_many(exprs)
    result["counts"] = {k: counts[k] for k in ("surfaces", "fields", "wavelengths", "zooms", "stop_surface")}
    if counts["zooms"] > 1:
        def by_zoom(ops: Any) -> dict:
            named = zoom_positions.titles(ops, None) or []
            return {"rows": [{**row, **({"title": named[row["zoom"] - 1]} if named else {})}
                             for row in zoom_positions.first_order(ops)]}

        result["by_zoom"] = engine.with_ops(by_zoom).get("rows")
    return result


@mcp.tool(annotations=_read_only())
def get_surface_table() -> dict[str, Any]:
    """Radius, thickness, glass and semi-diameter for every surface.

    Surface 0 is the object and the last row is the image. A radius of 1e18
    means flat, a thickness of 1e10 means infinite, and an empty glass is air.
    Catalog glasses are given as NAME_CATALOG, which `set_surface` accepts.
    Semi-diameters come from a ray trace: where it fails (a ray missing a
    surface, total internal reflection) that value is null and
    `semi_diameter_unavailable` says why; the rest of the table is unaffected.

    Only a surface that reflects has `mirror`: true, or TIR or TIRO for total
    internal reflection. Thicknesses are normally negative after an odd number
    of mirrors. Only a surface that is not a plain sphere has `shape`: its type, conic
    constant and the coefficients that are not zero, by power of the radial
    height (r^4 is CODE V's A, r^6 its B; Q0, Q1 for Q polynomials, which use
    `normalization_radius`). A `type` of other lists CODE V's own names. Only a
    decentered or tilted one has `decenter`: its kind (see `set_decenter`),
    decenters, tilts in degrees, pivot offsets. A zoomed value is given at zoom
    position 1, and at all of them in `zoomed`, of the row for a radius, thickness,
    glass or clear aperture; `pickups` lists what follows another surface.
    """
    counts = engine.counts()
    if not counts["ok"]:
        return counts
    n = counts["surfaces"]
    names = ["SO" if s == 0 else ("SI" if s == n - 1 else f"S{s}") for s in range(n)]
    exprs: dict[str, str] = {}
    for s, name in enumerate(names):
        exprs[f"{s}.radius"] = f"(RDY {name})"
        exprs[f"{s}.thickness"] = f"(THI {name})"
        if 0 < s < n - 1:
            exprs[f"{s}.mode"] = f"(RMD {name})"
    result = engine.evaluate_many(exprs)
    values = result.pop("values", {})

    def glasses_and_semi_diameters(ops: Any) -> dict:
        glasses = [edits.glass_name(ops, name) for name in names]
        sds, problems = {}, {}
        for s, name in enumerate(names):
            value, errors, _ = ops.soft(lambda name=name: ops.eva(f"(SD {name})"))
            sds[s] = value if not errors else None
            if errors:
                problems[s] = errors[0].split(": ", 1)[-1]
        def written() -> tuple[list, dict]:
            text = variables.write(ops, engine.start_dir)
            return shapes.read(ops, engine.start_dir, text), zoom_positions.read(ops, engine.start_dir, text)

        read, errors, _ = ops.soft(written)
        lens, zoomed = read or ([], {})
        about = [shapes.about(surface) for surface in lens] or [{} for _ in range(n)]
        for key, every in zoomed.items():
            if key.parameter in zoom_positions.SURFACE:
                about[key.number].setdefault("zoomed", {})[key.parameter] = every
        return {"glasses": glasses, "sds": sds, "problems": problems, "unread": "; ".join(errors), "about": about}

    sd = engine.with_ops(glasses_and_semi_diameters)
    if "glasses" not in sd:
        return {**sd, "error_detail": sd.get("error_detail") or f"Could not read the glasses: {sd.get('exception')}"}
    rows = []
    for s in range(n):
        rows.append(
            {
                "surface": s,
                "is_stop": s == counts["stop_surface"],
                "radius": values.get(f"{s}.radius"),
                "thickness": values.get(f"{s}.thickness"),
                "glass": sd["glasses"][s],
                "semi_diameter": sd["sds"][s],
                **({"mirror": edits.MIRROR.get(mode, mode)} if (mode := values.get(f"{s}.mode", "REFR")) != "REFR" else {}),
                **sd["about"][s],
            }
        )
    result["surfaces"] = rows
    if sd["unread"]:
        result["shapes_unread"] = ("Whether any surface is aspheric, decentered, tilted or zoomed could not be read, so the rows do not "
                                   f"say: {sd['unread']}")
    if sd.get("problems"):
        result["semi_diameter_unavailable"] = {str(k): v for k, v in sd["problems"].items()}
    return result


# -- system data ----------------------------------------------------------------


@mcp.tool(annotations=_read_only())
def get_system_data() -> dict[str, Any]:
    """Fields, wavelengths and aperture: everything set_fields, set_wavelengths and set_aperture change.

    Fields with their type (angle, object_height, image_height,
    real_image_height), x and y values, weights and vignetting factors;
    wavelengths in nm with weights and the reference; the aperture with which
    of EPD/FNO/NA/NAO is fixed and the current value of each; units, object
    distance, and whether the system is afocal.

    For a zoomed lens these are at zoom position 1, and `zoom` has the number of
    positions, their titles if they have any, and every value that is zoomed with
    one entry per position. `set_zoom` changes them.
    """
    return sysdata.get_system_data(engine)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_fields(
    y: list[float],
    field_type: Literal["angle", "object_height", "image_height", "real_image_height"] = "angle",
    x: list[float] | None = None,
    weights: list[float] | None = None,
    vignetting: Literal["recompute", "clear", "keep"] = "recompute",
) -> dict[str, Any]:
    """Replace all fields; confirmed by read-back.

    `y` (and optionally `x`) give one value per field, up to 25, in degrees
    for angle fields or lens units for heights. Without `x` all X values are 0,
    and without `weights` all weights are 1. Vignetting factors are stored
    per field number and do not follow a change of fields, so by default they
    are recomputed from the apertures (SET VIG); 'clear' sets them to zero,
    'keep' leaves them (only if you will set them yourself). Where apertures
    are larger than the beam set by the EPD, FNO or NA, recomputing enlarges
    the beam to fill them: `warnings` says so, and 'clear' avoids it. Object
    heights are refused when the object is at infinity.
    """
    return sysdata.set_fields(engine, field_type, y, x, weights, vignetting)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_wavelengths(
    nm: list[float],
    weights: list[int] | None = None,
    reference: int | None = None,
) -> dict[str, Any]:
    """Replace all wavelengths (nm, up to 21, red to blue) with optional integer weights and the
    reference wavelength number; confirmed by read-back. Solves may change with the reference.
    """
    return sysdata.set_wavelengths(engine, nm, weights, reference)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_aperture(kind: Literal["epd", "fno", "na", "nao"], value: float) -> dict[str, Any]:
    """Fix the aperture by entrance pupil diameter, image f-number, image NA or object NA.

    The chosen one is held fixed and the others follow as the lens changes.
    Confirmed by read-back, with all four values before and after. Object NA
    is refused when the object is at infinity.
    """
    return sysdata.set_aperture(engine, kind, value)


# -- edits --------------------------------------------------------------------


class VariableChange(BaseModel):
    surface: int = Field(description="Surface number (0 is the object).")
    parameter: str = Field(description=(
        "radius, thickness, glass, conic, an aspheric coefficient by its power of the radial height (r^4) or its order "
        "(Q0), decenter_x/y/z, tilt_alpha/beta/gamma or offset_x/y/z."))
    vary: bool = Field(description="True to make it an optimization variable, false to freeze it.")
    zooms: list[int] | None = Field(None, description="For a zoomed value: the zoom positions this is about; the others stay "
                                    "as they are. Omit for all.")


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_surface(
    surface: int,
    radius: float | None = None,
    thickness: float | None = None,
    glass: str | None = None,
    clear_aperture: float | None = None,
    release_solves: bool = False,
    mirror: bool | None = None,
) -> dict[str, Any]:
    """Change a surface's radius, thickness, glass or clear aperture, or make it a mirror, and confirm it.

    Give only the fields to change. `radius` 0 means flat. `glass` is a
    catalog name such as `NBK7_SCHOTT`, or `AIR`. Every change is read back;
    one that did not stick is reported as a failure and later fields are not
    applied. A thickness or curvature held by a solve (e.g. PIM on the last
    thickness) is refused unless `release_solves` is true, which removes the
    solve first. Returns before/after values and the new EFL.

    `mirror` true makes the surface reflect, false refract again. Thicknesses
    are measured along +z and light runs along -z after an odd number of
    mirrors, so they are normally negative after one mirror, positive after
    two, and so on, also after a fold with `set_decenter`'s bend. Signs are not
    turned for you: give this surface's `thickness` with its new sign in the
    same call, and then the ones named in `thickness_signs`, with the image's
    defocus if it is named. Radii do not
    change sign. A mirror has the same medium on both sides, so the glass that
    followed the surface is dropped; to refract again give `glass` as well.
    """
    return edits.set_surface(engine, surface, radius, thickness, glass, clear_aperture, release_solves, mirror)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_asphere(
    surface: int,
    conic: float | None = None,
    coefficients: dict[str, float] | None = None,
    shape: Literal["sphere", "conic", "even_asphere", "odd_asphere", "qbfs", "qcon"] | None = None,
    normalization_radius: float | None = None,
    discard: bool = False,
) -> dict[str, Any]:
    """Set a surface's conic constant and aspheric coefficients, or its type. All or nothing, confirmed by read-back.

    Name each coefficient by its power of the radial height r, never by
    letter: {"r^4": 1.2e-6, "r^6": -3e-9}. The sag is c r^2 / (1 + sqrt(1 -
    (1+K) c^2 r^2)) + the sum of coefficient times power, in lens units, so an
    r^4 coefficient given in mm changes by 1000 in cm. K is `conic`: 0 sphere,
    -1 parabola, below -1 hyperbola. Values not given stay as they are.

    Without `shape`, a sphere becomes a conic or an even_asphere (r^4 to r^20,
    even powers) as the values need. odd_asphere has r^1 to r^30 (r^2 also
    changes the focal length). qbfs and qcon take Forbes coefficients Q0, Q1,
    ... in lens units, with `normalization_radius`; qbfs has no conic. If the
    new type cannot hold a value or variable the surface has, the call is
    refused unless `discard` is true. So a sphere again is shape "sphere" with
    `discard`.

    Refused: zoomed and picked-up values, which CODE V would overwrite at every
    zoom position or ignore. `sag` is at the clear semi-diameter, beside that of
    the sphere of the same radius. `also_changed` lists surfaces that followed.
    """
    return shape_edits.set_asphere(engine, surface, shape, conic, coefficients, normalization_radius, discard)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_decenter(
    surface: int,
    kind: Literal["basic", "decenter_and_return", "bend", "reverse", "return", "none"] | None = None,
    decenter_x: float | None = None,
    decenter_y: float | None = None,
    decenter_z: float | None = None,
    tilt_alpha: float | None = None,
    tilt_beta: float | None = None,
    tilt_gamma: float | None = None,
    offset_x: float | None = None,
    offset_y: float | None = None,
    offset_z: float | None = None,
    return_to: int | None = None,
    discard: bool = False,
) -> dict[str, Any]:
    """Decenter or tilt a surface, and say what that does to those after it. All or nothing, confirmed by read-back.

    `kind`: basic also moves every surface after this one. decenter_and_return
    moves this surface alone, as for a tilted element or a tolerance study.
    bend is for a fold mirror: the axis after it is tilted twice, so it follows
    the reflected ray (45 degrees folds it by 90); thicknesses after it are
    then negative. reverse undoes, on a later surface, a basic decenter with the
    same values. return puts this surface and those after it back in line with
    surface `return_to`. none removes the decenter. Without `kind` it stays,
    or is basic for a surface that has none (decenter_and_return for the object
    and image, which can have no other).

    Decenters are in lens units and come first, then the tilts, in degrees, in
    the order alpha, beta, gamma. Positive alpha tilts the surface's +z axis
    toward +y, positive beta toward -x, and positive gamma turns +x toward +y.
    The offsets move the point it tilts about. Values not given stay.

    Refused: zoomed and picked-up values, a bend on a surface that does not
    reflect, and a return that would drop the surface's own tilts, unless
    `discard` is true. `next_surface` is where the following surface stands
    before and after, in the coordinates of surface 1.
    """
    return shape_edits.set_decenter(engine, surface, kind, {
        "decenter_x": decenter_x, "decenter_y": decenter_y, "decenter_z": decenter_z, "tilt_alpha": tilt_alpha,
        "tilt_beta": tilt_beta, "tilt_gamma": tilt_gamma, "offset_x": offset_x, "offset_y": offset_y, "offset_z": offset_z,
    }, return_to, discard)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def replace_glass(new: str, old: str | None = None, surfaces: list[int] | None = None) -> dict[str, Any]:
    """Change one glass for another on several surfaces in one call, confirmed by read-back.

    Say where with either `old`, the glass to replace wherever the lens has it
    (`F15_SCHOTT`; without a catalog, that name from any), or `surfaces`, the
    numbers of the surfaces that the glass follows. All or nothing: if any
    surface does not take the new glass, the lens is put back as it was.
    `also_changed` lists other surfaces whose glass followed, through a pickup.
    Radii and thicknesses are not adjusted: `first_order` shows the focal
    length before and after.
    """
    return edits.replace_glass(engine, new, surfaces, old)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_variables(changes: list[VariableChange], release_solves: bool = False) -> dict[str, Any]:
    """Make values variable for optimization, or freeze them: radii, thicknesses, glasses, conic constants,
    aspheric coefficients, decenters and tilts.

    Each change is confirmed by read-back, and if one does not take, the lens
    is put back as it was. Varying a value held by a
    solve (e.g. the PIM image thickness) would delete the solve, so the whole
    request is refused unless `release_solves` is true. Making a glass
    variable replaces it with a fictitious glass model.

    A coefficient or tilt has to be there first, if only as 0: `set_asphere`
    and `set_decenter` add them. A zoomed value varies at every zoom position, each on
    its own, or only at those in `zooms`.
    """
    return edits.set_variables(engine, [c.model_dump() for c in changes], release_solves)


@mcp.tool(annotations=_read_only())
def list_variables() -> dict[str, Any]:
    """Current optimization variables, couplings and solves.

    Covers every kind of variable: radii, thicknesses and glasses, and by CODE V's
    names aspheric, grating, decenter and other coefficients, with the zoom
    positions of a zoomed value. `name` says what such a value is (r^4, conic,
    tilt_alpha), as `set_variables` takes it. `note` says what holds for values
    not listed.
    """
    return edits.list_variables(engine)


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def insert_surface(
    at: int,
    radius: float | None = None,
    thickness: float | None = None,
    glass: str | None = None,
) -> dict[str, Any]:
    """Insert a surface before current surface `at`; later surfaces renumber up by one.

    Without other arguments the new surface is flat, air and zero thickness.
    """
    return edits.insert_surface(engine, at, radius, thickness, glass)


@mcp.tool(annotations=_changes(destructive=True, idempotent=False))
def delete_surface(surface: int) -> dict[str, Any]:
    """Delete a surface (not the object or image); later surfaces renumber down by one."""
    return edits.delete_surface(engine, surface)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_stop(surface: int) -> dict[str, Any]:
    """Move the aperture stop to `surface` (not the object or image), confirmed by read-back.

    Returns the old and new stop surface and the first-order data afterwards.
    """
    return edits.set_stop(engine, surface)


@mcp.tool(annotations=_changes(destructive=True, idempotent=False))
def reverse_system(discard: bool = False) -> dict[str, Any]:
    """Turn the whole system end for end, so the light goes through it backwards, and prove that nothing else changed.

    Runs CODE V's reverse macro and corrects what it leaves wrong. The old
    image becomes the object: `before` and `after` give the aperture (the NA
    the lens had at its image), fields (the image points of the old chief
    rays), vignetting, stop, wavelengths and distances. An object at infinity
    becomes an image at infinity, and the reverse.

    All or nothing: every statement of the lens must be there again in its new
    place, and the reference rays of every field and zoom position must pass
    the same points of every surface (`verified`). If not, the lens is left as
    it was and `error_detail` says what does not come through, e.g. some
    gradient-index or non-sequential parts.

    Solves and pickups cannot be taken over. The call then fails and lists them
    in `needs_discard`; with `discard` true they go and their present values
    stay. Ask the user first unless they said so. `rays_failing` names edge
    rays that no longer get through from the new object points.
    """
    return reverse.reverse_system(engine, discard)


# -- zoom positions -------------------------------------------------------------


class ZoomChange(BaseModel):
    parameter: str = Field(description=(
        "With `surface`: radius, thickness, glass, clear_aperture, conic, an aspheric coefficient (r^4, Q0), decenter_x/y/z, "
        "tilt_alpha/beta/gamma, offset_x/y/z. With `field`: field_x, field_y, field_weight, vuy, vly, vux, vlx. With `wavelength`: "
        "wavelength_weight. Alone: epd, fno, na, nao, reference_wavelength, stop, paraxial_image_solve (true refocuses the last "
        "thickness)."))
    surface: int | None = Field(None, description="Surface number (0 is the object).")
    field: int | None = Field(None, description="Field number.")
    wavelength: int | None = Field(None, description="Wavelength number.")
    values: list[bool | float | str | None] | None = Field(None, description="One value per zoom position; null leaves that one.")
    value: bool | float | str | None = Field(None, description="With `position`, the value there. Without, the value at every "
                                             "position, which is then no longer zoomed.")
    position: int | None = Field(None, description="The zoom position that `value` is for.")


@mcp.tool(annotations=_changes(destructive=True, idempotent=False))
def set_zoom(
    positions: int | None = None,
    changes: list[ZoomChange] | None = None,
    titles: list[str | None] | None = None,
    copy_position: int | None = None,
    remove_positions: list[int] | None = None,
    vignetting: Literal["keep", "recompute"] = "keep",
) -> dict[str, Any]:
    """Set up and change the zoom positions (configurations) of a lens. All or nothing, read back at every position.

    `positions` is how many there are: new ones repeat the last, fewer drops
    the last ones, 1 takes the lens back to its first position.
    `copy_position` adds a copy right after that position; `remove_positions`
    drops those you name. Give one of the three. `titles` has one per
    position (null leaves one, [] removes them); the first is also the lens's title.

    `changes` come after that. Each gives either `values`, one per position,
    or `value` with `position` to change one and leave the others, or `value`
    alone to make it the same everywhere again. A value not zoomed yet
    becomes zoomed. A zoom whose groups move is `thickness` at each air space
    that changes, usually with `paraxial_image_solve` true so that every
    position is in focus, and `field_y` and `fno` where they differ.

    `zoom` is the lens afterwards, as in `get_system_data`, and `first_order`
    gives the focal length and more at every position. `lost` lists what was given
    up: every value of the positions removed, and those a value had before it
    became the same. `also_changed` lists other zoomed values that moved, e.g.
    through a solve. Vignetting factors do not follow fields or aperture:
    'recompute' sets them at every position.

    All other edit tools refuse a value that is zoomed. To optimize, use
    `optimize` with `zooms` in its variables, constraints with 'Z2' in
    `qualifiers`, and `zoom_weights`.
    """
    return zoom_edits.set_zoom(engine, positions, copy_position, remove_positions, titles,
                               [c.model_dump() for c in changes] if changes else None, vignetting)


# -- snapshots ----------------------------------------------------------------


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def save_snapshot(label: str | None = None, note: str | None = None, overwrite: bool = False) -> dict[str, Any]:
    """Save the current lens under a label so it can be restored later.

    Take one before a risky change. Without a label one is generated
    (`snap-001`, ...). Snapshots persist across server restarts.
    """
    return snapshots.save_snapshot(engine, label, note, overwrite)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True), meta=_ask_meta())
def restore_snapshot(label: str) -> dict[str, Any]:
    """Replace the current lens with a snapshot, and verify it matches what was saved.

    Unsaved changes to the current lens are lost; snapshot it first if needed.
    """
    return snapshots.restore_snapshot(engine, label)


@mcp.tool(annotations=_read_only())
def list_snapshots() -> dict[str, Any]:
    """Saved snapshots, oldest first, with title, EFL and surface count. Never starts CODE V.

    Labels starting `auto-` were taken automatically before long commands;
    the newest 20 are kept.
    """
    return snapshots.list_snapshots(engine)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True), meta=_ask_meta())
def delete_snapshot(label: str) -> dict[str, Any]:
    """Delete a saved snapshot and its .len file. This cannot be undone.

    A label that ends in `*` deletes every snapshot that begins so, listed in
    `deleted`. `search-1-*` discards the solutions of that global search, and
    the search's own files with them, those not kept as snapshots included.
    """
    return search.delete_snapshot(engine, label)


# -- analyses -----------------------------------------------------------------


@mcp.tool(annotations=_read_only())
def get_rms_spot(zoom: int = 1, fields: list[int] | None = None) -> dict[str, Any]:
    """RMS spot diameter per field, in lens units (polychromatic, nominal focus).

    `fields` is a list of field numbers; omit it for all fields. `warnings`
    says when a user aperture on the stop, not the EPD, FNO or NA, sets the beam.
    """
    return analyses.rms_spot(engine, zoom, fields)


@mcp.tool(annotations=_read_only())
def get_wavefront_error(
    zoom: int = 1,
    wavelength: int = 0,
    nrd: int = 0,
    best_focus: bool = False,
    fields: list[int] | None = None,
) -> dict[str, Any]:
    """RMS wavefront error (waves) and Strehl ratio per field.

    `wavelength` is a wavelength number, or 0 for polychromatic. `nrd` is rays
    across the pupil diameter (0 uses CODE V's default of 20). With
    `best_focus`, each field is evaluated at its own best focus and
    `focus_shift` reports where that is.

    Two Strehl values: `strehl_marechal` comes from the RMS error and is null
    above 0.15 waves, where that approximation fails; `strehl_psf` is measured
    from the PSF, is valid at any aberration level, and is given at nominal
    focus only. Do not rely on it where `strehl_psf_reliable` is false: the
    PSF overfills its grid there.

    `wavelength_nm` is the wavelength that waves are counted in. For a
    polychromatic result it is an effective one, explained in `note`.
    """
    return analyses.wavefront_error(engine, zoom, wavelength, nrd, best_focus, fields)


@mcp.tool(annotations=_read_only())
def get_field_aberrations(zoom: int = 1) -> dict[str, Any]:
    """Distortion and astigmatic field curves across the field, from CODE V's FIE.

    Rows at every 10% of the maximum field give distortion (%), the sagittal
    (X) and tangential (Y) focus positions relative to the image surface, the
    same measured from the on-axis focus (the field curves), and the
    astigmatic difference. Read `sign_convention`: negative focus values lie
    in front of the image surface, on the lens side. Reference wavelength only.
    """
    return analyses.field_aberrations(engine, zoom)


@mcp.tool(annotations=_read_only())
def get_mtf(
    frequencies: list[float],
    zoom: int = 1,
    fields: list[int] | None = None,
    diffraction: bool = True,
    nrd: int = 0,
    frequency_space: Literal["image", "object"] = "image",
) -> dict[str, Any]:
    """MTF modulation per field and spatial frequency, at azimuths 0 and 90.

    `frequencies` are in cycles/mm at the image, or on the object with
    `frequency_space` "object", for a specification written there. Do not
    convert by hand: each is then divided by the real magnification at that
    field and azimuth, which distortion makes differ from the paraxial one,
    and every row gives the magnification and both frequencies. Refused for an
    object at infinity and for an afocal system.

    For fields along Y, azimuth 0 is radial and 90 is tangential. Each row
    also gives the diffraction-limit modulation at that frequency. Set
    `diffraction` false for geometrical MTF. `nrd` 0 uses CODE V's default of
    60. `warnings` says when a user aperture on the stop, not the EPD, FNO or
    NA, sets the beam.
    """
    return analyses.mtf(engine, frequencies, zoom, fields, diffraction, nrd, frequency_space == "object")


@mcp.tool(annotations=_read_only())
def get_mtf_through_focus(
    frequencies: list[float],
    zoom: int = 1,
    fields: list[int] | None = None,
    shift: Literal["image", "object"] = "image",
    focus_range: list[float] | None = None,
    steps: int = 21,
    threshold: float | None = None,
    frequency_space: Literal["image", "object"] = "image",
    diffraction: bool = True,
    nrd: int = 0,
) -> dict[str, Any]:
    """MTF through focus: best focus per field, the best compromise over the fields, and the depth of focus or of field.

    Moves the image surface (`shift` "image", depth of focus) or a finite
    object without refocusing (`shift` "object", depth of field), and gives the
    modulation at each of `positions`, 0 being where it is now. Positive is away
    from the lens for both. The lens, its solves and variables are put back.

    Per frequency: `curves` for every field and azimuth (0 radial, 90
    tangential, for fields along Y) with `best_focus`; `fields`, the best focus
    of each field; `all_fields`, the focus at which the lowest modulation of
    all is highest, and what each field gets there. With `threshold`, a
    modulation such as 0.3, each has `depth`: the range around its best focus
    that stays at or above it, or null if it never gets there. The depth of
    `all_fields` is the one that holds for the whole image.

    `focus_range` is [from, to] in lens units, by default set from the f-number
    and lowest frequency. If `at_range_end` or `beyond_range` appears, widen it.
    `frequency_space` is as for `get_mtf`.
    """
    return focus.through_focus(engine, frequencies, zoom=zoom, fields=fields, shift=shift, focus_range=focus_range, steps=steps,
                               threshold=threshold, object_space=frequency_space == "object", diffraction=diffraction, nrd=nrd)


# -- requirements (the spec sheet) ----------------------------------------------


class Requirement(BaseModel):
    quantity: Literal[
        "efl", "fno", "na", "epd", "back_focus", "overall_length", "total_track", "lens_diameter",
        "edge_thickness", "center_thickness", "magnification", "mtf", "depth_of_focus",
        "rms_spot_diameter", "rms_wavefront", "strehl", "distortion",
    ] = Field(description="efl; fno and na (image side; working values for a finite object); epd; back_focus (last "
              "surface to image); overall_length (first to last surface, without the image distance); total_track "
              "(first surface to image); lens_diameter (largest clear diameter of any glass or mirror surface, without "
              "edge allowance); edge_thickness and center_thickness (of every glass element, each on its own; as "
              "check_manufacturability measures them); magnification (image size over object size, positive whether or not the image is "
              "inverted); mtf (modulation 0 to 1); depth_of_focus (width of the range of image positions in which the "
              "modulation at `frequency` stays at or above `threshold` in every named field and both azimuths, around "
              "their best common focus, as get_mtf_through_focus gives it); rms_spot_diameter (a diameter, not a radius); rms_wavefront "
              "(waves); strehl (0 to 1, from the PSF); distortion (largest size over the field, in %). Lengths are in "
              "lens units.")
    target: float | None = Field(default=None, description="Wanted value; needs `tolerance`.")
    tolerance: float | None = Field(default=None, description="Allowed deviation from `target`, plus and minus.")
    min: float | None = Field(default=None, description="Lowest value allowed.")
    max: float | None = Field(default=None, description="Highest value allowed. Can be given with `min`.")
    frequency: float | None = Field(default=None, description="For mtf and depth_of_focus: cycles/mm at the image (afocal: per angle unit).")
    frequency_space: Literal["image", "object"] | None = Field(default=None, description="'object' if `frequency` is in "
                                                               "cycles/mm on the object, which must be at a finite distance.")
    threshold: float | None = Field(default=None, description="For depth_of_focus: a modulation, 0 to 1.")
    azimuth: Literal["tan", "rad"] | None = Field(default=None, description="For mtf; omit for the worse of both.")
    wavelength: int | None = Field(default=None, description="For rms_wavefront and strehl: a wavelength number; omit "
                                   "for polychromatic.")
    fields: list[int] | None = Field(default=None, description="Field numbers it applies to; omit for all.")
    zooms: list[int] | None = Field(default=None, description="Zoom positions it applies to; omit for all active ones.")
    note: str | None = Field(default=None, description="Where it comes from, e.g. 'customer spec 3.2'.")


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_requirements(requirements: list[Requirement] | None = None, remove: list[str] | None = None,
                     copy_from: str | None = None) -> dict[str, Any]:
    """Record what the current lens must achieve: its spec sheet, for check_requirements and compare_versions.

    Each requirement is a target with a tolerance, a min, a max, or a min and a
    max. They add to those already recorded; one on the same quantity,
    frequency, threshold, azimuth, wavelength, fields and zooms replaces the earlier one,
    listed in `replaced`. `remove` takes ids (from list_requirements). All or
    nothing.

    Kept on disk under the lens's title, across restarts, so the lens needs a
    title of its own. If its title changes, `copy_from` the old title carries
    the requirements over. Each is recorded for the units, fields and zoom
    positions of the moment: open the right lens and set its fields first. The
    lens is not changed.
    """
    return spec_sheets.set_requirements(engine, [r.model_dump() for r in requirements or []], remove, copy_from)


@mcp.tool(annotations=_read_only())
def list_requirements(lens: str | None = None) -> dict[str, Any]:
    """The requirements recorded for the current lens, or for the one titled `lens`, and which lenses have any.

    Never starts CODE V: while it is not running there is no current lens, so
    give `lens`.
    """
    return spec_sheets.list_requirements(engine, lens)


@mcp.tool(annotations=_read_only())
def check_requirements(lens: str | None = None) -> dict[str, Any]:
    """Check the current lens against its recorded requirements: pass or fail, the margin and the worst field for each.

    `verdict` is "pass" only if every requirement was measured and met, "fail"
    if any failed, and "incomplete" if none failed but some are `not_checked`,
    each with the reason: a ray failure, a value CODE V flags as unreliable, a
    lens type the measurement does not cover, or a field that is no longer the
    one the requirement was recorded for. `warnings` says what else has changed
    since then, such as the aperture. All values are nominal, without
    tolerances.

    Uses the requirements recorded under the lens's title and refuses if there
    are none. `lens` names another title's requirements instead: only when the
    user confirms that they are for this lens too.
    """
    return compliance.check(engine, lens)


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def compare_versions(snapshots: list[str], include_current: bool = True, lens: str | None = None) -> dict[str, Any]:
    """Compare snapshots, and the current lens, on the same recorded requirements, side by side.

    Per requirement: each version's value, status and margin, and the version
    with the largest margin (`best`; null on a tie). Per version: its verdict,
    as from check_requirements. Each snapshot is opened in turn and the
    session's lens, with its variables and tolerances, is put back and verified
    after each. Versions with different titles are refused unless `lens` names
    the title whose requirements to use.
    """
    return compliance.compare(engine, snapshots, include_current, lens)


# -- manufacturability ----------------------------------------------------------


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def check_manufacturability(
    min_edge: float | None = None,
    min_center: float | None = None,
    max_diameter_to_thickness: float | None = None,
    max_thickness_to_diameter: float | None = None,
    min_air_gap: float | None = None,
    snapshot: str | None = None,
    max_growth_percent: float | None = None,
) -> dict[str, Any]:
    """Edge and centre thickness of every element and air gap, and what is hard or impossible to make.

    `elements` gives each element's diameter, centre and edge thickness, the
    sag of both surfaces at their clear apertures, and the margin of the edge
    above its limit; `air_gaps` the distance on the axis and at the edge.
    `findings` lists surfaces that cross, thicknesses and
    diameter-to-thickness ratios beyond their limit, and those within 10% of
    it (`near_limit`), each with its margin. With `snapshot`, also clear
    diameters that grew since then by more than `max_growth_percent`.

    Limits are in lens units. Without them, shop rules of thumb are used,
    which `limits` states: tell the user they are not their supplier's.
    `cemented_interfaces` lists where elements are bonded: a shared surface, a
    layer thinner than 0.1 mm (which then counts as cement, not as an element)
    or two surfaces in contact, whose radii must match.

    `not_judged` lists what the check cannot judge (mirrors, tilted or
    non-rotational surfaces, model, private and gradient glasses), with the
    reason. `verdict` is about the rest: "fail" if something is impossible or
    beyond a limit you gave, "review" if only beyond a rule of thumb, "pass" if
    all of the lens was judged and nothing is, "pass_where_judged" if nothing
    is but `not_judged` is not empty, or "nothing_judged". `summary` says it in
    words. Never call what is in `not_judged` fine. The lens is not changed; with `snapshot` it is put back, and
    verified, after the snapshot was looked at.
    """
    limits = {"min_edge": min_edge, "min_center": min_center, "max_diameter_to_thickness": max_diameter_to_thickness,
              "max_thickness_to_diameter": max_thickness_to_diameter, "min_air_gap": min_air_gap,
              "max_growth_percent": max_growth_percent}
    return manufacturability.check(engine, limits, snapshot)


# -- plots --------------------------------------------------------------------


@mcp.tool(structured_output=False, annotations=_changes(destructive=False, idempotent=False))  # images are content items, not JSON
def plot(
    kind: Literal["layout", "ray_fan", "field_curves", "spot", "mtf", "psf"],
    settings: str | None = None,
    max_pixels: int = 1600,
    zoom: int | None = None,
) -> list[Any]:
    """Render a CODE V plot of the current lens and return it as an image.

    - `layout`: 2D lens drawing with ray bundles (check element shapes,
      edge thickness, clearances, vignetting)
    - `ray_fan`: transverse ray aberration fans per field and wavelength
    - `field_curves`: astigmatic field curves, distortion and lateral colour
    - `spot`: spot diagrams per field
    - `mtf`: MTF versus frequency per field
    - `psf`: point spread function, one image per field

    A zoomed lens gives an image or more for each zoom position, or only for `zoom`.

    `settings` is optional option sub-commands placed before GO, e.g.
    `MFR 100` for MTF or `NRD 41` for spot, separated by `;`. Each must be a
    command word and plain arguments: no quotes, paths, `!`, parentheses, or
    commands that leave the option (GO, CAN, IN, SAV and the like). Full-size PNGs are kept on disk
    (paths in the summary); the returned images are scaled to `max_pixels`
    on the long side. The first item is a JSON summary; check its `ok`. No
    images are returned when `ok` is false.
    """
    result = plots.render(engine, kind, settings, max_pixels, zoom)
    images = result.pop("images", [])
    result["images"] = [info for _, info in images]
    if not result["ok"]:
        # A failed run may still draw a default plot; do not show it as the answer.
        return [result]
    return [result, *(Image(data=data, format="png") for data, _ in images)]


# -- reference (no engine, no licence) ---------------------------------------

REFERENCE_OFF = (
    "{what} are off. Keysight's CODE V licence (EULA §4.4) bars using CODE V's "
    "documentation and data as prompt input to generative AI, and these tools send exactly that, so "
    "codev-mcp leaves them off unless the user turns on the 'Manual and glass tools' setting "
    "(CODEV_REFERENCE_TOOLS). Whether to turn it on is the user's decision under their own CODE V licence."
)


def _reference_off(what: str = "The manual and glass tools") -> dict[str, Any] | None:
    if settings.reference_tools():
        return None
    return {"ok": False, "error_detail": REFERENCE_OFF.format(what=what[0].upper() + what[1:]), "setting": "CODEV_REFERENCE_TOOLS"}



@mcp.tool(annotations=_read_only())
def reference_status() -> dict[str, Any]:
    """Whether the local manual and glass reference data is built, and what it holds.

    While or after `build_reference_data` runs in this server, `build` reports it.
    """
    out = reference.status()
    out["reference_tools_enabled"] = settings.reference_tools()
    if build_data.background.status()["state"] != "not started":
        out["build"] = build_data.background.status()
    return out


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def build_reference_data(codev_dir: str | None = None, rebuild: bool = False,
                         wait_seconds: float = 0) -> dict[str, Any]:
    """Build the local manual and glass reference data from the user's CODE V install.

    Indexes the CODE V help for `search_manual` and loads the glass catalogs for
    `lookup_glass` and `search_glass`. Uses no CODE V session and no licence
    seat; the data stays on this machine. It takes a few minutes, so this
    starts the build in the background and returns: call again (or
    `reference_status`) to follow it, optionally with `wait_seconds` (up to
    60) to wait for it to finish. Does nothing if the data is already built,
    unless `rebuild` is true (after a CODE V update, for instance).

    `codev_dir` is the CODE V install folder; by default it comes from the
    CODE V install folder setting, else from CODE V's COM registration.
    """
    if off := _reference_off():
        return off
    bg = build_data.background
    if bg.running:
        bg.wait(min(max(wait_seconds, 0), 60))
        return {"ok": True, **bg.status(), "started": False}
    current = reference.status()
    if current.get("built") and not rebuild and bg.status()["state"] != "failed":
        return {"ok": True, "state": "already built", "started": False,
                "built_at": current.get("built_at"), "database": current.get("database"),
                "note": "Pass rebuild=true to build it again."}
    install = Path(codev_dir).expanduser() if codev_dir else reference.find_install_dir()
    if install is None or not install.is_dir():
        return {"ok": False, "started": False,
                "error": (f"CODE V install folder {install} not found. " if install else
                          "Could not find the CODE V install folder from CODE V's COM registration. ")
                + "Pass codev_dir, or set the CODE V install folder setting (CODEV_DIR)."}
    started = bg.start(install, reference.build_path())
    bg.wait(min(max(wait_seconds, 0), 60))
    out = {"ok": True, **bg.status(), "started": started.get("started", False)}
    if out["state"] == "failed":
        out["ok"] = False
    return out


@mcp.tool(annotations=_read_only())
def diagnose() -> dict[str, Any]:
    """Check this codev-mcp install and say how to fix what is wrong. Never starts CODE V.

    Checks Python and packages, which CODE V install the COM registration
    points at (and stale registrations), whether this process's AppData is
    redirected (as inside the Claude desktop app) and the folders are visible to
    CODE V, the reference data, leftover background CODE V processes, and the
    settings. Each check is PASS, INFO, WARN or FAIL, with a remedy for the
    last two. To check that CODE V itself starts and a licence is available,
    call `start_session`.
    """
    checks = [asdict(c) for c in doctor.run(engine=False)]
    failed = [c["name"] for c in checks if c["status"] == "FAIL"]
    warned = [c["name"] for c in checks if c["status"] == "WARN"]
    out = {"ok": not failed, "failed": failed, "warned": warned, "checks": checks}
    if failed:
        out["error_detail"] = "Failed checks: " + ", ".join(failed) + ". Each check's remedy says how to fix it."
    return out


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def export_support_bundle() -> dict[str, Any]:
    """Zip this server's log and a diagnosis into one file for a bug report. Never starts CODE V.

    The zip goes in the data folder's `support` folder. It holds the log (tool
    calls and CODE V command texts, which can include file paths) and the
    versions, settings and `diagnose` checks; no lens files, snapshots or
    plots. Nothing is sent anywhere: the user attaches it to a GitHub issue or
    sends it themselves.
    """
    info = {
        "codev_mcp_version": __version__,
        "python": sys.version,
        "platform": platform.platform(),
        "session": {"mode": engine.mode, "running": engine.running, "attached_window": engine.attached_window,
                    **engine.idle_status()},
        "settings": {name: settings.env(name) for name in (
            "CODEV_IDLE_MINUTES", "CODEV_MCP_DATA", "CODEV_DIR", "CODEV_REFERENCE_TOOLS", "CODEV_REQUIRE_APPROVAL",
            "CODEV_PROGID", "CODEV_START_DIR")},
        "settings_warnings": settings.warnings(),
        "log_file": str(logs.folder() / logs.FILE_NAME),
        "checks": [asdict(c) for c in doctor.run(engine=False)],
    }
    path, names = support.export(info)
    return {"ok": True, "file": str(path), "contains": names,
            "note": "Nothing was sent. Attach this file to a GitHub issue, or send it by hand. It holds the log "
                    "(CODE V commands and file paths) and the diagnosis, but no lens files."}


@mcp.tool(annotations=_read_only())
def search_manual(query: str, section: str | None = None, limit: int = 8) -> dict[str, Any]:
    """Full-text search of the CODE V help (commands, options, macro functions).

    Returns page ids, titles and snippets; read a page with `read_manual_page`.
    `section` narrows to one help section, e.g. `optimization`, `tolerancing`,
    `macroplus`, `lens_system`, `api` (see `reference_status`). Works without
    a CODE V session.
    """
    return _reference_off() or reference.search_manual(query, section, limit)


@mcp.tool(annotations=_read_only())
def read_manual_page(page_id: int, offset: int = 0, max_chars: int = 6000) -> dict[str, Any]:
    """Text of one help page. Long pages come in chunks; pass `next_offset` to continue."""
    return _reference_off() or reference.read_manual_page(page_id, offset, max_chars)


@mcp.tool(annotations=_read_only())
def lookup_glass(name: str, catalog: str | None = None) -> dict[str, Any]:
    """Catalog data for a glass: nd, Vd, transmission range, CTE, properties, availability.

    `availability_tier` puts the catalogs' own availability codes on one scale:
    preferred, standard, inquiry, discontinued, or unknown for a code that has
    no known place on it. Accepts a bare name (`NBK7`) or CODE V's `NAME_CATALOG` form (`NBK7_SCHOTT`).
    Suggests similar names when there is no exact match. Works without a session.
    """
    return _reference_off() or reference.lookup_glass(name, catalog)


@mcp.tool(annotations=_read_only())
def search_glass(
    nd: float,
    vd: float,
    nd_tolerance: float = 0.01,
    vd_tolerance: float = 2.0,
    catalogs: list[str] | None = None,
    limit: int = 15,
    include_discontinued: bool = False,
    rank_by: Literal["distance", "availability"] = "distance",
) -> dict[str, Any]:
    """Glasses near a point on the glass map (nd, Vd), nearest first.

    Use to find substitutes or candidates for a glass swap. `catalogs` limits
    the search, e.g. `["SCHOTT", "OHARA"]`. Discontinued glasses are left out
    unless `include_discontinued` is true. `availability_tier` compares across
    catalogs, unlike `availability`, the catalog's own wording: preferred,
    standard, inquiry (made rarely or on request), discontinued, or unknown.
    `rank_by` "availability" sorts by that tier first, then by distance.
    """
    if off := _reference_off():
        return off
    return reference.search_glass(
        nd, vd, nd_tolerance, vd_tolerance, catalogs, limit, include_discontinued, rank_by
    )


@mcp.tool(annotations=_read_only())
def find_catalog_lens(
    part: str | None = None,
    vendor: str | None = None,
    efl: float | None = None,
    diameter: float | None = None,
    form: Literal["plano-convex", "biconvex", "plano-concave", "biconcave", "meniscus", "cemented", "aspheric", "cylindrical", "other"]
    | None = None,
    tolerance_percent: float = 10.0,
    limit: int = 10,
) -> dict[str, Any]:
    """Look up an off-the-shelf lens by part number, or search the vendor catalogs near a specification.

    With `part`: its prescription (radii, thicknesses, glasses, clear and edge
    semi-diameters), focal length and diameter, in mm. Without: parts whose
    `efl` and `diameter` (mm) are within `tolerance_percent`, nearest first,
    narrowed by `form` ("cemented" is a doublet or triplet) and `vendor`, a name
    such as Edmund or Thorlabs, or CODE V's two letters. Works without a CODE V
    session. The catalogs ship with CODE V: they can be out of date, and
    availability is not checked, which you must pass on to the user.
    """
    if off := _reference_off("the vendor catalog tools"):
        return off
    return catalog_lenses.find(reference.find_install_dir(), part, vendor, form, efl, diameter, tolerance_percent, limit)


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def insert_catalog_lens(
    part: str,
    at: int,
    vendor: str | None = None,
    reversed: bool = False,
    space_before: float | None = None,
    space_after: float | None = None,
) -> dict[str, Any]:
    """Insert an off-the-shelf lens from the vendor catalogs before surface `at`, confirmed by read-back; all or nothing.

    It keeps the part's clear and edge apertures, so drawings and vignetting are
    of its real size. `reversed` turns it end for end; `orientation` in the result
    says which side faces the object: tell the user, since it matters for an
    achromat. `space_before` is the distance from surface `at` - 1 to the lens
    (needed before the image surface), `space_after` the one behind it, in lens
    units. A paraxial image solve is kept. Name the `vendor` if two have the
    number. Look the part up with `find_catalog_lens` first.
    """
    if off := _reference_off("the vendor catalog tools"):
        return off
    return catalog_lenses.insert(engine, reference.find_install_dir(), part, at, vendor, reversed, space_before, space_after)


# -- optimization -------------------------------------------------------------


class Constraint(BaseModel):
    quantity: str = Field(description="CODE V constraint keyword, e.g. EFL, BFL, OAL, IMD, DST, CT, ET.")
    qualifiers: str = Field("", description="Optional qualifiers, e.g. 'S3', 'S1..11', 'Z2'. On a zoomed lens a constraint "
                            "holds at zoom position 1 unless it names another, one position per constraint.")
    equals: float | None = Field(None, description="Target value (equality constraint).")
    min: float | None = Field(None, description="Lower bound.")
    max: float | None = Field(None, description="Upper bound.")


class ThicknessLimits(BaseModel):
    max_center: float | None = Field(None, description="MXT: maximum element center thickness.")
    min_center: float | None = Field(None, description="MNT: minimum element center thickness.")
    min_edge: float | None = Field(None, description="MNE: minimum element edge thickness.")
    min_air_axial: float | None = Field(None, description="MNA: minimum axial air space.")
    min_air_edge: float | None = Field(None, description="MAE: minimum edge air space.")


@mcp.tool(annotations=_changes(destructive=True, idempotent=False))
def optimize(
    constraints: list[Constraint] | None = None,
    variables: list[VariableChange] | None = None,
    thickness_limits: ThicknessLimits | None = None,
    field_weights: list[float] | None = None,
    error_function: Literal["ray", "wavefront"] = "ray",
    cycles: int = 25,
    wait_s: float = 180.0,
    release_solves: bool = False,
    min_improvement: float | None = None,
    zoom_weights: list[float] | None = None,
) -> dict[str, Any]:
    """Run CODE V's optimization (AUT) from structured settings and report the result.

    `variables` (optional) are applied first, as with set_variables; otherwise
    the lens's current variables are used. `constraints` hold targets or
    bounds, e.g. {"quantity": "EFL", "equals": 50} or {"quantity": "OAL",
    "qualifiers": "S1..6", "max": 20}. `thickness_limits` set the general
    thickness constraints, `field_weights` one weight per field (default
    equal), `error_function` "ray" (transverse ray aberrations, the default)
    or "wavefront" (wavefront variance). The lens is snapshotted first.

    Returns the error function after the run (total, aberration and
    constraint parts, from CODE V's database), the per-cycle history, every
    variable before and after, and each constraint's achieved value and
    whether it was met (equality within 1e-4 relative, with the deviation).
    `stopped_because` is AUT's closing message: by default it stops once
    cycles gain under 5% (`min_improvement` sets that fraction) or after
    `cycles`; `hint` says when another run looks worthwhile. If the run
    outlasts `wait_s`, the result says so; call get_optimization_result later.

    On a zoomed lens all active positions are optimized together, and `zoom_weights`
    gives each a weight, multiplied with the field weights. A focal length per
    position is one constraint each: EFL with qualifiers "Z1", "Z2", ... `by_zoom`
    gives the focal length and the RMS spot of every field at each position before
    and after, and each constraint its position and its value before.
    """
    return optimizer.run(
        engine, wait_s,
        variables=[v.model_dump() for v in variables] if variables else None,
        constraints=[c.model_dump() for c in constraints] if constraints else None,
        thickness_limits=thickness_limits.model_dump() if thickness_limits else None,
        field_weights=field_weights, error_function=error_function, cycles=cycles,
        release_solves=release_solves, min_improvement=min_improvement, zoom_weights=zoom_weights,
    )


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def fit_test_plates(
    plates: str,
    surfaces: list[int] | None = None,
    constraints: list[Constraint] | None = None,
    thickness_limits: ThicknessLimits | None = None,
    field_weights: list[float] | None = None,
    error_function: Literal["ray", "wavefront"] = "ray",
    cycles: int = 25,
    units: Literal["mm", "cm", "in"] | None = None,
    max_spot_growth_percent: float | None = None,
    keep_requirements: bool = False,
) -> dict[str, Any]:
    """Fit the lens's radii to a shop's test plates with CODE V's TES, optimizing the rest in between; all or nothing.

    `plates` is the path of the list: one radius per line with its name after it,
    a CSV with a column called radius, or CODE V's PLATES format. The name alone
    (e.g. "optimax") means a list that ships with CODE V, which needs the user's
    CODEV_REFERENCE_TOOLS setting. `units` is needed only if the list does not say
    and the lens's units are wrong for it.

    Every spherical radius of the lens is fitted, frozen ones too, or only
    `surfaces`. Aspheres, zoomed, coupled and solved radii are left alone, with the
    reason; a radius that follows another by a pickup gets its plate from it. What
    is variable now (thicknesses, aspheric coefficients) is optimized between the
    fits, so make the air gaps variable first (`set_variables`), and repeat the
    `constraints` and limits the design was optimized with, as in `optimize`:
    without them the focal length drifts.

    Returns each radius before and after with its plate, the spots and focal length
    before and after, and the spec sheet if the lens has one. The lens is put back
    if anything fails, if the largest RMS spot of all fields and zoom positions grows by more
    than `max_spot_growth_percent`, or, with `keep_requirements`, if a requirement that
    was met no longer is. A snapshot from before is named in the result.
    """
    install = reference.find_install_dir()
    path = Path(plates.strip().strip('"')).expanduser()
    own = path.is_file()
    ships = testplates.is_shipped(path, install) if own else not path.suffix and path.name == str(path)
    if ships and (off := _reference_off("lists of test plates that ship with CODE V")):
        return off
    names: list[str] = []
    if not own and ships:
        found, names = testplates.shipped(plates, install)
        own, path = found is not None, found or path
    if not own:
        return {"ok": False, "error_detail": f"There is no file {path}." + (
            f" The lists that ship with CODE V are: {', '.join(names)}." if names else "")}
    try:
        listed = testplates.load(path)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error_detail": f"The list {path} could not be read: {exc}"}
    return testplates.fit(
        engine, listed, {"file": str(path), **({"title": listed.title} if listed.title else {}), "ships_with_codev": ships}, units,
        surfaces, {"constraints": [c.model_dump() for c in constraints] if constraints else None,
                   "thickness_limits": thickness_limits.model_dump() if thickness_limits else None,
                   "field_weights": field_weights, "error_function": error_function, "cycles": cycles},
        max_spot_growth_percent, keep_requirements)


@mcp.tool(annotations=_read_only())
def get_optimization_result() -> dict[str, Any]:
    """Result of the last optimize run: still executing, or the full report as optimize returns it."""
    return optimizer.result(engine)


# -- global search and ranking ---------------------------------------------------


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def global_search(
    minutes: float,
    constraints: list[Constraint] | None = None,
    variables: list[VariableChange] | None = None,
    thickness_limits: ThicknessLimits | None = None,
    field_weights: list[float] | None = None,
    error_function: Literal["ray", "wavefront"] = "ray",
    cycles: int = 25,
    release_solves: bool = False,
    zoom_weights: list[float] | None = None,
    keep: int = 10,
    release_session: bool = False,
    wait_s: float = 5.0,
) -> dict[str, Any]:
    """Look for different designs with CODE V's Global Synthesis, starting from the current lens, for `minutes`.

    Where `optimize` goes down to the nearest solution, this goes on to others
    with the same elements, for minutes or overnight (up to 10080). The settings
    are those of `optimize`, and `cycles` is the most for each solution. Give
    `thickness_limits`, with min_edge, or many solutions cannot be made; on a
    zoomed lens give a focal length per position. Settings that CODE V does not
    accept are refused before it starts.

    Returns at once. It runs in a CODE V of its own, with a second licence seat,
    so the session stays free, its lens and variables are not changed, and an
    idle timeout does not matter. Starting takes up to a minute.
    `release_session`, for a licence with one seat, gives the session's seat to
    the search; its lens comes back with the next call that needs it, so make
    none until the search is over. Follow with `get_global_search_result`.

    The search ends if this server does, for instance when the client is closed;
    what it had found is then collected by the next call.
    """
    return search.start(
        engine, minutes, keep, release_session, wait_s,
        variables=[v.model_dump() for v in variables] if variables else None,
        constraints=[c.model_dump() for c in constraints] if constraints else None,
        thickness_limits=thickness_limits.model_dump() if thickness_limits else None,
        field_weights=field_weights, error_function=error_function, cycles=cycles,
        release_solves=release_solves, zoom_weights=zoom_weights,
    )


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def get_global_search_result(stop: bool = False, wait_s: float = 0.0, search_name: str | None = None) -> dict[str, Any]:
    """How far a global search is, or its solutions once it is over. `stop` ends it now and keeps what it found.

    While it runs: the solutions found so far, the best error function and the
    one it started from, and `minutes_left`. Looking does not disturb it.

    Once it is over, `solutions` lists the best `keep` as snapshots
    (`search-1-01`, ...), lowest error function first; the current lens stays as
    it is until you `restore_snapshot` one. `duplicates` were nearly the same
    as another, `constraints_unmet` marks a solution that misses a constraint,
    and `not_kept` and `unreadable` say what else there was. Compare them with
    `rank_versions`, not by error function alone.

    Solutions are on disk from the moment they are found. If CODE V, the licence
    server or this server stopped, call this again to collect them.
    `search_name` names an earlier search; the last one otherwise.
    """
    return search.result(engine, search_name, stop, wait_s)


class Measure(BaseModel):
    quantity: Literal["mtf", "strehl", "depth_of_focus", "rms_spot_diameter", "rms_wavefront", "distortion", "total_track",
                      "overall_length", "lens_diameter"] = Field(description="As in set_requirements.")
    frequency: float | None = Field(default=None, description="For mtf and depth_of_focus: cycles/mm.")
    frequency_space: Literal["image", "object"] | None = None
    threshold: float | None = Field(default=None, description="For depth_of_focus: a modulation, 0 to 1.")
    azimuth: Literal["tan", "rad"] | None = Field(default=None, description="For mtf; omit for the worse of both.")
    wavelength: int | None = Field(default=None, description="For rms_wavefront and strehl; omit for polychromatic.")
    fields: list[int] | None = Field(default=None, description="Field numbers; omit for all.")
    zooms: list[int] | None = Field(default=None, description="Zoom positions; omit for all active ones.")


@mcp.tool(annotations=_read_only())
def rank_versions(
    snapshots: list[str],
    include_current: bool = False,
    measures: list[Measure] | None = None,
    lens: str | None = None,
    criterion: Literal["rms", "mtf"] = "rms",
    frequency: float | None = None,
    azimuth: Literal["tan", "rad"] = "tan",
    tolerance_sizes: dict[str, float] | None = None,
    tolerances_from: str | None = None,
    release_session: bool = False,
    wait_s: float = 240.0,
    stop: bool = False,
) -> dict[str, Any]:
    """Rank versions of a lens as designed and as built, side by side, to find those that are better once made.

    `snapshots` are labels; one that ends in `*` stands for all that begin so,
    such as `search-1-*` for a global search's solutions. Every version gets
    `nominal_rank` and `as_built_rank`, the best as built first, with its
    elements, length and manufacturability verdict. One that could not be ranked
    is listed with the reason in `not_ranked`.

    As designed: by `measures` (the first decides, the others are shown), else
    by the spec sheet recorded for the lens (or for `lens`), else by the
    `criterion`. As built: `criterion` "rms" (wavefront) or "mtf" (with
    `frequency` and `azimuth`) with tolerances, at the worst field, from CODE
    V's TOR.

    All versions get the same tolerances, stated in `tolerances`: CODE V's
    default set with focus as compensator, with `tolerance_sizes` by type where
    given ({"DLT": 0.05, "DSY": 0.02}, units as in set_tolerances); or, for
    versions with the same surfaces, those of the version `tolerances_from`
    (a label, or "(current lens)"). Tell the user which were used.

    The work is done in a CODE V of its own with a second licence seat, and
    changes neither the session nor the snapshots. Starting it takes up to a
    minute, and each version a few seconds, more for many elements. If it is not
    done within `wait_s`, call again with the same arguments; `stop` ends it
    with what it has. `release_session` is as for `global_search`.
    """
    return ranking.rank(engine, snapshots, include_current, [m.model_dump(exclude_none=True) for m in measures] if measures else None,
                        lens, criterion, frequency, azimuth, tolerance_sizes, tolerances_from, release_session, wait_s, stop)


# -- tolerancing ---------------------------------------------------------------


class SurfaceRange(BaseModel):
    first: int = Field(description="First surface.")
    last: int = Field(description="Last surface (inclusive).")


QUALIFIERS_HELP = ("Qualifiers, part of the tolerance's identity: R (e.g. CODE V's default cemented rolls "
                   "RLX/RLY Si..j R), Zk (one zoom position), Ck (coupling), L'abc' (label), V or F (variable or "
                   "frozen for TOR's inverse mode). Copy them from list_tolerances to address an existing row.")


class ToleranceEntry(BaseModel):
    type: str = Field(description="CODE V tolerance code: DLR radius, DLF power (fringes), CYD/CYN/IRR "
                      "irregularity (fringes), DLT thickness, DLN index, DLV V-number (fraction), TRX/TRY surface "
                      "tilt (TIR, lens units), DSX/DSY group decenter and BTX/BTY group tilt (radians), RLX/RLY "
                      "roll; group types need end_surface. For compensators, e.g. DLZ (focus) on the image surface.")
    surface: int = Field(description="Surface the tolerance applies to (first of a range).")
    end_surface: int | None = Field(default=None, description="Last surface, for element or group tolerances.")
    qualifiers: str | None = Field(default=None, description=QUALIFIERS_HELP)
    value: float | None = Field(default=None, description="Size (plus and minus) in the type's units (see type; "
                                "list_tolerances gives units per row). Omit for CODE V's default. For a compensator, "
                                "its allowed range.")


class ToleranceRef(BaseModel):
    type: str | None = Field(default=None, description="Tolerance code; omit to match every type on the surfaces.")
    surface: int
    end_surface: int | None = None
    qualifiers: str | None = Field(default=None, description=QUALIFIERS_HELP)


class CompensatorVariable(BaseModel):
    surface: int = Field(description="Surface number.")
    parameter: Literal["radius", "thickness", "glass"]


@mcp.tool(annotations=_read_only())
def list_tolerances() -> dict[str, Any]:
    """Tolerances and compensators stored in the lens (from CODE V's TLI listing).

    Each row: index, type, surface (and end_surface for ranges), value, and
    `variable` (TOR's inverse mode may resize it; otherwise frozen).
    """
    return toldata.list_tolerances(engine)


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def set_tolerances(
    tolerances: list[ToleranceEntry] | None = None,
    compensators: list[ToleranceEntry] | None = None,
    defaults: SurfaceRange | None = None,
) -> dict[str, Any]:
    """Add or change tolerances and compensators in the lens, confirmed by read-back.

    `defaults` first generates CODE V's standard set for a centred system on
    those surfaces (DLR, DLF, CYD/CYN, DLT, DLN, DLV, TRX/TRY, group
    DSX/DSY and BTX/BTY, and RLX/RLY with R on cemented groups);
    `tolerances` then add or overwrite single entries. An entry changes the
    existing row only when type, surfaces and qualifiers all match, otherwise
    it adds a new one (`notes` flags a likely duplicate). All or nothing: if
    any command is rejected or any read-back differs, the lens is put back.

    Compensators are what TOR may adjust (e.g. DLZ on the image surface for
    focus). Monte Carlo does not use them: give `monte_carlo` its own.
    """
    return toldata.set_tolerances(engine, defaults.model_dump() if defaults else None,
                                  [t.model_dump() for t in tolerances or []],
                                  [c.model_dump() for c in compensators or []])


@mcp.tool(annotations=_changes(destructive=True, idempotent=True))
def delete_tolerances(
    tolerances: list[ToleranceRef] | None = None,
    compensators: list[ToleranceRef] | None = None,
    everything: bool = False,
) -> dict[str, Any]:
    """Delete tolerances or compensators from the lens, confirmed by read-back.

    A ref without `type` deletes every tolerance (or compensator) on those
    surfaces; with `type`, only the row whose qualifiers match. `everything`
    deletes all tolerances and compensators. All or nothing, as set_tolerances.
    """
    return toldata.delete_tolerances(engine, [t.model_dump() for t in tolerances or []],
                                     [c.model_dump() for c in compensators or []], everything)


@mcp.tool(annotations=_read_only())
def tolerance_analysis(
    criterion: Literal["rms", "mtf"] = "rms",
    frequency: float | None = None,
    azimuth: Literal["tan", "rad"] = "tan",
    mode: Literal["sensitivity", "inverse"] = "sensitivity",
    degradation: float | None = None,
    top: int = 10,
    wait_s: float = 300.0,
) -> dict[str, Any]:
    """Tolerance sensitivity and expected as-built performance, from CODE V's TOR.

    `criterion` "rms" (polychromatic RMS wavefront, waves) or "mtf" (needs
    `frequency` in cycles/mm and `azimuth`). `mode` "sensitivity" evaluates
    the lens's tolerances as they are (TOR's default set if it has none);
    "inverse" asks TOR to size each variable tolerance so it alone degrades
    performance by `degradation` (default 0.01): a way to draft a tolerance
    budget, which you then enter with `set_tolerances`. The lens's tolerances
    and compensators are left as they were.

    Per field: nominal value, probable change, cumulative probability table
    (50/84.1/97.7/99.9%), the value with tolerances at 97.7%
    (`with_tolerances_97_7`), compensator range, and the `top` tolerances
    ranked by their effect (value, change for plus and minus errors,
    compensator moves). Also names the worst field.
    """
    result = tolerancing.run(engine, criterion, frequency, azimuth, top, wait_s, mode, degradation)
    handoff.remember(engine, "tolerances", result)
    return result


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def monte_carlo(
    trials: int = 100,
    metric: Literal["spot", "mtf", "strehl", "encircled_energy"] = "spot",
    frequency: float | None = None,
    azimuth: Literal["tan", "rad"] = "tan",
    percent: float | None = None,
    compensators: list[CompensatorVariable] | None = None,
    threshold: float | None = None,
    wait_s: float = 240.0,
) -> dict[str, Any]:
    """Monte Carlo tolerancing (CODE V's TOLMONTE): performance over random builds, and yield.

    Each trial perturbs the lens by all its tolerances at once (add them with
    `set_tolerances` first), refocuses with `compensators` (default: the
    back focus, the thickness before the image; [] for none; the lens's other
    solves, such as a paraxial image solve, still act either way) and evaluates
    `metric` per field: "spot" (RMS spot diameter), "mtf" (needs `frequency`
    in cycles/mm, `azimuth`), "strehl", or "encircled_energy" (diameter at
    `percent`, default 80). With `threshold`, reports the fraction of builds
    that meet it per field and on all fields at once (yield).

    TOLMONTE refocuses with AUT's default error function (transverse ray
    aberrations), not on `metric`, and does so for the nominal too. So each
    field gives `nominal`, after that refocus, and `session_nominal`, the lens
    as it is, which is TOR's nominal; compare the two before comparing with TOR.

    Runs on a copy; the session's lens is put back afterwards. Takes roughly
    0.5 s per trial for a triplet. If it is still running after `wait_s`, call
    `get_monte_carlo_result`.
    """
    result = montecarlo.start(engine, trials, metric, frequency, azimuth, percent,
                              [c.model_dump() for c in compensators] if compensators is not None else None,
                              threshold, wait_s)
    handoff.remember(engine, "monte carlo", result)
    return result


@mcp.tool(annotations=_changes(destructive=False, idempotent=False))
def get_monte_carlo_result(wait_s: float = 240.0) -> dict[str, Any]:
    """Wait for a running monte_carlo and return its report (as monte_carlo does)."""
    result = montecarlo.result(engine, wait_s)
    handoff.remember(engine, "monte carlo", result)
    return result


@mcp.tool(annotations=_changes(destructive=True, idempotent=False))
def write_handoff_report(
    path: str | None = None,
    note: str | None = None,
    overwrite: bool = False,
    min_edge: float | None = None,
    min_center: float | None = None,
    max_diameter_to_thickness: float | None = None,
    max_thickness_to_diameter: float | None = None,
    min_air_gap: float | None = None,
) -> dict[str, Any]:
    """Write a report of the lens for a manufacturer: a web page to read or print, and the prescription as a CSV file.

    It has first-order data, fields and wavelengths, the layout, the
    prescription with clear diameters, aspheric coefficients with every digit
    and the sign conventions, element and edge thicknesses, zoom spacings,
    tolerances, the verdicts of `check_requirements` and
    `check_manufacturability` (the limits here are that tool's, in lens units:
    give the supplier's), nominal image quality, and the last
    `tolerance_analysis` and `monte_carlo` if they were run for this very lens
    since the server started. Nothing is estimated: `sections` says what is
    missing. So run those first, `monte_carlo` with a `threshold` for a yield.

    `path` is an absolute path ending in .html, with the CSV beside it; without
    it the report goes to `reports` in the data folder under the lens's title.
    `note` is printed at the top. Existing files are kept unless `overwrite`,
    which replaces only reports that codev-mcp wrote. A snapshot of the lens is
    taken, and named in the report. It is a design summary, not a certified
    drawing: tell the user so, and what is missing from it.
    """
    return handoff.write(engine, get_surface_table, path, note, overwrite, {
        "min_edge": min_edge, "min_center": min_center, "max_diameter_to_thickness": max_diameter_to_thickness,
        "max_thickness_to_diameter": max_thickness_to_diameter, "min_air_gap": min_air_gap})


# -- long-running commands ----------------------------------------------------


@mcp.tool(annotations=_changes(destructive=True, idempotent=False), meta=_ask_meta())
def start_long_command(command: str, snapshot: bool = True) -> dict[str, Any]:
    """Start a long-running command (e.g. `AUT; ...; GO`) without waiting.

    Follow with `poll_long_command` until `executing` is false. By default the
    lens is snapshotted first (label in `snapshot`), so an optimization that
    goes wrong can be undone with `restore_snapshot`; the command is not
    started if that snapshot fails.
    """
    snap = None
    if snapshot:
        snap = snapshots.save_snapshot(engine, snapshots.auto_label(), f"before: {command[:120]}", True)
        if not snap["ok"]:
            return {**snap, "ok": False, "note": "Command not started because the snapshot failed."}
    result = engine.async_start(command)
    if snap:
        result["snapshot"] = snap["label"]
    return result


@mcp.tool(annotations=_read_only())
def poll_long_command(wait_s: float = 5.0) -> dict[str, Any]:
    """Wait up to `wait_s` seconds for the long command, then report.

    Returns `executing: true` while it runs, or the listing output when done.
    """
    return engine.async_poll(int(max(0.0, min(wait_s, 30.0)) * 1000))


@mcp.tool(annotations=_changes(destructive=False, idempotent=True))
def stop_long_command() -> dict[str, Any]:
    """Ask CODE V to halt the running long command; `stopped` says whether it has.

    If not, poll until it reports stopped. The lens is left as the command had
    it when it stopped; restore the automatic snapshot taken at the start to
    undo it. After `monte_carlo`, call `get_monte_carlo_result`, which puts the
    lens back. If CODE V misses the request, it is ended (`timed_out`).
    """
    r = engine.async_stop()
    if r.get("session_restarted") and montecarlo.pending(engine):
        r["error_detail"] = (f"CODE V did not act on the request to stop the run, so codev-mcp {gave_up(r)}. The run's "
                             "figures are lost. Call get_monte_carlo_result: it starts CODE V again and puts back the lens "
                             "from before the run.")
    return r


def _summary_values() -> dict[str, Any]:
    return engine.evaluate_many(
        {"title": "(TIT)", "efl": "(EFL)", "fno": "(FNO)", "image_surface": "(NUM S)"}
    ).get("values", {})


def main() -> None:
    log_file = logs.setup()
    logs.LOGGER.info("codev-mcp %s started; log %s", __version__, log_file)
    # Free licence seats that a server ended without stopping CODE V left behind
    # (see orphans.py); a running server's sessions are left alone.
    orphans.reap()
    try:
        mcp.run()
    finally:
        # Release the licence when the client disconnects. Done here rather
        # than in atexit, which runs after the COM worker thread is gone.
        search.shutdown(engine)
        ranking.shutdown(engine)
        engine.shutdown()
        if engine.running:
            engine.stop()
        logs.LOGGER.info("codev-mcp stopped")
        logs.close()


if __name__ == "__main__":
    main()
