# codev-mcp

An MCP server that lets an agent drive a user's own licensed CODE V install, and the ways it reaches Claude users.

## Sessions

**Licence seat**:
One concurrent use of the user's CODE V licence. A **Background session** holds one while it runs; an **Attached window** uses the window's own.
_Avoid_: licence, token

**Background session**:
A hidden CODE V instance the server starts, owns and stops, released after a period without tool calls.
_Avoid_: engine, headless session

**Attached window**:
A CODE V window the user opened, which the server drives without owning; detaching leaves it open.
_Avoid_: interactive session, GUI session

**Snapshot**:
A saved copy of the lens with a fingerprint, so a restore can be checked against what was saved.
_Avoid_: backup, checkpoint

**Requirement**:
One thing a lens must achieve, as a limit on a quantity that can be measured: a target with a tolerance, a minimum or a maximum, for some or all fields and zoom positions.
_Avoid_: constraint (what an optimization holds), specification, goal

**Spec sheet**:
The **Requirements** recorded for one lens, known by its title, and kept across restarts.
_Avoid_: requirement set, spec file

**Not checked**:
The state of a **Requirement** that could not be measured, or whose value is flagged unreliable. Never a pass.
_Avoid_: skipped, unknown, N/A

**Version**:
One state of a lens that can be compared with others: a **Snapshot** or the lens in the session.
_Avoid_: variant, revision

**Reference data**:
The manual and glass catalogs indexed from the user's own CODE V install, kept only on their machine.
_Avoid_: reference database, docs index

## Distribution

**Channel**:
One way a Claude user installs codev-mcp: the **Plugin**, the **Desktop Extension** or the **Registry listing**.
_Avoid_: distribution, target

**Plugin**:
The Claude Code package that carries the server, the skills and the **Ask hook** together, offered from this repository's marketplace.
_Avoid_: extension, add-on

**Desktop Extension**:
The `.mcpb` bundle a Claude Desktop user installs from a GitHub release.
_Avoid_: DXT, connector

**Registry listing**:
The entry in the MCP Registry that names codev-mcp's published packages.
_Avoid_: registry entry, catalog listing

**Ask hook**:
The **Plugin**'s check that makes Claude ask the user before a tool that can change files or run arbitrary commands.
_Avoid_: ask rules (those are the user's own permission settings)
