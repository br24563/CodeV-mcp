# Contributing

Bug reports, questions and pull requests are welcome. See
[ROADMAP.md](ROADMAP.md) for where the project is heading, and
[README.md](README.md) for what codev-mcp does and how users install it.

## Keep vendor material out

This repository contains no CODE V software, documentation or data, and it
must stay that way. Please do not put any of these in issues, pull requests or
test fixtures:

- text from the CODE V manuals or help files
- glass catalog data or other files from a CODE V installation
- CODE V lens files (`.len`, `.seq`) derived from the sample lenses

Test fixtures are synthetic: they follow CODE V's formats with made-up values.

## Install from source

You need Windows, CODE V with its COM server registered, and Python 3.11 or
later.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[test]"
```

To use a checkout from Claude Code, register it for the current project:

```powershell
claude mcp add codev -- C:\full\path\to\.venv\Scripts\python.exe -m codev_mcp
```

Without the `claude` command (the desktop app does not put one on PATH),
create `.mcp.json` in the project root:

```json
{
  "mcpServers": {
    "codev": {
      "type": "stdio",
      "command": "C:\\full\\path\\to\\.venv\\Scripts\\python.exe",
      "args": ["-m", "codev_mcp"]
    }
  }
}
```

This repository ignores `.mcp.json`, because it holds a machine-specific path.
The ask rules in `.claude/settings.json` cover a server registered as `codev`.

The package also installs two command-line tools, the terminal equivalents of
the `build_reference_data` and `diagnose` tools:

- **`codev-mcp-build-data`** builds the reference data.
  - It finds the install from the COM registration; `--codev-dir` overrides
    that.
  - It starts no CODE V session, uses no licence, and takes a few minutes.
- **`codev-mcp-doctor`** checks the install.
  - `--engine` also starts CODE V once, which takes a licence seat.
  - `--json` gives machine-readable output, and `--strict` exits 1 on
    warnings.

## Tests

The unit tests use a fake CODE V (`tests/fake_codev.py`), need no licence, and
run in CI on every push:

```powershell
.venv\Scripts\python.exe -m pytest tests
```

The scripts in `scripts/` drive a real CODE V. Run the ones that cover your
change before opening a pull request, and say which you ran. All but
`reference_test`, `version_check` and `catalog_lens_test read` take a licence seat while they run.

| Script | What it checks |
|---|---|
| `reference_test` | The reference data against published glass values (no licence) |
| `smoke_test` | Drives CODE V directly |
| `edit_test` | Every edit tool on a sample lens, a fold mirror that must leave the image as it was, including a short optimization that must move the variables and nothing else. `list_variables` against CODE V's own list, on aspheric, grating, zoomed and other kinds of variable |
| `field_test` | Distortion and field curves against CODE V's own FIE listing, including the sign convention |
| `idle_test` | The idle timeout with a 4-second limit: release, restore with edits and variables intact, recorded requirements still found, no release during a long command |
| `snapshot_test` | Saves, wrecks and restores a lens; a restore that does not match its fingerprint is reported |
| `requirements_test` | The spec sheet on the Cooke triplet, a finite-object lens, a finite zoom, a three-mirror system, an afocal lens and two whose values CODE V doubts: each value against the tool it should agree with; pass, fail and not checked; a comparison of snapshots that leaves the lens, variables and tolerances identical; refusal under another title |
| `manufacturability_test` | Edge thicknesses on the Cooke triplet against a hand calculation, with user and edge apertures, and against what AUT's minimum edge holds; cemented pairs, and a layer of cement whose radii do not match; margins, diameters that grew since a snapshot, the spec sheet's thicknesses; glass swaps on the double Gauss and a zoom lens, with a failed one leaving the lens identical. `--sweep` runs the check on every sample lens (`--sweep 1/2` and `2/2` side by side) and lists what it flags |
| `testplate_test` | `fit_test_plates` with made-up lists: every radius exactly on a plate and the focal length held on the Cooke triplet and the double Gauss; aspheres, coupled, zoomed and picked-up radii; a lens in inches; refusals that leave the lens identical. `shipped` reads CODE V's own lists and prints counts only. The parts can run side by side (`testplate_test.py triplet`) |
| `catalog_lens_test` | `find_catalog_lens` over every vendor catalog (counts only) and `insert_catalog_lens`: the achromat of #15 both ways round, the lens around it left as it was. `every` inserts parts of each vendor and kind (`every 1/3` to `3/3` side by side) |
| `handoff_test` | Reports of a toleranced triplet, a zoom lens, aspheres and a mirror system. Every number of the triplet's report that CODE V lists is compared with that listing, and sags with the equation the report states. The parts can run side by side; `--keep FOLDER` keeps the reports to look at |
| `asphere_test` | `set_asphere` and `set_decenter` by their physics: a parabolic mirror's axial spot, sags against the surface equations worked out in the script, a 45 degree fold mirror, the signs of the tilts. Every type and kind undone leaves the lens identical, and so does every refusal. `optimize` finds the parabola from a sphere. `--sweep` compares the shapes and decenters of every sample lens with CODE V's database and listing (`--sweep 1/2` and `2/2` side by side) |
| `focus_test` | `get_mtf_through_focus` against `get_mtf` with the image or the object moved by hand, in image and object space; the best focus against its neighbours, the depth against its threshold, the direction on a parabolic mirror; object-space magnifications against chief rays traced in the script; both quantities in the spec sheet. The lens is identical after each. `--sweep` does a short curve on every sample lens (`--sweep 1/2` and `2/2` side by side) |
| `reverse_test` | `reverse_system` twice on six lenses, against the original; wavefront error in reverse at finite distances; tolerances, variables, couplings and apertures on their surfaces; refusals, and CODE V stopping halfway, that leave the lens identical. `--sweep` reverses every sample lens twice (`--sweep 1/3`, `2/3` and `3/3` side by side) |
| `zoom_test` | `set_zoom` on the Cooke triplet made into a zoom, edited, and taken back to the lens it was; every kind of value zoomed, changed at one position and made the same again; the refusals of the other tools, each leaving the lens identical; `optimize` with a different focal length at each position, weights, and variables at chosen positions. The parts can run side by side (`zoom_test.py build`). `--sweep` compares every zoomed sample lens with CODE V's listing (`--sweep 1/5` to `5/5` side by side) |
| `plot_test` | Every plot kind, from a deliberately long folder path |
| `coverage_test` | The core tools on nine sample lenses covering zoom, afocal, finite-object, mirror, aspheric and decentered systems, including glass names, lens notices and the list of variables. `--sweep` runs the read-only tools on every sample lens |
| `attach_test PID_UI` | Drives an open CODE V window (open, edit, analyse, plot, optimize, snapshot), then checks that detaching leaves it open. Use a window you do not mind being changed |
| `sysdata_test` | Fields, wavelengths and the aperture on an infinite-object and a finite-object lens, including the refusals and the warnings for apertures that override the aperture setting |
| `tolerance_test` | `tolerance_analysis` on the Cooke triplet (RMS and MTF), a zoom lens and a decentered mirror system: each field's value with tolerances equals nominal plus probable change, repeated runs agree, no tolerances are left behind |
| `monte_carlo_test` | Sets, reads back and deletes tolerances and compensators; compares TOR's sensitivity and inverse modes; runs `monte_carlo` on four metrics and a zoom lens, checking the lens, variables and tolerances come back unchanged. Checks `session_nominal` against TOR and `get_mtf`, and that aspheric, per-zoom and mirror lenses are fully frozen. On the double Gauss: qualifiers, rollback of a failed change, the inverse budget |
| `optimize_test` | `optimize` on the Cooke triplet and a zoom lens: constraints met, undo by snapshot, wavefront error function, a constraint CODE V rejects, and aspheric, grating, per-zoom and coupled values in the report. On the double Gauss: AUT's stop reason, `min_improvement`, and that a wavefront call's warnings do not leak into the next tool |
| `search_test [PART ...]` | `global_search` on the Cooke triplet and a zoom lens: progress, the session used and released meanwhile, the solutions as snapshots, stopping early, a CODE V killed during a search, a server that goes, settings that are refused. `rank_versions` on the solutions, with as-built values worked out by hand with `tolerance_analysis`. Two seats; the parts (`search`, `end`, `zoom`, `refuse`) can run side by side |
| `version_check OLD_DIR NEW_DIR` | Compares two CODE V installs without a licence: the COM methods the tools call, the manual pages they rely on, sample lenses and glass catalogs. Run it when a new CODE V version arrives |
| `disconnect_test` | Whether a disconnect releases the licence seat: a clean exit, Claude Code's 300 ms kill, and an instant kill, whose leftover CODE V the next server must end. `together`: two servers starting at once each claim their own CODE V, and only a dead one's is ended (two seats) |
| `mcp_client_test` | Launches the server over stdio and calls its tools the way an agent would |

Run them as `.venv\Scripts\python.exe scripts\<name>.py`.

## Dependency versions

`uv.lock` fixes the dependency versions that CI tests. `constraints.txt` is
exported from it, and every channel installs those versions: the plugin
passes it to `uvx --constraints`, and the Desktop extension carries it as
`constraint-dependencies`. `tests/test_lock.py` fails if the two disagree.

To move to newer dependencies, update the lock, export the constraints, and
run the tests:

```powershell
uv lock --upgrade
```

```powershell
uv export --frozen --no-hashes --no-emit-project --no-dev --no-annotate -o constraints.txt
```

Change `pyproject.toml`'s ranges only when codev-mcp needs a newer version or
cannot work with an older one.

## Releases and the Desktop extension

`scripts/build_mcpb.py` builds the Claude Desktop extension (`.mcpb`) for the
version in `pyproject.toml`.

- The bundle holds no codev-mcp source. Its `pyproject.toml` pins that version
  from PyPI, which Claude Desktop's uv installs, and constrains its
  dependencies to `constraints.txt`.
- The manifest's tool list is read from the server.
- `--schema` checks the manifest against MCPB's JSON schema.
- To try unreleased changes in Claude Desktop, use `--dev-wheel`. It packs a
  wheel of the checkout instead, and the extension is labelled "(dev build)".

To release:

1. Raise the version in `pyproject.toml`, `src/codev_mcp/__init__.py`,
   `server.json` (both fields), `.claude-plugin/plugin.json` (the version and
   the `uvx` pin) and the README's `uvx` examples, then run `uv lock` so
   `uv.lock` records it. `tests/test_versions.py` and `tests/test_lock.py`
   fail if any of them differ.
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD`
   and start a new, empty `## [Unreleased]` above it. That entry becomes the
   GitHub release notes (`scripts/release_notes.py`), and the release stops
   before publishing anything if it is missing.
