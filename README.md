# codev-mcp

Experimental MCP server that lets a coding agent drive CODE V through its COM
API. Code only: it uses your own licensed CODE V install at runtime and ships
no vendor data.

## Requirements

- Windows with CODE V installed and its COM server registered (the installer does this)
- Python 3.11+

## Install

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

## Build the reference data

```powershell
.venv\Scripts\codev-mcp-build-data.exe
```

Indexes your CODE V help for full-text search and loads your glass catalogs
into `%LOCALAPPDATA%\codev-mcp\reference.db`. It finds the install from the
COM registration (or pass `--codev-dir`), starts no CODE V session and uses no
licence. It takes a few minutes. Nothing it produces is committed: the data
comes from your own licensed install and stays on your machine. Until it is
built, the reference tools return an "unavailable" result and everything else
works.

## Check the install

```powershell
.venv\Scripts\python.exe scripts\reference_test.py
.venv\Scripts\python.exe scripts\smoke_test.py
.venv\Scripts\python.exe scripts\edit_test.py
.venv\Scripts\python.exe scripts\mcp_client_test.py
```

The first checks the reference data against published glass values and needs
no licence. The second drives CODE V directly; the third exercises every edit
tool on a sample lens, including a short optimization that must move the
variables and nothing else; the last launches the server over stdio and calls
its tools the way an agent would. The last three take a licence seat for a few
seconds.

## How edits are checked

CODE V accepts some edits that it then ignores or turns into something else,
with at most a warning. The edit tools guard against this:

- Every change is read back; one that did not stick is a failure, and later
  fields in the same call are not applied.
- A value held by a solve (for example the PIM paraxial image thickness) is
  refused unless `release_solves` is true. Without this, varying the PIM
  thickness quietly deletes the image solve.
- Variable codes are read from the lens listing (`LIS`), because the
  `(VAR Ik)` database items go stale after a variable is frozen or coupled.
- Making a glass variable replaces it with a fictitious glass model; the tool
  says so.

## Register with Claude Code

```powershell
claude mcp add codev -- C:\full\path\to\.venv\Scripts\python.exe -m codev_mcp
```

## Tools

| Tool | Purpose |
|---|---|
| `session_status` | Is a session running (never starts one) |
| `start_session` / `stop_session` | Take and release the licence |
| `run_command` | Run command-line text, return the listing |
| `evaluate` | Evaluate a database item or expression, e.g. `(EFL)` |
| `open_lens` / `save_lens` | Restore or save a lens |
| `get_system_summary` | Title, EFL, f-number, wavelengths, fields |
| `get_surface_table` | Radius, thickness, glass, semi-diameter per surface |
| `set_surface` | Change radius, thickness, glass or clear aperture, confirmed by read-back |
| `set_variables` / `list_variables` | Vary or freeze radii, thicknesses and glasses; list variables, couplings and solves |
| `insert_surface` / `delete_surface` / `set_stop` | Change the surface sequence and the stop |
| `get_rms_spot` | RMS spot diameter per field |
| `get_wavefront_error` | RMS wavefront error and Strehl per field, nominal or best focus |
| `get_mtf` | Modulation and diffraction limit per field and frequency, azimuths 0 and 90 |
| `start_long_command` / `poll_long_command` / `stop_long_command` | Optimization and other long runs |
| `reference_status` | Whether the reference data is built and what it holds |
| `search_manual` / `read_manual_page` | Full-text search of the CODE V help, then read a page |
| `lookup_glass` | nd, Vd, CTE, transmission range, properties and availability for a glass |
| `search_glass` | Glasses near an (nd, Vd) point, nearest first, discontinued left out by default |

The reference tools never start CODE V.

Every tool returns an envelope with `ok`, `errors`, `warnings` and `plots`,
filled from CODE V's COM events, so the agent can tell "ran" from "ran cleanly".

CODE V is started on the first tool call that needs it, not when the server starts.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `CODEV_PROGID` | `CodeV.Application` | COM ProgID; set to pick a specific install |
| `CODEV_START_DIR` | `%TEMP%\codev-mcp` | CODE V starting directory (recovery and listing files go here) |
| `CODEV_DIR` | from the COM registration | CODE V install folder used by the reference build |
| `CODEV_MCP_DATA` | `%LOCALAPPDATA%\codev-mcp` | Where the reference database is written |

## Licensing note

CODE V finds its licence server through the environment. An MCP client that
launches the server with a trimmed environment (the Python SDK's
`stdio_client` does by default) produces "Cannot connect to license server";
pass the full environment through.

Which install runs is decided by the COM registration of the ProgID, and a
per-user registration (HKCU) overrides the machine-wide one. `start_session`
reports the version that actually answered.

## Layout

- `src/codev_mcp/engine.py` — COM wrapper; one worker thread owns the COM object
- `src/codev_mcp/edits.py` — lens edits with read-back checks
- `src/codev_mcp/analyses.py` — typed analyses (RMSSPOT, RMS_1FLD, MTF_1FLD)
- `src/codev_mcp/build_data.py` — builds the local reference database
- `src/codev_mcp/reference.py` — manual search and glass lookup over that database
- `src/codev_mcp/server.py` — MCP tool definitions
- `scripts/` — reference, connection and end-to-end tests

## Glass data notes

- nd and Vd are computed from each glass's dispersion formula at the d, F and
  C lines and accepted only where they agree with the catalog's six-digit
  glass code. Otherwise the glass code's rounded values are used, and
  `index_source` says which.
- CTE is reported in ppm/K for the catalog's stated temperature range.
- Catalog properties stored as 0 mean "not given" and are left out.
