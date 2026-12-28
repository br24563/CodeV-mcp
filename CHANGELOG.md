# Changelog

What changed in each release of codev-mcp, newest first. Each version's entry
is also its GitHub release notes. Supported versions and support are
described in the README's Support section.

## [Unreleased]

### Added

- **Spec sheets.** `set_requirements` records what a lens must achieve (focal
  length, f-number or NA, back focus, length, diameter, magnification, MTF,
  spot, wavefront, Strehl, distortion), each as a target with a tolerance or as
  a minimum or maximum, for all or some fields and zoom positions.
  `check_requirements` gives pass, fail or not checked for each, with the
  margin and the worst field, and an overall verdict that is a pass only if
  everything was measured and met. `compare_versions` puts snapshots and the
  current lens side by side on them. `list_requirements` reads them back. They
  are kept on disk under the lens's title, and are not used for a lens with
  another title unless you say so.
- **Manufacturability check.** `check_manufacturability` gives the centre
  thickness, edge thickness and sag of every element, and the air gaps. It names
  surfaces that cross, thicknesses and diameter-to-thickness ratios beyond a
  limit or near it, with the margin, and with a snapshot the clear diameters
  that grew. You can give your supplier's limits; the defaults are rules of thumb.
  Mirrors, tilted or non-rotational surfaces and model, private or gradient
  glasses are listed as not judged, never as fine (#31). The verdict is about
  the rest, and is a plain "pass" only if the whole lens was judged. Cemented
  elements are judged like any other, and separate cemented surfaces must have
  matching radii.
- Edge and centre thickness can be recorded with `set_requirements`, as
  `edge_thickness` and `center_thickness`.
- `replace_glass` changes one glass for another on several surfaces in one call,
  by surface numbers or wherever the old glass is. If any surface does not take
  it, the lens is left as it was (#36).
- **Aspheres and conics.** `set_asphere` sets a surface's conic and aspheric
  coefficients, or turns a sphere into an asphere and back: conics, even and odd
  polynomials, and Forbes Qbfs and Qcon. Coefficients are named by their power
  (`r^4`), and the result gives the sag. Nothing is dropped without `discard`.
- **Decenters and tilts.** `set_decenter` sets them with their kind (basic,
  decenter-and-return, bend, reverse, return), and reports where the next
  surface went.
- `get_surface_table` gives the `shape` and `decenter` of the surfaces that have
  one, zoomed values and pickups included.
- `set_variables` and `optimize` take conics, aspheric coefficients, decenters
  and tilts as variables, and their results and `list_variables` give each its
  `name`.
- `search_glass` and `lookup_glass` give an `availability_tier` (preferred,
  standard, inquiry, discontinued or unknown) that compares across catalogs, and
  `search_glass` can rank by it with `rank_by` (#33).

- **MTF in object space.** `get_mtf` takes `frequency_space: "object"` for
  frequencies specified at the object of a finite-conjugate system. Each field
  and azimuth is converted with its own real magnification, and every row gives
  it with both frequencies. The default is unchanged (#16).
- **MTF through focus.** `get_mtf_through_focus` gives the best focus of each
  field, the best compromise over the fields, and the depth of focus at a
  modulation you give; or the depth of field, by moving a finite object without
  refocusing. The lens is left as it was.
- `set_requirements` takes MTF at object-space frequencies, and
  `depth_of_focus` at a frequency and threshold.
- **Reversing a system.** `reverse_system` turns a lens end for end with CODE V's
  macro and keeps the light cone: aperture, fields, vignetting, stop and
  wavelengths. It corrects what the macro gets wrong, then checks every statement
  and every reference ray against the original. A lens that does not come
  through is refused with the reason and left as it was (#17).
- **Mirrors.** `set_surface` takes `mirror` to make a surface reflect, or refract
  again, confirmed by read-back. It names the thicknesses whose sign goes
  against the light after that, and the glass that the change dropped.
  `get_surface_table` shows which surfaces reflect.
- **Zoom positions.** `set_zoom` sets the number of zoom positions, copies,
  removes and titles them, and gives a value to each: radii, thicknesses,
  glasses, clear apertures, aspheres, tilts, fields, weights, vignetting, stop,
  aperture and the paraxial image solve. It changes one position without the
  others, makes a value the same everywhere again, and lists what is lost.
- `get_system_data` lists the zoom positions, their titles and every value that
  differs between them; `get_surface_table` has them per surface, and
  `get_system_summary` the focal length and f-number at each position.
- `optimize` takes `zoom_weights`, and reports focal length and spots before and
  after at every position, and each constraint's position and value before.
  `set_variables` takes `zooms` to vary a value at chosen positions, and `plot`
  takes `zoom` to draw one position.
- **Global search.** `global_search` runs CODE V's Global Synthesis from the
  current lens, with the settings of `optimize`, for minutes or overnight. It
  runs in a CODE V of its own, with a second licence seat, so the session stays
  free and its lens unchanged. `get_global_search_result` tells how far it is,
  ends it early if asked, and gives the best solutions as snapshots,
  near-duplicates left out. Solutions are on disk as soon as they are found, and
  are collected even if CODE V or the server stopped.
- **As-built ranking.** `rank_versions` ranks a search's solutions, or any
  snapshots, as designed (on measures you choose, or the spec sheet) and as
  built (TOR with the same tolerances for all, stated in the result), side by
  side, with element count, length and the manufacturability verdict. What could
  not be ranked is listed with the reason.
- `delete_snapshot` takes a label ending in `*` for all that begin so.
- `session_status` names a global search that is running.
- **Test plates.** `fit_test_plates` fits the lens's radii to your shop's list of
  test plates with CODE V's own option, optimizing the rest in between under your
  constraints. Every radius is read back on its plate, with the performance and the
  requirements before and after. Aspheres, zoomed, coupled and solved radii are left
  alone with the reason, and a lens worse than you allow is put back.
- **Handoff report.** `write_handoff_report` writes a page for a manufacturer, which
  opens in any browser and prints, and the prescription as a CSV file: layout,
  prescription with sign conventions, thicknesses, zoom spacings, tolerances, the
  verdicts on requirements and manufacturability, and as-built performance and yield if
  they were run for this very lens. What was not run is said to be missing. Existing
  files are kept unless you ask. `monte_carlo`'s result now also names the frequency or
  energy it was run for.
- **Off-the-shelf lenses.** `find_catalog_lens` looks up a part, or searches near a
  focal length and diameter, in the vendor catalogs that ship with CODE V.
  `insert_catalog_lens` puts it in the lens, either way round, with its clear and
  edge apertures (#15). Both, and the test-plate lists that ship with CODE V, are
  off unless you turn on the manual and glass tools setting.

### Changed

- `set_variables` is all or nothing: if one change does not stick, the lens is
  put back as it was. It kept the changes before the failed one.
- `check_manufacturability` measures the edges of elements with odd, Qbfs and
  Qcon aspheres. It listed them as not judged.
- `set_surface`, `set_fields`, `set_wavelengths`, `set_aperture`, `set_stop` and
  `replace_glass` refuse a value that is zoomed and name `set_zoom`. They
  overwrote it at every zoom position.

### Fixed

- A server claims only the CODE V it started. It used to claim every CODE V that
  appeared while it was starting one, so two servers starting together, or a
  window opened at that moment, could be ended by a server that did not own
  them, losing unsaved work. It now asks its COM connection which process it
  reached. If that cannot be shown, nothing is ended and the result says so
  (`codev_left_running`). A CODE V noted by version 0.5.0 or earlier, whose
  server is gone, is reported by `diagnose` and no longer ended automatically.
- `monte_carlo` with compensators also names the lens's solves that still act
  in every trial, such as a paraxial image solve (PIM) when the compensator is
  another value. `compensators_note` said so only without compensators. The
  figures are unchanged.

## [0.5.0] - 2026-12-26

### Changed

- **Glasses are named with their catalog.** `get_surface_table`,
  `set_surface`, `insert_surface` and `delete_surface` give `NBK7_SCHOTT`
  instead of `NBK7`, as the same name can be in several catalogs. If you
  compare the glass names these tools return, include the catalog.
  `set_surface` checks the catalog too, and no longer reports a private glass
  (`'NAME'`) as failed (#32).
- **Messages about a lens's glasses moved from `warnings` to a new
  `lens_notices` field**, once per lens. They are what CODE V says each time it
  loads the lens: discontinued, availability to be checked, index data for
  another temperature. They came back on every `restore_snapshot`, inverse
  `tolerance_analysis` and `monte_carlo`, and buried real warnings.
  `open_lens` and `run_command` always report them (#34).
- `set_fields` sets X values to 0 and weights to 1 when they are not given;
  CODE V kept the old ones if the number and type of fields stayed the same.
- **`list_variables` lists every kind of variable.** It said that everything
  not listed was frozen, but left out aspheric, grating, decenter, tilt and
  other coefficients, variables at later zoom positions, and everything behind
  the first aspheric surface, solves included. New entries have CODE V's name
  for the value and its control `code`, and zoomed ones their `zooms`. If you
  read this list, do not expect only radii, thicknesses and glasses, or a
  `surface` in every entry. If CODE V cannot write the lens out to be read,
  `note` says what may be missing.
- `optimize` reports the change of all of those, and of coupled values, and
  runs when they are the only ones that vary. It refused, saying that nothing
  was variable.
- CI checks that every new commit carries its author's DCO sign-off (#29).

### Fixed

- CODE V finds its licence server when the MCP client starts the server with a
  trimmed environment: missing `SNPSLMD_LICENSE_FILE` and `LM_LICENSE_FILE`
  are read from the variables set in Windows. Before, CODE V looked on
  `localhost` and failed with "Cannot connect to license server".
- A call waiting behind a long one no longer times out and ends the healthy
  session. Deadlines count from when a call starts; one that cannot start in
  time, or whose session ends first, returns `not_run` and is never sent.
- An edit that gave up on a busy attached window is no longer applied when the
  window recovers, and `detach_from_window` and `stop_session` work while the
  window is stuck.
- An idle release that hangs is ended, and the next call says so.
- `optimize` takes its snapshot before it sets variables, so restoring it also
  brings back solves and glasses. If CODE V stops during the run, or the
  session has ended since, it reports a failure, not an empty success.
- Tools that make several calls (`get_surface_table`, `get_system_summary`,
  `start_long_command` and others) pass on `session_notice`, which says when
  the lens could not be restored after an idle release.
- `monte_carlo` puts the lens back when a compensator is rejected, and reports
  a failure when the session ends during the run or the lens cannot be put back.
- Servers sharing a data folder no longer overwrite each other's lens copies
  in Monte Carlo, TOR and tolerance edits.
- `run_command` and `start_long_command` run every line of a command given on
  several lines. CODE V itself runs only the first and ignores the rest.
- A title or glass code that looks like a number stays text, so setting glass
  `517642` is no longer reported as failed.
- A background CODE V that crashes is replaced on the next call, and the call
  that finds it says that the lens is lost. Before, every call failed until
  `stop_session`.
- A CODE V that hangs while starting is ended, so it does not keep a licence
  seat; if the server dies meanwhile, the next one ends it.
- The result of a long command survives an idle release: `poll_long_command`
  and `get_optimization_result` still return it. With no long command to
  report, `poll_long_command` says so instead of returning an empty success.
- `optimize` judges minimum and maximum limits as closely as equalities, so a
  limit reached to within the solver's residual counts as met.
- Snapshot names that differ only in case are one snapshot, as they are one
  file: saving `base` over `Base` needs `overwrite`.
- A damaged snapshot index is rebuilt from the snapshot files and kept beside
  the new one. An index that cannot be opened is never replaced.
- Overwriting a snapshot that CODE V then fails to write is reported as a
  failure, and the earlier snapshot is kept.
- `monte_carlo` stopped before its first trial finishes says so instead of
  failing with a division by zero.
- `diagnose`, `reference_status` and the manual and glass tools report a
  damaged `reference.db` and how to rebuild it. `diagnose` used to crash.
- Two servers sharing a log no longer lose entries, or older log files, when
  it rotates.
- A `monte_carlo` run of more than 5 minutes is no longer ended partway with
  its lens. CODE V's wait call ignores its time limit while TOLMONTE runs, so
  the call deadline took a healthy run for a hung one. Other calls, such as
  `stop_long_command`, now also get through during the run.
- `stop_long_command` says whether the run has stopped. At some moments of a
  TOLMONTE run CODE V ignores a stop and answers nothing until the run is
  over; it is then ended after 20 seconds, and `get_monte_carlo_result` puts
  the lens back.
- `get_rms_spot`, `get_mtf`, `get_wavefront_error` and `get_system_data` warn
  when a user aperture on the stop differs from the beam that the EPD, FNO or
  NA gives there. CODE V uses the user aperture, so the results were for the
  wrong beam with nothing to show it (#19).
- `set_fields` warns when recomputing the vignetting enlarges beams to fill
  apertures larger than the EPD, FNO or NA beam. The factors are kept, as
  before; `vignetting='clear'` avoids them (#18).
- `get_wavefront_error` marks each field's `strehl_psf` with
  `strehl_psf_reliable`. It is false where CODE V warns that the PSF overfills
  its grid, and `strehl_psf_note` gives the level at the edge. Such values can
  be several times too high (#35).
- The note of a polychromatic `get_wavefront_error` explains `wavelength_nm`:
  waves are counted at an effective wavelength, weighted as the PSF peak is,
  not at the reference wavelength (#37).
- `monte_carlo` gives each field's `session_nominal`, the metric on the lens as
  it is, beside `nominal`. CODE V's TOLMONTE refocuses the nominal before it
  evaluates it, on AUT's default error function and not on the metric, so
  `nominal` can be far from TOR's and the session's. The note now says so; it
  said that they differ "slightly" (#30).
- `monte_carlo` varies only the compensators it is given. Aspheric, grating and
  per-zoom variables of the lens stayed free, so CODE V re-optimized them in
  every trial, as no real build is, and the report did not list them.
  It also runs on lenses with mirrors, which it refused (#30).
- `set_surface` and `insert_surface` no longer report a fictitious glass as
  failed when CODE V only spells its code differently: `517.642` is read back
  as `517000.642000`, and `1.51680:64.170` as `1.5168:64.17`. A code that CODE V
  turns into another glass, such as `017.642`, is still a failure.
- `monte_carlo` without compensators no longer says "No compensation" when the
  lens has solves, which CODE V applies in every trial: a paraxial image solve
  (PIM) refocuses each one. `compensators_note` names them. The figures are
  unchanged.
- `set_variables` no longer reports an edit behind an aspheric surface as
  failed.

## [0.4.0] - 2026-12-16

### Added

- A local log in the data folder's `logs` folder: each tool call (name,
  outcome, duration, error) and each CODE V command, rotated at 1 MB. Nothing
  is sent anywhere (#28).
- `export_support_bundle`: zips the log and a diagnosis (versions, settings,
  install checks) into one file for a bug report. It never includes lens
  files (#28).

### Changed

- Every channel now installs the dependency versions that the release was
  tested with: `uv.lock` fixes them, the plugin passes `constraints.txt` to
  `uvx`, and the Desktop extension carries the same pins (#22).
- The Desktop extension's description says that the manual and glass tools
  start off, and why.

### Fixed

- A CODE V call that never returns no longer blocks the server. Each call has
  a deadline; a background session that misses it is ended, which frees the
  licence seat, and the next call starts a new one. An attached window is never
  ended (#26).
- A `run_command` `timeout_s` no longer stays set for later commands.
- A failed tool call is marked `isError` in its MCP result, as the MCP
  specification asks; before, every result was reported as a success to the
  client. The JSON envelope with `error_detail` is unchanged (#27).

## [0.3.0] - 2026-12-12

### Changed

- **The manual and glass tools are off by default.** `search_manual`,
  `read_manual_page`, `lookup_glass`, `search_glass` and
  `build_reference_data` send CODE V's documentation and glass catalog data
  to Claude, which Keysight's CODE V licence (EULA section 4.4) may not
  allow. While off they return `ok: false` and name the setting. Turn on the
  "Manual and glass tools" setting (`CODEV_REFERENCE_TOOLS`) only if your
  licence permits it. If you used these tools, turn the setting on after
  upgrading (#21).
- `reference_status` reports whether the manual and glass tools are on.

### Security

- `plot` settings, glass names in `set_surface` and `insert_surface`, and
  the `open_lens` path no longer accept text that could add a CODE V command
  of its own (`;`, `!`, quotes, line breaks, or plot sub-commands that leave
  the plot). Before this, these tools could run any CODE V command without
  the prompt that `run_command` gets (#20).

## [0.2.1] - 2026-12-12

### Fixed

- A server that was killed before it could stop CODE V no longer leaves the
  licence seat held: the next server to start ends that CODE V. Until then,
  `diagnose` reports it (#10).

### Changed

- The README is rewritten as the documentation page, organised around the
  install channels.

## [0.2.0] - 2026-12-05

### Added

- The Claude Code plugin, with the four lens-design skills and a hook that
  asks before `run_command`, `start_long_command`, `save_lens`,
  `restore_snapshot` and `delete_snapshot`. This repository is its
  marketplace.
- The Claude Desktop extension (`.mcpb`), attached to each GitHub release.
- The MCP Registry listing, `io.github.br24563/codev-mcp`.
- `CODEV_REQUIRE_APPROVAL`, which marks the risky tools as needing approval
  on every call.
- The server reports its version to clients.

### Changed

- Every tool returns the full result envelope: `ok`, `errors` and
  `warnings`, and `error_detail` when it fails.
- The unofficial notice names Keysight Technologies, CODE V's owner since
  October 2025.

## [0.1.0] - 2026-12-05

First release on PyPI.

### Added

- Session control: a background CODE V session, released after an idle
  timeout and restored on the next call, or the user's own CODE V window
  (`attach_to_window`).
- Analyses that return numbers: RMS spot, wavefront error, MTF, distortion
  and field curves.
- Lens edits confirmed by read-back: surfaces, variables, stop, fields,
  wavelengths and aperture.
- Typed optimization (`optimize`), tolerancing (`tolerance_analysis`,
  `set_tolerances`, `monte_carlo`), snapshots and plots.
- Manual search and glass lookup from reference data built locally from the
  user's CODE V install (`build_reference_data`).
- `diagnose` and `codev-mcp-doctor` to check an install, and the settings
  `CODEV_IDLE_MINUTES`, `CODEV_MCP_DATA` and `CODEV_DIR`.
- `SECURITY.md`.
