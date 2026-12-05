# The Desktop Extension ships from GitHub Releases, not Anthropic's directory

Anthropic's directory no longer accepts `.mcpb` submissions; a local server enters it only inside a plugin ([research](../research/phase3-distribution.md)). Claude Desktop chat ignores a plugin's MCP servers, so a `.mcpb` is still the only way to reach those users. We attach it to each GitHub release and list it in the MCP Registry beside the PyPI package. We leave directory submission until Phase 4, because reviewers would need a CODE V licence that only Keysight, CODE V's owner since October 2025, can provide.

## Consequences

The extension cannot ask before every risky call as the plugin's hook does. Claude Desktop asks before a tool's first use and remembers the answer, even across reinstalls, and it ignores `anthropic/requiresUserInteraction` (tested 2026-12-05). The extension still sets that flag (`CODEV_REQUIRE_APPROVAL`), so it takes effect if Desktop starts honouring it; SECURITY.md states the difference.

## Considered Options

- **Plugin only.** Rejected: it leaves out Desktop chat users, who may well be most optical designers.