3. Push the tag and the commit together, since the plugin on `main` pins the
   new version, and approve the release promptly:

   ```powershell
   git tag -a vX.Y.Z -m "codev-mcp X.Y.Z"
   git push origin main vX.Y.Z
   ```

The `v*` tag runs `release.yml`:

1. tests and builds;
2. after a reviewer approves the `pypi` environment, PyPI;
3. a GitHub release with the `.mcpb`;
4. the MCP Registry listing of both, through `registry.yml`.

## Layout

- `src/codev_mcp/engine.py`: the COM wrapper; one worker thread owns the COM
  object
- `src/codev_mcp/server.py`: the MCP tool definitions and the result envelope
- `src/codev_mcp/settings.py`: every setting, read from environment variables
- `src/codev_mcp/edits.py`: lens edits with read-back checks
- `src/codev_mcp/variables.py`: every kind of variable, read from the lens
  written as commands
- `src/codev_mcp/terms.py`: names of shape and decenter values, such as `r^4`,
  and where CODE V keeps them
- `src/codev_mcp/shapes.py`: each surface's asphere and decenter, read from the
  lens written as commands
- `src/codev_mcp/shape_edits.py`: `set_asphere` and `set_decenter`
- `src/codev_mcp/zooms.py`: what is zoomed, and the refusal for edits that would
  overwrite it at every position. A new tool that changes a value calls
  `zooms.refusal` first
