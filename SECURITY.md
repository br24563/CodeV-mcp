# Security and privacy

codev-mcp is a local MCP server. It runs on your Windows machine, drives your
own CODE V install over COM, and lets Claude use CODE V through tools. This
page covers what those tools can change, what Claude asks you before it acts,
how the CODE V licence is used, and what leaves your machine.

codev-mcp is not made, endorsed or supported by Keysight Technologies, which
has owned CODE V since buying it from Synopsys in October 2025, nor by
Synopsys. CODE V is a trademark of its owner.

## What the agent can change

| Area | Tools | Notes |
| --- | --- | --- |
| The lens in the CODE V session | `set_surface`, `set_variables`, `insert_surface`, `delete_surface`, `set_stop`, `set_fields`, `set_wavelengths`, `set_aperture`, `set_tolerances`, `delete_tolerances`, `optimize`, `fit_test_plates`, `insert_catalog_lens`, `open_lens`, `restore_snapshot` | Each typed edit is read back from CODE V, and an edit that did not stick is reported as a failure. `optimize` and `start_long_command` take a snapshot first, so you can undo them. |
| Any CODE V command | `run_command`, `start_long_command`, `stop_long_command` | These run CODE V command-line text as given. CODE V commands can read and write files and run macros, so these tools can do anything CODE V can do on your account. |
| Files on disk | `save_lens` (writes a `.len` file to any path you can write, overwriting it), `save_snapshot`, `delete_snapshot`, `plot`, `set_requirements` (the lens's spec sheet), `write_handoff_report` (a `.html` file and a `.csv` file), `build_reference_data` (rebuilds `reference.db`) | `write_handoff_report` writes where you say, or in `reports` in the data folder; it never replaces a file unless told to, and then only a report it wrote. Apart from these two, they write only in the data folder (`%USERPROFILE%\codev-mcp` by default). |
| Comparing versions | `compare_versions` | Opens each snapshot in the session in turn. The lens you had, with its variables and tolerances, is put back and verified after each one. |
| Tolerancing runs | `monte_carlo`, `get_monte_carlo_result` | These run on a copy of the lens. The lens, its variables and its tolerances come back unchanged. |
| The CODE V session | `start_session`, `stop_session`, `attach_to_window`, `detach_from_window` | Attaching drives a CODE V window you have open, on its current lens. You see every change in that window. Detaching leaves the window open. |

The rest of the tools (`evaluate`, the analyses, `check_requirements`, `tolerance_analysis`, the
manual, glass and catalog lens lookups, `list_*`, `get_*`, `session_status`, `diagnose`) only read. They are
marked read-only in their MCP annotations. The tools that can overwrite or
discard work are marked destructive.

The server has no network code. It does not open connections, send telemetry
or update itself. CODE V itself contacts your licence server, as it always
does.

## What is asked first

Claude asks you before it runs any of these tools:

- `run_command`
- `start_long_command`
- `save_lens`
- `restore_snapshot`
- `delete_snapshot`

These are the ones that can run arbitrary commands, overwrite files or discard
work without a typed read-back.

Other tools that take text and put it into a CODE V command (`plot`
settings, glass names in `set_surface` and `insert_surface`, the
`open_lens` path) refuse text that could add a command of its own: `;`,
`!`, quotes, and words that would end a plot option or act outside it.

How the asking happens depends on how you installed codev-mcp:

- **Claude Code plugin:** the plugin's ask hook asks before these tools. Your
  own permission rules still apply on top of it. The README says how to turn
  the hook off.
- **Claude Desktop extension:** Claude Desktop asks for your approval the
  first time a tool is used and remembers your answer, even if you uninstall
  and reinstall the extension. Unlike the plugin, it does not ask before every
  call to the five tools above. The extension marks those five as needing
  approval on every call (`anthropic/requiresUserInteraction`), but Claude
  Desktop does not currently act on that.
- **A hand-written MCP config:** nothing is asked unless you add rules. The
  `.claude/settings.json` in this repository is an example for Claude Code.

## The CODE V licence

- In a **background session**, the server starts its own hidden CODE V. It
  takes one licence seat from the first tool call that needs CODE V until any
  of these happens:
  - `stop_session` is called;
  - the client disconnects;
  - 20 minutes pass without a tool call (the idle timeout setting; 0 turns it
    off).
- Before an idle stop, the server snapshots the lens. The next tool call
  starts CODE V again and restores it.
- An **attached window** uses that window's own licence. The server takes no
  extra seat, and the idle timeout does not apply.
- If CODE V fails to start, the server ends the CODE V process it created,
  so it does not hold a seat.
- **A global search or a ranking takes a second seat**, for a CODE V of its own,
  from the call that starts it until it is over. A search can be told to run for
  hours. `session_status` names one that is running, and
  `get_global_search_result` with `stop` ends it.
- The server ends only a CODE V it can prove it started: the process its own
  COM connection names, which must be new and launched by COM. A window you
  open, another codev-mcp server's CODE V and another program's are never
  ended, even if they start at the same moment.
- If the server is ended before it can stop CODE V, for instance by a crash,
  CODE V keeps running and keeps the seat. The server notes the CODE V it
  starts in the data folder (`sessions`). The next server to start ends any
  CODE V whose server is gone, and `diagnose` reports it in the meantime. A
  normal disconnect, including Claude Code's on Windows, releases the seat
  itself.

## What leaves your machine

Only what Claude sees. Tool results go to Claude as part of the conversation,
and are handled under your agreement with Anthropic like anything else you
send it. That includes:

- lens data: surfaces, glasses, system data and analysis results;
- plot images;
- CODE V's listing output;
- text of manual pages that `read_manual_page` returns;
- file paths you or Claude pass to the tools.

`fit_test_plates` reads the list you name and sends Claude the radii and names of
the plates it used, and CODE V only the radii. The vendor lens catalogs and
test-plate lists that ship with CODE V are read from your install, where they
stay, and only while the manual and glass tools setting is on.

Nothing else is sent anywhere. The reference data (the indexed CODE V help
and glass catalogs) is built from your own install. It stays in the data
folder and is never uploaded or shipped with codev-mcp. The same goes for
snapshots, recorded requirements, plots and the server's log (`logs` in the data folder), which
records tool calls and CODE V command texts, including file paths.
`export_support_bundle` zips the log and a diagnosis for you to send by hand;
it sends nothing and never includes lens files.

## Reporting a vulnerability

Please report security issues privately through GitHub's private vulnerability
reporting: the repository's **Security** tab, then **Report a vulnerability**.
Do not open a public issue. Expect a reply within a week. This is a
single-maintainer project, so fixes are best effort.
