# codev-mcp for CODE V

<!-- mcp-name: io.github.br24563/codev-mcp -->

codev-mcp lets Claude work in CODE V, the optical design program, through your
own licensed install. Claude can:

- open and edit lenses, aspheres and tilted surfaces included, with every
  change read back;
- run analyses: spot size, wavefront, MTF, distortion and field curves;
- optimize with typed constraints, and search for different designs overnight;
- rank designs by how they perform once built, not only on paper;
- keep a lens's requirements and check any version of it against them;
- tolerance with TOR and Monte Carlo;
- plot the design;
- search your CODE V manual and glass catalogs.

It runs on your Windows machine and ships no CODE V software or data.

**Unofficial.** codev-mcp is not made, endorsed or supported by Keysight
Technologies, which has owned CODE V since buying it from Synopsys in October
2025, nor by Synopsys. CODE V is a trademark of its owner.

- What the agent can change, what Claude asks first, how the licence is used
  and what leaves your machine: [SECURITY.md][security]
- What an agent does with it: [the first trial][trial1] (ten prompts on the
  Cooke triplet) and [the second][trial2] (a double Gauss through
  optimization, a glass change and tolerancing)

## What you need

- Windows 10 or 11
- CODE V installed, with its COM server registered (the CODE V installer does
  this)
- A CODE V licence. Each background session takes one seat while it runs, and
  a global search or a ranking takes a second one.

## Install

