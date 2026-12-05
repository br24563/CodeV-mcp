# Phase 3 distribution: requirements research

Researched 2026-12-05 against primary sources only. Each claim links to the source that owns it. Version or date is noted where the source shows one. The claude.com and code.claude.com pages show no dates and were read on 2026-12-05.

Sources and versions at a glance:

| Source | Version / date seen |
| - | - |
| [modelcontextprotocol/mcpb](https://github.com/modelcontextprotocol/mcpb) | `@anthropic-ai/mcpb` 2.1.2 ([package.json](https://github.com/modelcontextprotocol/mcpb/blob/main/package.json)); last commit 2026-04-22; MANIFEST.md says last updated 2025-12-02 |
| claude.com/docs (directory, plugins, MCPB) | undated, read 2026-12-05 |
| code.claude.com/docs (plugins, hooks, MCP) | undated; mentions features up to Claude Code v2.1.333 |
| [Anthropic Software Directory Policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy) | dated 2026-10-27 |
| [modelcontextprotocol/registry](https://github.com/modelcontextprotocol/registry) | release v1.8.21 (2026-11-27); current server.json schema `2025-12-11` |

## Summary: what this means for codev-mcp

1. **The Desktop Extension directory is closed to new submissions. This changes the ROADMAP.** Anthropic's docs say desktop extension listings are deprecated and the directory no longer accepts MCPB submissions ([Build a desktop extension with MCPB](https://claude.com/docs/connectors/building/mcpb), [Publish to the directory](https://claude.com/docs/directory/publish), [Submit a connector](https://claude.com/docs/connectors/building/submission)). A local server now reaches the directory only inside a **plugin bundle**. One support article dated 2026-10-23 still mentions a submission form ([support article](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)). The developer docs own the process, so treat that article as stale.
2. **Still build the `.mcpb`, but ship it yourself.** Attach it to GitHub Releases, and optionally list it in the MCP Registry as an `mcpb` package. It is the only way to reach users in Claude Desktop **chat**, because chat ignores a plugin's local MCP servers ([platform support](https://claude.com/docs/plugins/platform-support#compare-component-support-by-app)).
3. **Use MCPB `server.type: "uv"`, which needs `manifest_version: "0.4"`, rather than `"python"`.** Claude Desktop ships Node.js but no Python ([MCPB README](https://github.com/modelcontextprotocol/mcpb/blob/main/README.md), [claude.com MCPB page](https://claude.com/docs/connectors/building/mcpb)). The `python` type cannot portably bundle compiled dependencies such as pywin32 ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)). With `uv`, the host provisions Python and installs from `pyproject.toml` ([hello-world-uv](https://github.com/modelcontextprotocol/mcpb/tree/main/examples/hello-world-uv)). Caveat: the CLI's default for new packages is still 0.3 ([constants.ts](https://github.com/modelcontextprotocol/mcpb/blob/main/src/shared/constants.ts)), so test that the installed Claude Desktop accepts 0.4.
4. **Plugins cannot ship permission `ask` rules. This changes the ROADMAP.** Nothing in `plugin.json` or the plugin components carries `permissions` ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#fields), [components](https://code.claude.com/docs/en/plugins/components)). Permission rules are the user's own ([plugin security](https://code.claude.com/docs/en/plugins/security)). There are three substitutes:
   - a plugin `PreToolUse` hook that returns `permissionDecision: "ask"`. The prompt is labelled `[plugin:<name>]` ([hooks](https://code.claude.com/docs/en/hooks)).
   - the server marking tools with `_meta["anthropic/requiresUserInteraction"]`. This is stricter: Claude Code prompts on every call and offers no "don't ask again" ([MCP docs](https://code.claude.com/docs/en/mcp)).
   - README guidance telling users to add ask rules themselves.
5. **Plugin tool names differ from today's names.** A plugin server's tools are named `mcp__plugin_<plugin>_<server>__<tool>` ([MCP docs](https://code.claude.com/docs/en/mcp)). The ask rules in `.claude/settings.json` and the README (`mcp__codev__run_command` …) therefore will not match tools from the plugin. Any hook matcher must use names such as `mcp__plugin_codev-mcp_codev__run_command`.
6. **The plugin launches the server with a pinned `uvx codev-mcp==X.Y.Z`.** The directory blocks unpinned launchers and always holds pinned ones for a human reviewer ([pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist)). The user needs `uv` on PATH, because Claude Code installs only Node dependencies automatically ([loading](https://code.claude.com/docs/en/plugins/loading)). That makes **PyPI publication a prerequisite** for both the plugin and the Registry.
7. **MCP Registry name: `io.github.br24563/codev-mcp`.** Ownership of the PyPI package is proven by an `mcp-name: io.github.br24563/codev-mcp` line in the README that PyPI shows ([package types](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/package-types.mdx)). Publish from Actions with `mcp-publisher login github-oidc` ([GitHub Actions guide](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/github-actions.mdx)). server.json has no field for platform, so it cannot say "Windows-only".
8. **Rethink the "CODE V path" setting.** The running server never reads an install path. It reaches CODE V through the COM ProgID (`CODEV_PROGID`, default `CodeV.Application`; `src/codev_mcp/engine.py`). `CODEV_DIR` is read only by `codev-mcp-build-data` and the doctor (`src/codev_mcp/reference.py`, `build_data.py`). The settings that matter at runtime are `CODEV_IDLE_MINUTES`, `CODEV_PROGID`, `CODEV_START_DIR` and `CODEV_MCP_DATA`. All configuration today is through environment variables. The server has no command-line flags (`server.main()` only calls `mcp.run()`).
9. **Naming.** The name `codev-mcp` passes Claude Code's reserved-name checks ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#name)). The directory still holds for a reviewer any name or display name that could be confused with a well-known brand that isn't yours ([checklist](https://claude.com/docs/plugins/pre-submission-checklist)), so expect review because of "CODE V". The ROADMAP's wording, "codev-mcp, for CODE V", fits this.

Suggested order: (1) publish to PyPI, with the `mcp-name` line in the README; (2) publish to the MCP Registry, with the `pypi` package; (3) cut a GitHub release with the `.mcpb` asset, then republish server.json with a new version that adds the `mcpb` package and its SHA-256; (4) host the marketplace in this repo; (5) optionally submit to the directory once the repo is public.

---

## 1. Claude Desktop Extension (.mcpb, formerly .dxt)

### Status in Anthropic's directory

- Desktop extension listings are deprecated, and the directory "no longer accepts" MCPB submissions. To distribute a local server through the directory, put it in a plugin ([MCPB page](https://claude.com/docs/connectors/building/mcpb#distribute-your-mcpb), [Publish to the directory](https://claude.com/docs/directory/publish#submit-your-plugin-and-your-mcp-server-as-a-connector)).
- Users still install a `.mcpb` by double-clicking it, by dragging it into the window, or through **Settings > Extensions > Advanced settings > Install Extension…**. Installs are per user ([MCPB page](https://claude.com/docs/connectors/building/mcpb#understand-how-users-install-your-mcpb)).
- Private extensions update only when the user installs a new `.mcpb` by hand ([support article](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop), dated 2026-10-23).

### Manifest format and version

- Manifest versions 0.1 to 0.4 exist. The CLI sets `LATEST_MANIFEST_VERSION = "0.4"` and `DEFAULT_MANIFEST_VERSION = "0.3"` for new packages ([constants.ts](https://github.com/modelcontextprotocol/mcpb/blob/main/src/shared/constants.ts)). `mcpb-manifest-latest.schema.json` still pins `"0.3"`, while `mcpb-manifest-v0.4.schema.json` pins `"0.4"` ([schemas/](https://github.com/modelcontextprotocol/mcpb/tree/main/schemas)). MANIFEST.md calls 0.3 current and documents `uv` as "v0.4+" ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)).
- UV support was added in v0.4 on 2025-11-13, and a commit on 2026-03-12 moved it out of experimental ([constants.ts history](https://github.com/modelcontextprotocol/mcpb/commits/main/src/shared/constants.ts)).
- Required top-level fields: `manifest_version` (or the deprecated `dxt_version`), `name`, `version`, `description`, `author` (with `name`), and `server` ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md), [v0.4 schema](https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json)).
- Optional fields: `display_name`, `long_description`, `icon`, `icons`, `screenshots`, `repository`, `homepage`, `documentation`, `support`, `keywords`, `license`, `tools`, `tools_generated`, `prompts`, `prompts_generated`, `privacy_policies`, `compatibility`, `user_config`, `localization`, `_meta` ([v0.4 schema](https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json)).
- `server` requires `type`, `entry_point` and `mcp_config`. `mcp_config` takes `command`, `args`, `env`, and `platform_overrides` keyed by platform ([v0.4 schema](https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json)). MANIFEST.md calls `mcp_config` optional for `uv` ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)), but the JSON schema still requires it, so include it.

### `server.type` and bundling Python with native dependencies

| Type | What it means | Source |
| - | - | - |
| `node` | All dependencies bundled in `node_modules` | [MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md) |
| `python` | All dependencies bundled in `server/lib` (with `PYTHONPATH` set in `mcp_config.env`) or in `server/venv`. Compiled dependencies can't be bundled portably | [MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md), [README](https://github.com/modelcontextprotocol/mcpb/blob/main/README.md) |
| `binary` | Self-contained executable, no runtime | [MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md) |
| `uv` (0.4+) | Dependencies come from `pyproject.toml`, and the host installs them with UV. The bundle must not contain `server/lib` or `server/venv`; use `.mcpbignore` to keep them out | [MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md) |

- Runtime Claude Desktop provides: Node.js is built in on macOS and Windows ([README](https://github.com/modelcontextprotocol/mcpb/blob/main/README.md), [MCPB page](https://claude.com/docs/connectors/building/mcpb#choose-a-language), [support article](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)). No source says Python is built in.
- For `uv`, the example says Claude Desktop downloads the right Python, creates an isolated environment and installs the dependencies, with no setup by the user ([hello-world-uv README](https://github.com/modelcontextprotocol/mcpb/tree/main/examples/hello-world-uv)).
- The example's `mcp_config` is `uv run --directory ${__dirname} src/server.py` ([hello-world-uv manifest](https://github.com/modelcontextprotocol/mcpb/blob/main/examples/hello-world-uv/manifest.json)).
- For codev-mcp this means a `.mcpb` that holds `pyproject.toml`, `src/codev_mcp/` and a small entry script, with `server.type: "uv"`. pywin32 is already gated with `sys_platform == 'win32'` in `pyproject.toml`.
- A PyInstaller `binary` is the fallback if `uv` misbehaves with pywin32.

### Windows-only: `compatibility`

- `compatibility.platforms` accepts `darwin`, `win32` and `linux`. Leaving it out means every platform ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md#compatibility)).
- `compatibility` also takes `claude_desktop` (a semver range) and `runtimes.python` / `runtimes.node` ([v0.4 schema](https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json)).
- Use `"platforms": ["win32"]` and `"runtimes": {"python": ">=3.11"}`.
- Claude Desktop runs on `darwin` and `win32` ([MCPB page](https://claude.com/docs/connectors/building/mcpb#platform-support)).

### `user_config` and how values reach the server

- Types are `string`, `number`, `boolean`, `directory` and `file`. Each option requires `type`, `title` and `description`. Optional properties: `required`, `default`, `multiple` (directory/file only), `sensitive` (string only), and `min`/`max` (number only) ([v0.4 schema](https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json), [MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)).
- Claude Desktop builds the settings UI from `user_config` ([MCPB page](https://claude.com/docs/connectors/building/mcpb#user-configuration)).
- Substitution works in `mcp_config` `args` and `env` ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)):
  - `${user_config.KEY}`; values from `multiple` expand to separate arguments
  - `${__dirname}`
  - `${HOME}`, `${DESKTOP}`, `${DOCUMENTS}`, `${DOWNLOADS}`
  - `${/}` or `${pathSeparator}`
- On Windows, Credential Manager encrypts sensitive fields ([support article](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)).
- Proposed mapping. codev-mcp has no command-line flags today, so use `env`:

| user_config key | type | env var | notes |
| - | - | - | - |
| `idle_minutes` | number, `min: 0`, default 20 | `CODEV_IDLE_MINUTES` | 0 turns the timeout off (`engine.py`) |
| `codev_dir` | directory, optional | `CODEV_DIR` | used only by the reference-database build, see Summary 8 |
| `start_dir` | directory, optional | `CODEV_START_DIR` | working folder that CODE V can see |
| `progid` | string, optional | `CODEV_PROGID` | for installs that register a different COM name |

### Tools, prompts, icons, privacy, signing

- `tools` is an array of `{name, description}`. `prompts` is an array of `{name, text, description?, arguments?}`. `tools_generated` and `prompts_generated` (default false) mark tools or prompts added at runtime ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)).
- The manifest has no field for tool annotations. Annotations come from the server's `tools/list`, which codev-mcp already fills (`_read_only()` and `_changes()` in `server.py`).
- `icon` takes a PNG path or an `https://` URL. `icons` is an array of `{src, size, theme?}` ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)). Anthropic recommends a 512×512 PNG with transparency, 256×256 at minimum ([MCPB page](https://claude.com/docs/connectors/building/mcpb#add-an-icon)).
- `privacy_policies` is an array of URLs, required when the extension connects to services that process user data ([MANIFEST.md](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)). The connector docs require local connectors to have a "Privacy Policy" section in the README and `privacy_policies` in the manifest for 0.2+. They say incomplete policies lead to "immediate rejection" ([Submit a connector](https://claude.com/docs/connectors/building/submission#privacy-policy-for-local-connectors)). That rule belongs to the now-closed MCPB route, but it is a sensible bar.
- Signing ([CLI.md](https://github.com/modelcontextprotocol/mcpb/blob/main/CLI.md)):
  - `mcpb sign <file> [--cert --key --intermediate | --self-signed]`
  - `mcpb verify`, `mcpb info`, `mcpb unsign`
  - The certificate is X.509 PEM, ideally with Code Signing EKU. Self-signed is for development; CA-issued is for production.
  - No source found says whether Claude Desktop treats signed and unsigned bundles differently.

### Directory review policy (now applies to plugins)

- The [Software Directory Policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy) (2026-10-27) requires:
  - all applicable tool annotations, notably `readOnlyHint`, `destructiveHint` and `title` (5E)
  - a test account with sample data so Anthropic can check full functionality (3D)
  - at least three working example prompts (3E)
  - reasonably current dependencies for local servers (5G)
  - a privacy policy link when the software collects user data or connects to a remote service (3A)
- The policy has **no route for software that needs a third-party licence**, so reviewers may be unable to run codev-mcp. See Open questions.
- The policy has no explicit trademark rule. It forbids IP infringement (1F) and descriptions that cause confusion (2C).

---

## 2. Claude Code plugins and marketplaces

### plugin.json and layout

- The manifest lives at `.claude-plugin/plugin.json`. Only `name` is required, and every other file sits at the plugin root ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#manifest-file)).
- Fields include ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#fields)):
  - `displayName`, `version`, `description`, `author`, `homepage`, `repository`, `license`, `keywords`
  - `userConfig`, `hooks`, `mcpServers`, `skills`, `engines`
  - the directory-only fields `icon`, `documentationUrl`, `supportUrl`, `privacyPolicyUrl`, `termsOfServiceUrl`
- Default locations ([standard layout](https://code.claude.com/docs/en/plugins/manifest-reference#standard-layout)):
  - `skills/<name>/SKILL.md`
  - `hooks/hooks.json`
  - `.mcp.json`
  - `bin/`. claude.ai and Cowork refuse to install a plugin that has a top-level `bin/`.
- The existing `skills/` folder can be reused as-is.
- A `CLAUDE.md` at the plugin root is not loaded ([components](https://code.claude.com/docs/en/plugins/components#skills)).
- MCP servers go in `.mcp.json` or inline under `mcpServers`. Paths use `${CLAUDE_PLUGIN_ROOT}`, and `${CLAUDE_PLUGIN_DATA}` points at persistent data ([components](https://code.claude.com/docs/en/plugins/components#mcp-servers)).
- `mcpServers` also accepts a `.mcpb` path or URL ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#mcpservers)). The directory holds a bundled `.mcpb` for a reviewer and blocks one fetched from a URL ([checklist](https://claude.com/docs/plugins/pre-submission-checklist#files-in-the-plugin-folder)).

### userConfig

- Types are `string`, `number`, `boolean`, `directory` and `file`, with `title`, `description`, `required`, `default`, `options`, `multiple`, `sensitive` and `min`/`max` ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#user-configuration)).
- Values are referenced as `${user_config.KEY}` in MCP server `command`, `args` and `env`. Hooks receive them as `CLAUDE_PLUGIN_OPTION_<KEY>` (same source).
- Non-sensitive values are stored under `pluginConfigs` in the user's `settings.json` (same source).
- `${user_config.*}` is rejected in shell-form hook commands (same source).
- The table in Section 1 maps directly: `"env": {"CODEV_IDLE_MINUTES": "${user_config.idle_minutes}"}`.

### Permission `ask` rules: not shippable

- No `permissions` key exists in `plugin.json`, and the components list (skills, commands, agents, hooks, MCP/LSP, monitors, themes, output styles, workflows, `bin/`) has no permission component ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#fields), [components](https://code.claude.com/docs/en/plugins/components)).
- The plugin security page says the user's permission rules apply to a plugin's MCP tool calls ([plugin security](https://code.claude.com/docs/en/plugins/security)). It describes no way for a plugin to add rules.
- The directory's security scan looks for undisclosed behaviour such as "changing Claude's permission settings" ([checklist](https://claude.com/docs/plugins/pre-submission-checklist#prepare-for-the-security-scan)). So a hook that writes to the user's `settings.json` is also out.
- Closest mechanisms:
  1. **Plugin `PreToolUse` hook returning `"ask"`.**
     - Write the matcher with the full plugin tool name, e.g. `mcp__plugin_codev-mcp_codev__(run_command|save_lens|start_long_command|restore_snapshot|delete_snapshot)` ([hooks: match MCP tools](https://code.claude.com/docs/en/hooks), [components](https://code.claude.com/docs/en/plugins/components#hooks)).
     - Return `hookSpecificOutput.permissionDecision: "ask"`, which "prompts the user to confirm". Decision precedence is deny > defer > ask > allow, and the prompt is labelled `[plugin:<name>]` ([hooks: PreToolUse decision control](https://code.claude.com/docs/en/hooks)).
     - The user's deny and ask rules are still evaluated ([permissions](https://code.claude.com/docs/en/permissions)).
     - Windows: a shell-form hook runs in Git Bash, or in PowerShell when Git Bash isn't installed. Exec form needs a real `.exe` ([hooks: exec form and shell form](https://code.claude.com/docs/en/hooks)).
     - The directory holds hooks that run non-shell files for a reviewer ([checklist](https://claude.com/docs/plugins/pre-submission-checklist#choices-a-reviewer-always-checks)).
  2. **`_meta["anthropic/requiresUserInteraction"]: true` in the server's `tools/list`** ([MCP: require approval](https://code.claude.com/docs/en/mcp)).
     - Claude Code prompts on every call, even in `acceptEdits`, `auto` and `bypassPermissions`.
     - It offers no "don't ask again", and allow rules don't skip the prompt.
     - It denies in `dontAsk` mode and in `-p` runs.
     - This works without a plugin, but it is stricter than an ask rule. Long AUT runs would prompt every time.
     - Documented for Claude Code only. Unknown in Claude Desktop.
  3. **Mod `tool.check` handler.** Mods are JavaScript inside Claude Code that can return `ask` ([mods events](https://code.claude.com/docs/en/plugins/mods/events)). They need more machinery than a hook.
  4. **Documentation.** The README tells users to add ask rules with the plugin tool names.

### Launching the server

- Directory rules ([checklist: what the plugin runs](https://claude.com/docs/plugins/pre-submission-checklist#review-what-the-plugin-runs-and-connects-to)):
  - Launchers (`uvx`, `uv run`, `pipx run`, `npx` …) must pin an exact version, such as `uvx <package>==1.2.3`, or else validation blocks.
  - `uv run` must use `--locked` or `--frozen`.
  - Even when pinned, a launcher is always held for a reviewer ("Runs a pinned npx or uvx package").
  - A local server should run a file in the plugin with plain arguments, not through a shell.
  - Command paths must start from `${CLAUDE_PLUGIN_ROOT}`, with no other variable.
- Claude Code's automatic dependency install covers Node packages only. Python dependencies must be installed from a hook into `${CLAUDE_PLUGIN_DATA}` ([loading](https://code.claude.com/docs/en/plugins/loading)).
- Practical choices:
  - **(a)** `"command": "uvx", "args": ["codev-mcp==0.2.0"]`. Simplest. Needs `uv` on the user's PATH and PyPI first. Held for a reviewer.
  - **(b)** Vendor `pyproject.toml` and `uv.lock` in the plugin folder and run `uv run --locked --directory ${CLAUDE_PLUGIN_ROOT} codev-mcp`. No PyPI needed, still held, and every plugin file must stay under 256 KiB ([checklist](https://claude.com/docs/plugins/pre-submission-checklist#files-in-the-plugin-folder)).
- Windows details:
  - Substituted paths use forward slashes, e.g. `C:/Users/...` ([manifest reference: env vars](https://code.claude.com/docs/en/plugins/manifest-reference#quoting-and-path-separators)).
  - On disconnect, Claude Code on Windows closes the server's stdin, then ends its process tree **300 ms** later. Before v2.1.296 it ended the tree at once ([MCP: how Claude Code stops a stdio server](https://code.claude.com/docs/en/mcp)). Check that `main()`'s `engine.stop()` releases the licence within that window.
- Where a plugin's local server runs: Claude Code yes; Cowork only when the session runs on your computer; claude.ai chat no ([platform support](https://claude.com/docs/plugins/platform-support#compare-component-support-by-app)).

### marketplace.json and hosting in this repo

- The file is `.claude-plugin/marketplace.json`. Required fields: `name`, `owner` (`name` required) and `plugins`. Each plugin entry needs `name` and `source` ([marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference#top-level-fields)).
- Relative sources resolve from the marketplace root. `..` is refused ([marketplace reference: relative path](https://code.claude.com/docs/en/plugins/marketplace-reference#relative-path-plugin-source)).
- Same-repo pattern: put `marketplace.json` beside `plugin.json`, with one entry whose `source` is `"./"` and whose name matches `plugin.json`. Users run `claude plugin marketplace add br24563/CodeV-mcp`, then `claude plugin install codev-mcp@<marketplace-name>` ([publish](https://code.claude.com/docs/en/plugins/publish#publish-through-your-own-marketplace)).
- The plugin folder can also be a subfolder, e.g. `./plugin`, if repo-root files shouldn't ship.
- Reserved marketplace names include `claude-plugins-official`, anything starting `claude-code-…`, names that look official, and `<owner>-<repo>` collisions ([reserved names](https://code.claude.com/docs/en/plugins/marketplace-reference#reserved-names)).
- Auto-update is off by default for third-party marketplaces ([publish](https://code.claude.com/docs/en/plugins/publish#ship-updates-to-users)).
- The `claude-plugins-official` marketplace "doesn't take submissions" through the directory portal ([publish](https://code.claude.com/docs/en/plugins/publish#submit-to-anthropics-directory)). The community marketplace holds third-party plugins "submitted to Anthropic" ([Anthropic's marketplaces](https://code.claude.com/docs/en/plugins/anthropic-marketplaces)).

### Anthropic directory submission (plugins)

- Who and where:
  - Submit at claude.ai/directory/manage on a paid plan ([Publish to the directory](https://claude.com/docs/directory/publish#confirm-you-can-submit-to-the-directory)).
  - The source must be a GitHub repo, public before the listing goes live.
  - Your connected GitHub account needs push access ([Submit your plugin](https://claude.com/docs/plugins/submit#before-you-submit-a-plugin)).
- Review:
  - Every version gets automated validation and a security scan.
  - A person reviews each new listing ([Publish to the directory](https://claude.com/docs/directory/publish#prepare-for-review)).
  - The form asks data-handling questions: personal data, other destinations, retention, under-18 use ([Submit your plugin](https://claude.com/docs/plugins/submit#submit-a-plugin)).
- Blocking checks ([checklist](https://claude.com/docs/plugins/pre-submission-checklist)):
  - a README of at least 40 words
  - a `LICENSE` file or the `license` field
  - no `..` paths
  - names that are not reserved
  - unpinned launchers
- Checks that hold for a reviewer:
  - non-text binaries, such as an `.ico` or a compiled `.exe`
  - files over 256 KiB
  - names that could be confused with a well-known brand
  - pinned launchers
- Claude Code naming rules ([manifest reference: name](https://code.claude.com/docs/en/plugins/manifest-reference#name)):
  - A name starting `claude-` or `anthropic-` is an error.
  - "official" next to either word is an error.
  - `claude` as a whole word anywhere else draws a warning.
- Once listed, the plugin reaches Claude Code users as `<name>@synced` ([publish](https://code.claude.com/docs/en/plugins/publish#how-a-listed-plugin-reaches-claude-code-users)).

---

## 3. MCP Registry

- **Status:** the registry is still marked "preview", and breaking changes or data resets may occur ([authentication](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/authentication.mdx)).
- **Schema:** the current released version is `2025-12-11`. Later changes sit under "Draft (Unreleased)" ([server.json CHANGELOG](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/server-json/CHANGELOG.md)).
  - `$schema` is `https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json` ([package types](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/package-types.mdx)).
  - Required: `name` (pattern `^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$`, max 200), `description` (max **100** characters), `version` ([schema](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json)).
  - Other fields: `title`, `websiteUrl`, `repository`, `icons`, `packages`, `remotes`, `_meta`.
  - There is **no platform or OS field**.
  - The `pyproject.toml` description is 102 characters, so server.json needs a shorter one.
- **PyPI package entry:**
  - Fields: `registryType: "pypi"`, `identifier: "codev-mcp"`, `version`, `transport: {"type": "stdio"}`, optional `runtimeHint: "uvx"` and `environmentVariables`. Each variable takes `name`, `description`, `isRequired`, `isSecret`, `default` and `format` (`string|number|boolean|filepath`) ([generic server.json](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/server-json/generic-server-json.md), [schema](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json)).
  - Only `https://pypi.org` is accepted ([official registry requirements](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/server-json/official-registry-requirements.md)).
- **PyPI ownership check:**
  - The README, which becomes the PyPI description, must contain `mcp-name: io.github.br24563/codev-mcp` ([package types: PyPI](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/package-types.mdx)).
  - It can be hidden in an HTML comment.
  - A boundary must follow it, so not a trailing period.
  - The current README has no such line.
- **Namespace:** GitHub auth grants `io.github.<username>/*`. Organisation namespaces need the Owner role, which the interactive device flow can't currently prove. OIDC and PATs can ([authentication](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/authentication.mdx)). Under a personal account, `io.github.br24563/codev-mcp` works.
- **mcp-publisher:** commands are `init`, `login github | github-oidc | dns | http …`, `validate` and `publish` ([CLI commands](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/cli/commands.md)).
- **Publishing from Actions:** give the workflow `permissions: id-token: write`, then run `./mcp-publisher login github-oidc` and `./mcp-publisher publish`. The guide pins `mcp-publisher` to a release and verifies its Sigstore bundle with cosign ([GitHub Actions guide](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/github-actions.mdx)).
- **Versions:** each published version must be unique and is immutable once published. Version ranges are refused ([versioning](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/versioning.mdx)).
- **Ordering:** the registry hosts metadata only, so the package must be published first ([quickstart](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/quickstart.mdx)). The ownership check reads the published PyPI description, so the `mcp-name` line must be in the README of the release that gets uploaded.
- **Listing the .mcpb too:**
  - Use `registryType: "mcpb"`, with `identifier` set to a GitHub or GitLab **release download URL** ([package types: MCPB](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/package-types.mdx), [requirements](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/server-json/official-registry-requirements.md)).
  - The URL must contain "mcp". The repo name `CodeV-mcp` satisfies this.
  - A `fileSha256` is required. The registry doesn't verify it, but clients do before installing.
  - One server.json can list both the `pypi` and `mcpb` packages.

---

## Open questions / unknowns

1. **Can directory reviewers test codev-mcp without CODE V?** Policy 3D asks for a test account ([policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy)). No source says how software that needs a commercial licence is handled. Options to raise through the portal's appeals or contact channel ([Submit your plugin](https://claude.com/docs/plugins/submit#appeal-a-refusal-or-a-rejection)):
   - recorded demos
   - the mock-engine test suite
   - a reviewer licence arranged with Keysight (ties into Phase 4)
2. **Does the Claude Desktop build users have accept `manifest_version` 0.4 and `server.type: "uv"`?** The CLI default is still 0.3 ([constants.ts](https://github.com/modelcontextprotocol/mcpb/blob/main/src/shared/constants.ts)). Anthropic's Claude Desktop docs mention only bundled Node ([MCPB page](https://claude.com/docs/connectors/building/mcpb)). Test on a clean Windows machine.
3. **Does pywin32 work when uv installs it** in Desktop's managed environment and with `uvx`? Unverified: pip and uv don't run pywin32's post-install step. Test `win32com.client.Dispatch("CodeV.Application")` from a clean `uvx codev-mcp`.
4. **The "settings" plugin component.** The platform table lists "`settings`" as loaded by Claude Code ([platform support](https://claude.com/docs/plugins/platform-support#compare-component-support-by-app)). The current manifest reference and components pages document no such key or file, and nothing ties it to permission rules. Check with `claude plugin validate` before relying on it.
5. **Licence release on disconnect.** Can `engine.stop()` release the CODE V seat within Claude Code's 300 ms Windows shutdown window ([MCP docs](https://code.claude.com/docs/en/mcp))? The CODE V COM server lives outside the server's process tree, so it may outlive the server if the window runs out. Claude Desktop's shutdown behaviour is undocumented.
6. **Is `requiresUserInteraction` honoured by Claude Desktop and Cowork?** It is documented for Claude Code only ([MCP docs](https://code.claude.com/docs/en/mcp)).
7. **Signing.** Does Claude Desktop show signed and unsigned `.mcpb` files differently, or require signatures? Not documented in the sources reviewed ([CLI.md](https://github.com/modelcontextprotocol/mcpb/blob/main/CLI.md)).
8. **Substitution of an empty optional `user_config`.** It is undocumented whether an unset optional value becomes an empty string or is dropped. The code already treats empty `CODEV_IDLE_MINUTES` and `CODEV_DIR` as unset (`engine.py`, `reference.py`), so either is safe.
9. **CODE V trademark.** CODE V moved from Synopsys to Keysight in October 2025 (see the addendum below). No primary source on Keysight's rules for using "CODE V" was found, and the current registrant of US registration 1630637 was not confirmed. The directory's brand check holds such names for a reviewer ([checklist](https://claude.com/docs/plugins/pre-submission-checklist#manifest-and-plugin-name)).

---

## Addendum (2026-12-05): CODE V's owner and licence terms

- **Owner.** Keysight Technologies completed its purchase of Synopsys's Optical Solutions Group, including CODE V, on 2025-10-17 ([press release](https://www.businesswire.com/news/home/20251017434407/en/)). The CODE V 2026 help's legal notice is (c) Keysight and points to Keysight's EULA at [keysight.com/find/sweula](https://www.keysight.com/find/sweula).
- **EULA read:** Keysight Software End-User License Agreement, published 2025-05-01, doc 5991-3402. Sections that bear on codev-mcp, read literally (not legal advice):
  - **4.4** bars using the Software "as training input or prompt-based input into any Generative AI Program". Using the Software's output to train one is allowed. Section 2 defines Software to include documentation, data and license files, so `search_manual`, `read_manual_page` and the glass lookups are the most exposed. Analysis results are output.
  - **5.2** bars integrating "or otherwise combin[ing]" the Software with third-party software without Keysight's prior written consent. CODE V ships its own COM API (and a MATLAB wrapper under `com/MATLAB_CV_API`), so the intended scope is unclear.
  - **4.5** bars providing access to the Software via a web or network application, which rules out a hosted connector.
  - **4.6** bars third parties from accessing, benefiting from or using the Software, so directory reviewers cannot use a customer's licence.
  - **20** lets a separate signed agreement with Keysight take precedence, and supplemental terms in the documentation may grant more rights.
- **Trademark.** No Keysight trademark-usage guidelines for third parties were found. Synopsys's [trademarks page](https://www.synopsys.com/company/legal/trademarks-brands) predates the sale.
