# The plugin asks before risky tools through a PreToolUse hook

Claude Code plugins cannot ship permission rules, and the plugin directory's security scan flags any plugin that changes the user's permission settings ([research](../research/phase3-distribution.md)). So the plugin ships a `PreToolUse` hook that returns "ask" for the tools that `.claude/settings.json` asks about today: `run_command`, `save_lens`, `start_long_command`, `restore_snapshot` and `delete_snapshot`. The README tells users how to turn it off.

## Considered Options

- **`_meta["anthropic/requiresUserInteraction"]` on the server's tools.** Rejected: it prompts on every call, even in auto mode, and offers no "don't ask again"; it is also documented for Claude Code only.
- **README instructions only.** Rejected: an install that does not ask by default contradicts the safety design we want to show Synopsys.
- **A hook that writes the user's `settings.json`.** Rejected: the directory scan flags it.

## Consequences

Plugin tools are named `mcp__plugin_codev-mcp_codev__<tool>`, so the hook's matcher and any rules users write use that prefix, not `mcp__codev__`.