| You use | Install | What you get |
|---|---|---|
| Claude Desktop | [the `.mcpb` extension](#claude-desktop) | The server. Nothing else to install. |
| Claude Code | [the plugin](#claude-code) | The server, four lens-design skills, and an ask-first hook |
| Another MCP client | [the PyPI package](#other-mcp-clients) | The server |

### Claude Desktop

1. Download `codev-mcp-<version>.mcpb` from the [latest release][releases].
2. Open it. If Windows asks which app to use, choose Claude. Or drag it into
   Claude Desktop, or use **Settings → Extensions → Advanced settings →
   Install Extension…**.
3. Review the [settings](#settings). The defaults suit most installs; leave
   the folders blank.

Claude Desktop fetches a Python and codev-mcp itself, so the first tool call
can take a minute or two.

Claude Desktop asks for your approval the first time a tool is used, then
remembers your answer. Unlike the plugin, it does not ask before every call to
the risky tools. See [SECURITY.md][security].

Extensions do not update themselves. Install the new `.mcpb` for each release.

### Claude Code

Install [uv](https://docs.astral.sh/uv/) once; it fetches codev-mcp and a
Python for it:

```powershell
winget install astral-sh.uv
```

Then, in Claude Code:

```
/plugin install codev-mcp --marketplace br24563/CodeV-mcp
```

On older Claude Code versions, run `/plugin marketplace add
br24563/CodeV-mcp` first, then `/plugin install codev-mcp@codev-mcp`.

The plugin brings:

- the server, pinned to a released version on PyPI;
- the [settings](#settings);
- four skills: design review, optimization loop, glass substitution and
  tolerancing. Claude uses them when you ask for that kind of work.

**It asks first.** The plugin asks you before every call to `run_command`,
`start_long_command`, `save_lens`, `restore_snapshot` and `delete_snapshot`:
the tools that can run any CODE V command, overwrite a file or discard work.

- It does this with a hook, because a plugin cannot ship permission rules. The
  prompt therefore appears even where your own rules would allow the tool.
- If you would rather not be asked, register the server yourself as below and
  write your own rules.
- The plugin's tools are named `mcp__plugin_codev-mcp_codev__<tool>`.

### Other MCP clients

codev-mcp is on [PyPI](https://pypi.org/project/codev-mcp/) and in the
[MCP Registry](https://registry.modelcontextprotocol.io/) as
`io.github.br24563/codev-mcp`. With uv installed, the command is
`uvx codev-mcp==<version>`.

**Claude Code without the plugin:**

```powershell
claude mcp add codev -- uvx codev-mcp==0.5.0
```

Or put this in `.mcp.json` in your project; Claude Code asks you to approve it
the first time:

```json
{
  "mcpServers": {
    "codev": { "type": "stdio", "command": "uvx", "args": ["codev-mcp==0.5.0"] }
  }
}
```

To be asked before the risky tools, add ask rules to `.claude/settings.json`:

```json
{
  "permissions": {
    "ask": [
      "mcp__codev__run_command",
      "mcp__codev__start_long_command",
      "mcp__codev__save_lens",
      "mcp__codev__restore_snapshot",
      "mcp__codev__delete_snapshot"
    ]
  }
}
```

An ask rule still asks in `bypassPermissions` mode. Setting
`CODEV_REQUIRE_APPROVAL=1` asks before every call to those tools even in auto
mode. In a headless run (`claude -p`) there is no one to ask, so those calls
are denied.

**Any client:** CODE V finds its licence server through environment variables
(`SNPSLMD_LICENSE_FILE` or `LM_LICENSE_FILE`). Some clients trim the
environment they pass, as the Python SDK's `stdio_client` does by default. If
either variable is missing, codev-mcp uses the value set in Windows (yours
first, then the machine's). If yours is set only in a shell or script, pass it
through to the server.

## First steps

1. **Decide whether to turn on the manual and glass tools.** They are off by
   default; see [Manual and glass tools](#manual-and-glass-tools). If you
   turn them on, ask Claude to "build the CODE V reference data".
   - `build_reference_data` indexes your CODE V help and loads your glass
     catalogs into the data folder. It takes a few minutes and no licence.
   - Until it is built, manual search and glass lookup say so; everything else
     works.
   - Rebuild it (`rebuild: true`) after a CODE V update.
2. **Check the setup.** Ask Claude to "run diagnose". It checks:
   - Python and the packages;
   - which CODE V install the COM registration points at, and any stale
     registrations;
   - whether the folders are visible to CODE V;
   - the reference data;
   - leftover background CODE V sessions;
   - the settings.

   It prints a fix for anything wrong and never starts CODE V. To check that
   CODE V starts and a licence is free, ask Claude to start a session.
3. **Try it.** For example:
   - "Open the Cooke triplet sample (`cv_lens:cooke1`) and review the design."
   - "Optimize it for RMS spot size, keeping the focal length at 50 mm and
     every lens at least 2 mm thick at the edge."
   - "The second element's glass is discontinued. Find a substitute with a
     similar index and dispersion, swap it in and re-optimize."
   - "Tolerance the lens for MTF at 30 lp/mm and predict the yield if 0.4 is
     the minimum."
   - "Search for better designs overnight at 50 mm focal length with edges of
     at least 1 mm, then tell me which will be best once built."
   - "Show me the layout and the ray fans."

## Settings

The Desktop extension and the plugin offer four settings. Other clients set
the same names as environment variables. A blank value means the default.

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| Idle timeout (minutes) | `CODEV_IDLE_MINUTES` | `20` | Stop CODE V and free the licence seat after this long without a tool call; `0` turns it off |
| Data folder | `CODEV_MCP_DATA` | `%USERPROFILE%\codev-mcp` | Snapshots, plots, reports and the reference data |
| CODE V install folder | `CODEV_DIR` | from the COM registration | Where the reference data is built from, and where the vendor catalogs and test-plate lists are |
| Manual and glass tools | `CODEV_REFERENCE_TOOLS` | off | Turns on `search_manual`, `read_manual_page`, `lookup_glass`, `search_glass`, `build_reference_data`, `find_catalog_lens`, `insert_catalog_lens`, and the test-plate lists that ship with CODE V; see below |

### Manual and glass tools

These seven tools are off unless you turn them on: `search_manual`,
`read_manual_page`, `lookup_glass`, `search_glass`, `build_reference_data`,
`find_catalog_lens` and `insert_catalog_lens`. So is naming a list that ships
with CODE V in `fit_test_plates`; your own list needs no setting. They send text
from the CODE V help and data from the glass, vendor lens and test-plate
catalogs to Claude. Keysight's current CODE V licence (EULA section 4.4) bars using the
software, which it defines to include its documentation and data, as prompt
input to generative AI. Whether that covers these tools has not been settled
with Keysight, so codev-mcp leaves the choice to you: turn the setting on
only if your own CODE V licence allows it. While they are off they return
`ok: false` and name the setting.

Keep the data folder out of `%LOCALAPPDATA%` and `%APPDATA%`. Inside the Claude
desktop app, Windows redirects new folders there into the app's private
store. CODE V, which COM starts outside the app, cannot see them, so it fails
to start and snapshots cannot be saved or restored. `diagnose` and
`session_status` warn about it.

Advanced settings, as environment variables only:

| Variable | Default | Meaning |
|---|---|---|
| `CODEV_PROGID` | `CodeV.Application` | COM ProgID; set it to pick a specific install |
| `CODEV_START_DIR` | `<data folder>\work` | CODE V's starting directory, where snapshots and plots are kept |
| `CODEV_REQUIRE_APPROVAL` | off | `1` marks the five risky tools as needing approval on every call (`anthropic/requiresUserInteraction`). Claude Code honours it, even in auto mode; Claude Desktop currently does not. The Desktop extension sets it; the plugin uses its hook instead |

## How it keeps your work safe

**Edits are read back.** CODE V accepts some edits that it then ignores or
turns into something else, with at most a warning. The edit tools guard
against this:

- Every change is read back. One that did not stick is a failure, and later
  changes in the same call are not applied.
- A value held by a solve (for example the PIM paraxial image thickness) is
  refused unless `release_solves` is true. Without this, varying the PIM
  thickness quietly deletes the image solve.
- Variable codes are read from the lens itself, because the `(VAR Ik)`
  database items go stale after a variable is frozen or coupled: `set_variables`
  reads the listing (`LIS`), and `list_variables` also writes the lens as
  commands (`WRL`) to a temporary file, which has every kind of variable.
- Glasses are read back as `NAME_CATALOG` (`HF1_CDGM`), because the same name
  can be in several catalogs. Glasses in no catalog, such as model glasses and
  private glasses defined in the lens, keep the name CODE V gives.
- Making a glass variable replaces it with a fictitious glass model, and the
  tool says so.
- Vignetting factors are stored per field number and do not follow a change of
  fields, so `set_fields` recomputes them (`SET VIG`) unless told otherwise.
- A user aperture on the stop replaces the EPD, FNO or NA in CODE V's analyses,
  and `SET VIG` enlarges beams to fill it. The tools warn in both cases.
- Object-space settings on an object at infinity (object heights, object NA)
  are accepted by CODE V but meaningless, so they are refused.

**Aspheres, decenters and tilts.** `set_asphere` and `set_decenter` change one
surface, all or nothing: if any part fails, the lens is put back.

- Coefficients are named by their power of the radial height: `r^4`, `r^6` and
  so on, in lens units. Forbes coefficients are `Q0`, `Q1` and so on, with their
  normalization radius. CODE V's letters are not used, because its odd asphere
  numbers them differently.
- Spheres, conics, even and odd polynomial aspheres, and Forbes Qbfs and Qcon
  can be edited. Other surface types, such as toroids and free forms, are shown
  but not changed.
- A change of type that would lose coefficients is refused unless `discard` is
  true. Solves and pickups must survive every change.
- Picked-up values are shown but not changed, because CODE V would ignore the
  new value. Zoomed ones are for `set_zoom`.
- The result gives the sag at the edge of the clear aperture, and where the next
  surface went, so that a wrong sign or power shows up at once.

**Zoom positions.** `set_zoom` does all of it: how many positions there are,
which values differ between them, and their titles.

- One call can turn a fixed lens into a zoom: the number of positions, a
  thickness for each at the gaps that move, an image solve at every position,
  and a field or f-number for each. It is all or nothing, and read back at every
  position, with the focal length of each.
- A value can change at one position and stay at the others, or be made the same
  everywhere again. What that gives up is listed, and so is every value of a
  position that is removed.
- No other tool overwrites a zoomed value. A plain CODE V command sets it at
  every position without a word, so `set_surface`, `set_asphere`,
  `set_decenter`, `set_fields`, `set_wavelengths`, `set_aperture`, `set_stop`
  and `replace_glass` refuse and name `set_zoom`. Values that are not zoomed
  still change as before, at every position.
- CODE V holds a constraint at zoom position 1 unless it names another, and
  its paraxial image solve acts there only unless it is zoomed. The results say
  so when it applies.
- CODE V has no weight for a position as a whole. `optimize` takes
  `zoom_weights` and multiplies the field weights with them for that run.

**Reversing a system.** `reverse_system` runs CODE V's own reverse macro, then
corrects and checks it, because the macro drops solves and pickups without a
word, turns default apertures into real ones and sets another aperture.

- The light cone is kept: the new aperture is the NA the lens had at its image,
  the new fields are the points that the chief rays reached there, and
  vignetting has the edge rays meet the stop where they did. An object at
  infinity becomes an image at infinity, and the reverse.
- It is proved, not assumed. The reference rays of every field and zoom position
  are sent back and must meet every surface where they did, and every statement
  of the lens (aspheres, glasses, apertures, variables, couplings, tolerances)
  must be there again on its surface. If not, the lens is put back and the
  answer says what is in the way.
- Solves and pickups cannot be taken over, because their meaning follows the
  light. They are listed, and go only with `discard`, their values staying.
- Refused, among others: non-sequential parts, lens arrays, gradient indices
  that vary along the axis, and most systems with tilts that differ by zoom
  position.

**Mirrors.**

- `set_surface` with `mirror` makes a surface reflect, or refract again.
- CODE V measures thicknesses along +z, and light runs the other way after a
  mirror. So thicknesses are normally negative after one mirror, positive after
  two, also behind a fold (`set_decenter`, kind `bend`). Signs are not turned for
  you: `thickness_signs` names those that go against the light, and a defocus on
  the image, whose sign turns too. Radii keep their signs.
- A mirror has the same medium on both sides. The glass that followed the
  surface is dropped, and does not come back when it refracts again.

**Focus and object space.**

- Focus shifts are in lens units from where the image (or object) is now.
  Positive is away from the lens, for both, also behind a mirror.
- With an object-space frequency, each field and azimuth has its own
  magnification, from real chief rays close to that field. The paraxial one is
  given too. At 5% distortion they differ enough to change the MTF.
- Depth of field moves the object and refocuses nothing; the aperture stop keeps
  its size.

**Snapshots.** Snapshots are `.len` files with a fingerprint of each lens:
title, EFL, stop, counts, and every surface's radius, thickness and glass. A
restore counts as successful only if the restored lens matches its
fingerprint. `optimize` and `start_long_command` take a snapshot first, so a
run that goes wrong can be undone. The newest 20 automatic snapshots are kept.

**Glass swaps.** `replace_glass` changes one glass on several surfaces, all or
nothing: if one surface does not take the new glass, the lens is put back.

**Test plates.** `fit_test_plates` puts every spherical radius on a plate of your
shop's list with CODE V's own fitting (TES), and optimizes what is variable in
between.

- The list is a text or CSV file with one radius per line and the plate's name
  after it.
- Optimize first, make the air gaps variable, and give the same constraints and
  limits again. Without the constraint, the focal length drifts.
- Aspheres, zoomed, coupled and solved radii are left alone, each with its
  reason. A radius that follows another by a pickup gets the same plate.
- Every radius is read back on its plate. With `max_spot_growth_percent` or
  `keep_requirements`, a lens that got worse than you allow is put back.
- CODE V matches radii only. Whether a plate covers the diameter is for the shop
  to confirm.

**Off-the-shelf lenses.** `find_catalog_lens` looks a part up or searches near a
focal length and diameter in the 13 vendor catalogs that ship with CODE V.
`insert_catalog_lens` puts one in your lens, either way round, with its clear and
edge apertures, and checks every surface against the catalog. The catalogs can be
out of date, and availability is not checked: compare with the vendor's page
before you order.

**Handoff report.** `write_handoff_report` writes one web page for a manufacturer, to
read in any browser or print, and the prescription beside it as a CSV file with
every digit.

- It has the layout, prescription and sign conventions, clear diameters, aspheric
  coefficients with sags to check them against, element and edge thicknesses, zoom
  spacings, tolerances with units, what CODE V says about discontinued glasses, and
  the verdicts on your requirements and on manufacturability.
- Expected as-built performance and yield are in it if you ran
  `tolerance_analysis` and `monte_carlo` on this very lens since the server
  started. If the lens changed afterwards, they are left out and the report says so.
- Nothing is estimated: a section that was not run says that it was not.
- Reports go to `reports` in the data folder unless you name a file. A file that is
  there is kept unless you ask for it to be overwritten.
- It is a design summary, not a certified drawing. Coatings, surface quality,
  glass grades and the like are not in it.

**Manufacturability.** `check_manufacturability` says which elements are hard or
impossible to make as designed.

- The edge is that of the finished element: both surfaces at its full diameter,
  a concave one flat outside its clear aperture. The diameter comes from your
  user or edge apertures, or from the ray footprint where there are none, and
  the result says which. Nothing is added for mounting.
- CODE V's own edge thickness `(ET)`, which `optimize`'s `min_edge` holds, takes
  each surface at its own ray footprint, so it can be larger. Both are given.
- The default limits are shop rules of thumb, not facts about your supplier.
  Give your supplier's instead. A lens beyond a rule of thumb gets the verdict
  "review"; "fail" is for what cannot be made at all or breaks a limit you gave.
- Cemented elements are judged one by one, like any other. Where two separate
  surfaces are cemented, with a layer thinner than 0.1 mm or nothing between
  them, their radii must match. The cement itself, and stress between glasses
  that expand differently, are not covered.
- Mirrors, tilted, decentered or non-rotational surfaces, and model, private
  and gradient glasses are listed as not judged. The verdict is about the rest:
  "pass_where_judged" when nothing there is beyond a limit. Only a lens that was
  judged throughout gets a "pass".

**Requirements.** `set_requirements` records what a lens must achieve, once:
each entry is a target with a tolerance, a minimum or a maximum, for all fields
and zoom positions or for some. Claude then checks the lens against them after
each change.

- The requirements belong to one lens, known by its CODE V title. They are kept
  in the data folder and never used for a lens with another title, unless you
  say so. A lens needs a title of its own first.
- The values are those of the other tools: MTF as from `get_mtf`, for instance.
  They are nominal, without tolerances.
- The verdict is a pass only if everything was measured and met. What could not
  be measured is `not_checked`, with the reason: a ray failure, a Strehl ratio
  or MTF that CODE V says may be wrong, the length of a lens folded by mirrors,
  distortion without rotational symmetry, a user aperture on the stop that
  overrides the specified beam.
- If a field changes, a requirement on that field number is not checked until it
  is recorded again. Other changes since then, such as the aperture, are given
  as warnings.

**Global search.** `global_search` runs CODE V's Global Synthesis from the
current lens, with the settings of `optimize`, for the minutes you give, up to
a week.

- It runs in a CODE V of its own with a second licence seat. The session's lens
  is not changed and you can go on working on it. If your licence has one seat,
  `release_session` gives the session's seat to the search; the lens comes back
  when the search is over.
- CODE V writes each solution to disk as it finds it. If CODE V, the licence
  server or codev-mcp stops, what was found is collected by the next
  `get_global_search_result`. The search itself ends with codev-mcp, so leave
  Claude open overnight, and the computer awake.
- CODE V does not react to a request to stop a search before its time is up, so
  stopping early ends the search's CODE V. No solution is lost.
- The best 10 (or `keep`) become snapshots such as `search-1-01`. Near-duplicates
  are listed and left out. `delete_snapshot` with `search-1-*` discards them and
  the search's files.
- It keeps the number of elements and the glasses, unless a glass is a variable.

**As designed and as built.** `rank_versions` ranks snapshots twice, side by
side: by what you choose (or the spec sheet) as designed, and by TOR with
tolerances as built.

- Every version gets the same tolerances, and the result states them: CODE V's
  default set, with your sizes by type where you give them, and focus as the
  compensator; or the tolerances of one version, for versions with the same
  surfaces. The ranking depends on them, so use your supplier's.
- A version is as good as its worst field and zoom position. TOR's value is the
  one that 97.7% of builds stay within, assuming small, independent errors;
  check the choice with `monte_carlo`.
- A version that could not be ranked is listed with the reason.

**The licence seat.** Any tool that needs CODE V starts a hidden background
session, which takes one seat. With a single seat and the CODE V GUI open,
those calls fail with a licence error; use your own window instead (below).

The seat is released by `stop_session`, when the client disconnects, or after
the idle timeout. If the server is ended before it can stop CODE V, for
instance by a crash, the next codev-mcp server to start ends that CODE V and
frees the seat; `diagnose` reports it until then. codev-mcp only ends a CODE V
it can prove it started, so windows you open and CODE V sessions of other
programs are left alone, whenever they start. Before an idle release the lens is snapshotted. The next
tool call starts CODE V again, restores the lens and says so in a
`session_notice`. A running long command is never interrupted. If the snapshot
fails, the seat is kept rather than lose the lens.

**Your own CODE V window.** `attach_to_window` drives a CODE V window you have
open instead of a hidden session. You see every command and edit happen on
its current lens. Give the window's PID UI (`eva (pid ui)` in its command
window), or 0 for the first open window.

- The window's own version and licence are used. No extra seat is taken, and
  the idle timeout does not apply.
- `detach_from_window`, or `stop_session` while attached, ends the connection
  and leaves the window open.
- Attaching is refused while a background session runs, so its lens is not
  lost. If you close the window, tools say so instead of quietly starting a
  hidden session.

## Tools

Every tool returns a JSON object with at least these keys. For `plot`, that is
the first content item.

| Key | Meaning |
|---|---|
| `ok` | `true` if the call did what was asked |
| `errors` | Error messages CODE V raised during the call (empty for tools that do not use CODE V) |
| `warnings` | Warning messages CODE V raised, or setting problems for `session_status` |
| `lens_notices` | Present when there are any: what CODE V says about the lens's glasses each time it loads the lens (discontinued, availability to be checked, index data for another temperature). Given once per lens, and again by `open_lens` and `run_command` |
| `error_detail` | Present when `ok` is `false`: what went wrong, in one message |

`ok` can be `true` with warnings, since CODE V often accepts a command and only
warns. Some failures also carry an older key (`error` or `exception`), but
`error_detail` always holds the message. When `ok` is `false`, the MCP result
is also marked `isError`, so clients and their logs show the call as failed.

| Tool | Purpose |
|---|---|
| `session_status` | Is a session running, the settings in effect, and setting problems (never starts CODE V) |
| `diagnose` | Check the install and say how to fix what is wrong (never starts CODE V) |
| `export_support_bundle` | Zip the server's log and a diagnosis into one file for a bug report; nothing is sent |
| `start_session` / `stop_session` | Take and release the licence |
| `attach_to_window` / `detach_from_window` | Drive your open CODE V window instead of a background session; detaching leaves it open |
| `run_command` | Run command-line text, return the listing |
| `evaluate` | Evaluate a database item or expression, e.g. `(EFL)` |
| `open_lens` / `save_lens` | Restore or save a lens |
| `get_system_summary` | Title, EFL, f-number, wavelengths, fields; for a zoom lens the focal length, f-number and length at each position |
| `get_surface_table` | Radius, thickness, glass, semi-diameter per surface; which reflect; and, where there is one, its asphere (type, conic, coefficients), its decenter and tilt, and its values at each zoom position |
| `get_system_data` | Fields (type, values, weights, vignetting), wavelengths and reference, and the aperture with which of EPD/FNO/NA/NAO is fixed; for a zoom lens its positions, their titles, and every value that differs between them |
| `set_fields` / `set_wavelengths` / `set_aperture` | Change them, confirmed by read-back; vignetting is recomputed when fields change |
| `set_surface` | Change radius, thickness, glass or clear aperture, or make a surface a mirror and back; confirmed by read-back |
| `set_asphere` | Make a surface a conic, an even or odd asphere, a Forbes Qbfs or Qcon, or a sphere again; set its conic and coefficients. Confirmed by read-back, with the sag |
| `set_decenter` | Decenter and tilt a surface, and choose what follows it: basic, decenter-and-return, bend (fold mirror), reverse, return. Confirmed by read-back, with the next surface's position |
| `set_zoom` | Set the number of zoom positions, copy or remove some, title them; give radii, thicknesses, glasses, apertures, aspheres, tilts, fields, weights, vignetting, stop or f-number a value per position, change one, or make it the same again. Read back at every position, with what was given up |
| `reverse_system` | Turn the whole system end for end with CODE V's macro, keeping the light cone: aperture, fields, vignetting, stop and wavelengths before and after. Every statement and every reference ray is checked against the original; otherwise the lens is put back |
| `replace_glass` | Change one glass for another on several surfaces in one call, by surface numbers or wherever the old glass is; confirmed by read-back, all or nothing |
| `set_variables` / `list_variables` | Vary or freeze radii, thicknesses, glasses, conics, aspheric coefficients, decenters and tilts, at every zoom position or chosen ones, all or nothing; list every variable (grating and per-zoom ones too), couplings and solves |
| `insert_surface` / `delete_surface` / `set_stop` | Change the surface sequence and the stop |
| `get_rms_spot` | RMS spot diameter per field |
| `get_wavefront_error` | RMS wavefront error per field, nominal or best focus, with Strehl from the PSF and (where valid) the Maréchal estimate |
| `get_field_aberrations` | Distortion, sagittal and tangential field curves and astigmatism every 10% of the field |
| `get_mtf` | Modulation and diffraction limit per field and frequency, azimuths 0 (radial) and 90 (tangential). Frequencies at the image, or at the object of a finite-conjugate system, converted with the real magnification at each field, which every row gives |
| `get_mtf_through_focus` | MTF over a range of focus: best focus per field, the best compromise over the fields, and the depth of focus at a modulation you give; or the depth of field, by moving a finite object. Leaves the lens as it was |
| `plot` | Layout, ray fans, field curves, spot diagrams, MTF or PSF as images, at every zoom position or one |
| `save_snapshot` / `restore_snapshot` | Save the lens under a label; restore it and verify it matches |
| `list_snapshots` / `delete_snapshot` | Manage saved snapshots; a label ending in `*` deletes all that begin so |
| `set_requirements` / `list_requirements` | Record what the lens must achieve, and read it back: focal length, f-number or NA, back focus, length, diameter, edge and centre thickness, magnification, MTF (at image or object frequencies), depth of focus, spot, wavefront, Strehl, distortion. Kept with the lens across restarts |
| `check_requirements` | The current lens against its requirements: pass, fail or not checked for each, with the value, the margin and the worst field and zoom position, and an overall verdict |
| `compare_versions` | Snapshots and the current lens side by side on the same requirements. The session's lens is put back afterwards |
| `check_manufacturability` | Centre and edge thickness and sag of every element, and the air gaps; what is impossible, beyond a limit or near it, with the margin; clear diameters that grew since a snapshot; what could not be judged |
| `optimize` / `get_optimization_result` | Optimization from structured constraints, thickness limits and field weights. Reports the error function, per-cycle history, variables before and after, whether each constraint was met, why AUT stopped, and thickness-limit violations. On a zoom lens: a constraint and a weight for each position, and focal length and spots before and after at each |
| `global_search` / `get_global_search_result` | Look for different designs with CODE V's Global Synthesis, for minutes or overnight, beside the session; see how far it is, stop it early, and get the solutions as snapshots |
| `rank_versions` | Rank a search's solutions, or any snapshots, as designed and as built with the same tolerances, side by side, with elements, length and the manufacturability verdict |
| `fit_test_plates` | Fit the radii to your shop's list of test plates with CODE V's TES, optimizing the rest in between under your constraints; each radius before and after with its plate, and the performance and requirements before and after |
| `start_long_command` / `poll_long_command` / `stop_long_command` | Optimization and other long runs; a snapshot is taken first |
| `list_tolerances` / `set_tolerances` / `delete_tolerances` | The lens's tolerances and compensators, with units and qualifiers (e.g. `R` on cemented rolls): CODE V's default set, single entries, deletions. Confirmed by read-back, all or nothing |
| `tolerance_analysis` | TOR on RMS wavefront or MTF, in sensitivity mode (the lens's tolerances) or inverse mode (a full budget that `set_tolerances` accepts). Gives per-field expected performance with tolerances (97.7%), cumulative probabilities, compensator range, and the tolerances that matter most. Leaves the lens's tolerances as they were |
| `monte_carlo` / `get_monte_carlo_result` | TOLMONTE on spot size, MTF, Strehl or encircled energy: per-field spread over random builds, and yield against a threshold, compensated on the back focus or chosen variables. Runs on a copy of the lens |
| `write_handoff_report` | A report of the lens for a manufacturer, as a page to print and the prescription as CSV: drawing, prescription, thicknesses, tolerances, verdicts, as-built performance and yield if they were run, and what is missing |
| `build_reference_data` | Build the manual and glass reference data from your install, in the background, with no licence |
| `reference_status` | Whether the reference data is built, what it holds, and a running build's progress |
| `search_manual` / `read_manual_page` | Full-text search of the CODE V help, then read a page |
| `lookup_glass` | nd, Vd, CTE, transmission range, properties and availability for a glass, with a tier that compares across catalogs |
| `search_glass` | Glasses near an (nd, Vd) point, nearest first or by availability tier, discontinued left out by default |
| `find_catalog_lens` | Look up an off-the-shelf lens by part number, or search the vendor catalogs near a focal length and diameter |
| `insert_catalog_lens` | Insert such a lens, either way round, with its real apertures; confirmed by read-back, all or nothing |

**About the glass data:**

- nd and Vd are computed from each glass's dispersion formula at the d, F and
  C lines. They are used only where they agree with the catalog's six-digit
  glass code; otherwise the code's rounded values are used, and
  `index_source` says which.
- `availability_tier` puts the catalogs' own availability codes on one scale:
  `preferred`, `standard`, `inquiry` (made rarely, or on request),
  `discontinued`, and `unknown` for a code whose meaning is not on it.
- CTE is reported in ppm/K for the catalog's stated temperature range.
- Catalog properties stored as 0 mean "not given" and are left out.

## Troubleshooting

- **"Cannot connect to license server":** CODE V did not reach a licence
  server. If the message shows `localhost` and yours is elsewhere, set
  `SNPSLMD_LICENSE_FILE` in Windows' environment variables, or pass it to the
  server (see [Other MCP clients](#other-mcp-clients)). Otherwise check that
  the server is up, and your VPN if it needs one.
- **Licence error naming a CODE V version:** each version needs its own
  licence feature.
- **The wrong CODE V version runs:** which install runs is decided by the COM
  registration, and a per-user registration overrides the machine-wide one.
  CODE V points it at the last version installed or the last one run, so
  starting a version once from its own shortcut makes it the one codev-mcp
  drives.
  - `diagnose` shows which install COM resolves to, and `start_session`
    reports the version that answered.
  - After switching, rebuild the reference data.
- **A call returned `timed_out`:** CODE V stopped answering. Each call has a
  deadline (5 minutes, or a `run_command`'s own `timeout_s` plus 30 seconds).
  When a background session misses it, codev-mcp ends that CODE V, which frees
  the licence seat, and the next call starts a new session with no lens loaded:
  bring your work back with `restore_snapshot` or `open_lens`. Your own
  attached CODE V window is never ended; finish or cancel the command there,
  or use `detach_from_window`. If the result has `codev_left_running`,
  codev-mcp could not tell for certain which process it had started, so it
  ended none: a `cvgui.exe` without a window in Task Manager may hold a seat.
- **A call returned `not_run`:** it waited behind another call for the whole
  deadline, or the session ended while it waited. It was not sent to CODE V
  and will not be later, so it is safe to repeat once CODE V is free.
- **CODE V will not start from Claude Desktop, or snapshots go missing:** the
  data folder is probably under AppData; see [Settings](#settings).
- **Anything else:** ask Claude to run `diagnose`, and
  [open an issue][issues] with its output. To include what happened, ask
  Claude to "export a support bundle" and attach the zip it names.

The server keeps a log in the data folder's `logs` folder: each tool call
(its name, whether it worked, how long it took and the error) and each CODE V
command. It rotates at 1 MB and keeps four older files. It stays on your
machine unless you send it.

## Privacy

codev-mcp has no network code: it sends no telemetry and contacts no service.
CODE V contacts your licence server as usual. Tool results, including lens
data, plots and manual text, go to Claude as part of your conversation, like
anything else you send it. The reference data, snapshots, plots and the log
stay on your machine. Details: [SECURITY.md][security].

## Support

**Supported versions.** codev-mcp supports the two latest CODE V releases on
Windows 10 and 11: currently CODE V 2025.03 and 2026.01. 2025.03 passes the
live test suite. 2026.01 has been checked without a licence (its COM
interface, manual pages and sample lenses match 2025.03) but has not yet been
through the live suite. When a new CODE V release comes out, the oldest one
leaves the list.

**Help.** Report problems and ask questions in
[GitHub issues](https://github.com/br24563/CodeV-mcp/issues). Answers are
best effort, from one maintainer, with no promised response time. Response
times, help with your own workflows and custom tools are available under a
paid consulting agreement; ask in an issue or through the contact on the
maintainer's GitHub profile.

**Releases.** Patch releases come out as fixes are needed, and minor
releases roughly every three months. What changed in each release is in
[CHANGELOG.md](https://github.com/br24563/CodeV-mcp/blob/main/CHANGELOG.md). Install the latest release before reporting a
problem: the Desktop extension does not update itself.

## Contributing, roadmap and licence

[CONTRIBUTING.md][contributing] covers installing from source, the tests, and
the live CODE V checks. Commits are signed off under the DCO, and vendor
material stays out. See [ROADMAP.md][roadmap] for where the project is heading.

Licensed under the Apache License 2.0; see [LICENSE][license] and
[NOTICE][notice]. The repository contains no CODE V software, documentation or
data. Please keep vendor-derived material out of issues and pull requests:
manual text, glass catalogs and CODE V lens files.

[security]: https://github.com/br24563/CodeV-mcp/blob/main/SECURITY.md
[trial1]: https://github.com/br24563/CodeV-mcp/blob/main/demos/cooke1-trial.md
[trial2]: https://github.com/br24563/CodeV-mcp/blob/main/demos/phase2-trial.md
[releases]: https://github.com/br24563/CodeV-mcp/releases/latest
[issues]: https://github.com/br24563/CodeV-mcp/issues
[contributing]: https://github.com/br24563/CodeV-mcp/blob/main/CONTRIBUTING.md
[roadmap]: https://github.com/br24563/CodeV-mcp/blob/main/ROADMAP.md
[license]: https://github.com/br24563/CodeV-mcp/blob/main/LICENSE
[notice]: https://github.com/br24563/CodeV-mcp/blob/main/NOTICE
