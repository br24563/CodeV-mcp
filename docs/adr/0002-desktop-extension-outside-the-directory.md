# The Desktop Extension ships from GitHub Releases, not Anthropic's directory

Anthropic's directory no longer accepts `.mcpb` submissions; a local server enters it only inside a plugin ([research](../research/phase3-distribution.md)). Claude Desktop chat ignores a plugin's MCP servers, so a `.mcpb` is still the only way to reach those users. We attach it to each GitHub release and list it in the MCP Registry beside the PyPI package. We leave directory submission until Phase 4, because reviewers would need a CODE V licence that only Synopsys can provide.

## Considered Options

- **Plugin only.** Rejected: it leaves out Desktop chat users, who may well be most optical designers.