- `src/codev_mcp/zoom_edits.py`: `set_zoom`
- `src/codev_mcp/sysdata.py`: fields, wavelengths and aperture
- `src/codev_mcp/apertures.py`: warnings for user apertures that override the
  aperture specification
- `src/codev_mcp/snapshots.py`: named, fingerprinted lens snapshots
- `src/codev_mcp/plots.py`: plots rendered to PNG
- `src/codev_mcp/analyses.py`: typed analyses (RMSSPOT, RMS_1FLD, PSF_1FLD,
  MTF_1FLD, FIE)
- `src/codev_mcp/magnification.py`: magnification at each field and azimuth, for
  frequencies in object space
- `src/codev_mcp/focus.py`: MTF through focus, depth of focus and of field
- `src/codev_mcp/reverse.py`: `reverse_system`: CODE V's macro, the corrections
  and the proof
- `src/codev_mcp/requirements.py`: spec sheets, i.e. each lens's requirements
  and their files
- `src/codev_mcp/compliance.py`: measures and judges requirements, and compares
  snapshots on them. A new quantity needs an entry in
  `requirements.QUANTITIES`, one in `compliance.MEASURES` that calls an
  existing measurement, and its name in `server.Requirement`
- `src/codev_mcp/thickness.py`: centre and edge thickness, sag and air gaps, for
  the manufacturability check and the spec sheet
