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

**Edge thickness**:
The thickness of a finished element at its full diameter, where a concave surface is flat outside its clear aperture. CODE V's own (ET), each surface at its own ray footprint, is always named as CODE V's.
_Avoid_: ET (alone), rim thickness

**Not judged**:
What the manufacturability check cannot assess, such as a mirror, a tilted surface or a model glass. Never fine, and listed apart from the verdict, which is about the rest.
_Avoid_: skipped, OK

**Cemented interface**:
Where two elements are bonded: one surface shared by two glasses, or two surfaces of the same shape with only cement or nothing between them.
_Avoid_: cemented surface (for the pair), glue line

**Availability tier**:
A glass's availability on one scale for all catalogs: preferred, standard, inquiry, discontinued or unknown.
_Avoid_: availability code (the catalog's own), status

**Test plate**:
A glass gauge of known radius that a shop holds a polished surface against. A radius is on a plate when it equals one in the shop's list; the lens is fitted when every radius that can be is.
_Avoid_: test glass, master, tooling

**Catalog lens**:
An off-the-shelf lens from a vendor's catalog as it ships with CODE V, known by vendor and part number.
_Avoid_: stock lens, OTS component

**Handoff report**:
The design summary of one lens for a manufacturer: a page to print and the prescription as a table. Not a certified drawing. A section that was not run says so.
_Avoid_: drawing, datasheet, specification

**Decenter kind**:
What a decentered or tilted surface does to those after it: basic (they follow), decenter-and-return (they do not), bend (they follow the reflected axis), reverse (undoes a basic one) or return (back in line with an earlier surface).
_Avoid_: decenter type, and "return" for decenter-and-return

**Zoom position**:
One of the configurations a lens can be in, numbered from 1. A lens with one position is not zoomed.
_Avoid_: configuration (in tool names), zoom state

**Zoomed value**:
A value with one entry per **Zoom position**, even if they are equal for now. Every other value is the same at all of them.
_Avoid_: multi-configuration operand

**Focus shift**:
How far the image surface, or the object, is moved from where it is now, positive away from the lens. The **Depth of focus** is the range of it, for the image, over which the MTF stays at or above a threshold; for the object it is the depth of field.
_Avoid_: defocus (CODE V's own value on the image surface), DOF

**Object-space frequency**:
A spatial frequency measured on the object. The image frequency is it divided by the real magnification at that field and azimuth.
_Avoid_: object frequency (for the image frequency of an object), paraxial conversion

**Not checked**:
The state of a **Requirement** that could not be measured, or whose value is flagged unreliable. Never a pass.
_Avoid_: skipped, unknown, N/A

**Version**:
One state of a lens that can be compared with others: a **Snapshot** or the lens in the session.
_Avoid_: variant, revision

**Global search**:
A run of CODE V's Global Synthesis, which looks for other designs with the same elements beside the session, for as long as it is given.
_Avoid_: global optimization (in tool names), GS

**Solution**:
One design a **Global search** found. Those kept are **Snapshots**.
_Avoid_: candidate, local minimum, hit

**As designed / as built**:
A lens's performance without and with tolerances. As built is the value 97.7% of builds stay within, at the worst field and zoom position, after compensation.
_Avoid_: nominal (alone, in results shown to a designer), toleranced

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
