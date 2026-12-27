# Build new optics capability before approaching Keysight

[ADR 0004](0004-open-source-toward-keysight.md) put the legal review and the approach to Keysight before any new optics capability. On 2026-12-26 the maintainer reversed that: the next work is what makes codev-mcp most useful to lens designers, in the order of [ROADMAP.md](../../ROADMAP.md)'s Phase 5, and Keysight becomes a side item at the end that holds nothing up.

Everything else in ADR 0004 stands: Apache-2.0, no paid product before Keysight answers, the cautious defaults, and the rules for a refusal or no reply.

## Consequences

- **A refusal costs more.** ADR 0004's rule for a refused §5.2 consent (stop public distribution and archive) still applies, now to a larger body of work.
- **§4.4 still guides the design.** New tools drive CODE V's own features and report its output; they do not reimplement them. Tools that read the data CODE V ships, such as vendor catalogs, are off until the user turns them on, like the manual and glass tools.
- **Trust work continues in parallel** where it needs the maintainer: the clean-install trial (#14), signing (#23) and the live suite on CODE V 2026 (#25).

## Considered Options

- **Keep ADR 0004's order.** Rejected: it leaves the tool's most useful improvements waiting on an answer with no date.