- `src/codev_mcp/manufacturability.py`: the limits, and what is judged against
  them
- `src/codev_mcp/optimize.py`: typed optimization
- `src/codev_mcp/search.py`: Global Synthesis in a CODE V beside the session, its
  files, and its solutions as snapshots. Long work that must not block the
  session or touch its lens gets its CODE V from `CodeVEngine.beside`
- `src/codev_mcp/ranking.py`: versions ranked as designed and as built, with one
  set of tolerances
- `src/codev_mcp/testplates.py`: `fit_test_plates`: reads the list, runs TES and
  checks what it did
- `src/codev_mcp/catalog_lenses.py`: the vendor lens catalogs, read where CODE V
  keeps them, and inserting a part
- `src/codev_mcp/handoff.py`: the handoff report, and the last tolerancing runs it can
  show, each kept with the lens it was for
- `src/codev_mcp/toldata.py`: tolerances and compensators in the lens, with
  read-back
- `src/codev_mcp/tolerance.py`: TOR sensitivity analysis (listing parser)
- `src/codev_mcp/montecarlo.py`: TOLMONTE runs, statistics and yield
- `src/codev_mcp/build_data.py`: builds the local reference database
- `src/codev_mcp/reference.py`: manual search and glass lookup over that
  database
- `src/codev_mcp/orphans.py`: the ledger of CODE V sessions each server
  started, so the next server can end those a dead server left running
- `src/codev_mcp/ownership.py`: which CODE V process a server started; nothing
  else is ever ended
- `src/codev_mcp/doctor.py`: install checks behind `diagnose` and
  `codev-mcp-doctor`
- `skills/`: workflow skills (design review, optimization loop, glass
  substitution, tolerancing)
- `.claude-plugin/`, `hooks/`: the Claude Code plugin, its marketplace entry
  and its ask hook
- `server.json`: the MCP Registry listing
- `scripts/`: the live CODE V checks and the `.mcpb` builder

Implementation notes:

- **Plot paths.** Plots are written at full size to `<starting
  directory>\plots`, and the agent gets a copy scaled to `max_pixels`. Legacy
  plots (layout, ray fan, field curves, spot) go through `GRA` and `GCV`;
  charts (MTF, PSF) go through `WGF`. CODE V truncates `GRA` file names
  beyond about 80 characters, so plot paths are kept short and relative to the
  starting directory.
- **Attached windows.** In attached mode `StopCodeV` only disconnects, as
  CODE V's interactive-COM examples rely on.

## Sign your commits (DCO)

Every commit must carry a `Signed-off-by` line, certifying the
[Developer Certificate of Origin](https://developercertificate.org/): that you
wrote the change or otherwise have the right to submit it under this project's
licence (Apache-2.0). Add it with:

```powershell
git commit -s
```

The sign-off must use the same email as the commit's author. The Sign-off
workflow (`scripts/check_signoff.py`) checks every commit a push or pull
request adds, and fails naming any that lack one. To sign off commits you
have already made, run `git rebase --signoff <base>`.

The commits up to 0.2.1 (`039a67c`, "Prepare 0.2.1") carry no sign-off. All
of them were written by the maintainer, Brendan Ryan, and the check exempts
them.

This keeps the provenance of every contribution clear, which matters if the
project is later maintained by or with another organization.
