# Roadmap

The long-term goal is for this to become an official Claude connector for
CODE V. Two facts shape the plan:

- **"Official" needs Keysight.** Keysight Technologies has owned CODE V
  since buying Synopsys's Optical Solutions Group in October 2025, and an
  official connector would normally be published or endorsed by the vendor.
  Reviewers also cannot test it without a CODE V licence, and Keysight's EULA
  bars third parties from using a customer's (section 4.6). The realistic
  path is a project good enough that Keysight wants to adopt or sponsor it.
- **It ships as a local extension, not a remote connector.** The server drives
  CODE V over COM on the user's Windows machine, so it is distributed as a
  Claude Desktop Extension (`.mcpb`), a Claude Code plugin, and a listing in
  the MCP Registry, rather than as a remote connector in claude.ai.

The project stays open source and earns, if at all, from consulting and
support, and nothing commercial happens before it is safe and its releases
are trustworthy ([ADR 0004](docs/adr/0004-open-source-toward-keysight.md),
from [docs/research/commercial-readiness.md](docs/research/commercial-readiness.md)).
New capability comes first, though, and Keysight is approached alongside it,
last ([ADR 0005](docs/adr/0005-capability-before-keysight.md)).

## Phase 0: prototype (done)

32 tools (session control, analyses, edits with read-back, snapshots, plots,
reference search), live test scripts, a first trial
([demos/cooke1-trial.md](demos/cooke1-trial.md)), Apache-2.0 licence, public
repository.

## Phase 1: harden it (in progress)

Works reliably on other lenses and other machines.

- [x] Wider live coverage: `scripts/coverage_test.py` runs the core tools on
      zoom, afocal, finite-object, mirror, aspheric and decentered sample
      lenses, and `--sweep` covers all 160 sample lenses.
- [ ] A second CODE V version (2026.01, "2026 Update 0.1"). Done without a
      licence, with `scripts/version_check.py`: the COM type library matches
      2025.03 exactly (all 21 members the tools use present and unchanged),
      the manual pages the tools rely on are unchanged apart from an example
      path and chapter numbers, the 160 sample lenses are the same, and the
      reference data builds from its files and passes the reference test.
      Still to do: the live suite, which needs a CODE V 2026 licence.
- [x] A fake CODE V layer so unit tests run in CI without a licence.
- [x] GitHub Actions running the unit tests on every push.
- [x] MCP tool annotations (read-only, destructive, idempotent hints).
- [x] Packaging ready for PyPI; publishing itself still to do.
- [x] Publish to PyPI (trusted publishing from a release tag): 0.1.0, as the
      first step of Phase 3.
- [x] `codev-mcp-doctor`: checks install, COM registration, AppData
      redirection, data folder, reference data, leftover processes, and
      optionally the licence (`--engine`).
- [x] Contribution sign-off (DCO), so a later handover stays simple.
      Commits up to 0.2.1 lack it; CI has enforced it since (Phase 4, #29).

**Done when** CI runs on every push, a second machine installs from PyPI, and
the live suite passes on both CODE V versions.

## Phase 2: close the capability gaps

Covers a designer's main workflow without raw commands.

- [x] Typed optimization (`optimize`): variables, constraints, thickness
  limits, field weights, error function type and cycles; the result comes
  from CODE V's database (AUT.ERF), with per-cycle history, variables before
  and after, and each constraint's achieved value. Constraints CODE V rejects
  are named rather than silently dropped.
- [x] System data (`get_system_data`, `set_fields`, `set_wavelengths`,
  `set_aperture`), confirmed by read-back, with vignetting recomputed when
  fields change and object-space settings refused for an object at infinity.
- Aspheres and zoom: moved to Phase 5.
- Tolerancing:
  - [x] Sensitivities and expected as-built performance (`tolerance_analysis`,
    from TOR, on RMS wavefront or MTF), in sensitivity mode (the lens's own
    tolerances, or CODE V's default set) or inverse mode (a draft budget),
    leaving the lens's tolerances as they were.
  - [x] Setting tolerances and compensators through typed tools
    (`list_tolerances`, `set_tolerances`, `delete_tolerances`), confirmed by
    read-back from TLI.
  - [x] Monte Carlo (`monte_carlo`, from TOLMONTE) on spot size, MTF, Strehl
    or encircled energy, with per-field spread and yield against a threshold,
    run on a copy of the lens.
- [x] Interactive mode (`attach_to_window`, `detach_from_window`): drive the
  user's open CODE V window through CVLocator, with events captured as in a
  background session; detaching leaves the window open.
- [x] Skills (`skills/`): design review, optimization loop, glass
  substitution, tolerancing. They ship with the Claude Code plugin in Phase 3.

**Done when** a second trial covering optimization, a glass change and a
tolerance run uses `run_command` at most once.

## Phase 3: distribution

Installable by Claude users without Python setup. Requirements researched in
[docs/research/phase3-distribution.md](docs/research/phase3-distribution.md);
decisions in [docs/adr/](docs/adr/). Order:

- [x] Read the current requirements for the Desktop Extension directory, the
  Claude Code plugin marketplace and the MCP Registry. Two findings changed
  the plan: the directory no longer accepts `.mcpb` submissions, and plugins
  cannot ship permission rules.
- [x] Publish 0.1.0 to PyPI (the Phase 1 item), with an `mcp-name` line in
  the README for the Registry's ownership check.
- [x] MCP Registry listing as `io.github.br24563/codev-mcp`, published from
  the release workflow.
- [x] Claude Code plugin `codev-mcp` (server key `codev`), with this
  repository as its marketplace: server through a pinned `uvx`, the skills,
  and a `PreToolUse` ask hook in place of the ask rules
  ([ADR 0001](docs/adr/0001-plugin-asks-through-a-hook.md)). Its one
  prerequisite is `uv`. pywin32 works when uv installs it.
- [x] Desktop Extension (`.mcpb`, `server.type: "uv"`), Windows-only,
  attached to each GitHub release and added to the Registry listing, not
  submitted to the directory
  ([ADR 0002](docs/adr/0002-desktop-extension-outside-the-directory.md)).
  It relies on Claude Desktop's own tool approval. Built by
  `scripts/build_mcpb.py`; it pins the PyPI release, so Desktop runs the
  published package. (pywin32 works under uv, so no PyInstaller fallback.)
  Checked in Claude Desktop: manifest 0.4 and the uv runtime are accepted,
  settings arrive. Desktop asks before a tool's first use and remembers the
  answer across reinstalls; it ignores `requiresUserInteraction`, so unlike
  the plugin it does not ask before every risky call.
- [x] Settings in every channel: idle timeout, data folder, and an optional
  CODE V install folder for the reference build
  ([ADR 0003](docs/adr/0003-no-codev-path-setting.md)).
- [x] No terminal steps: `build_reference_data` and `diagnose` tools.
- [x] Licence seat on disconnect, measured with `scripts/disconnect_test.py`.
  A clean disconnect and Claude Code's 300 ms kill both release the seat:
  the server stops CODE V in about 0.25 s. An instant kill leaves CODE V
  holding it, so each server records the CODE V it starts
  (`<data folder>\sessions`), and the next server to start ends any whose
  server is gone. `diagnose` reports them until then.
- [x] One `v*` tag publishes PyPI, the `.mcpb` and the Registry listing, with
  versions in lockstep.
- [x] `SECURITY.md`: what the agent can change, what is asked first, licence
  seats, that nothing leaves the machine except tool results Claude sees,
  and how to report a vulnerability.
- [x] README rewritten as the documentation page, around the channels.
- [x] Name "codev-mcp for CODE V", marked unofficial and not affiliated with
  Keysight or Synopsys in every listing. A short video is optional.

**Done when** a Windows account with CODE V and no Python installs
codev-mcp from the plugin marketplace and from the `.mcpb`, runs a design
review with no terminal step, and the Registry listing is live.

## Phase 4: safe and trustworthy

What Keysight and a consulting client will judge the project on. Order:

- [x] Close the command-injection paths in tools that are not on the ask
  list: `plot` settings, the `glass` argument of `set_surface` and
  `insert_surface`, and the `open_lens` path (#20, in 0.3.0).
- [x] Turn the manual and glass tools off by default, with a setting that
  turns them on and a README note on EULA §4.4 (#21, in 0.3.0).
- [ ] The clean-install trial (#14, Phase 3's done test), now on 0.5.0.
- Trustworthy releases:
  - [x] A lockfile, with the locked versions installed by every channel
    (#22, in 0.4.0).
  - [x] A CHANGELOG that is also each release's notes, and a support
    statement in the README: the two latest CODE V releases, Windows 10
    and 11 (#24).
  - [ ] A signed `.mcpb` (#23; needs a code-signing certificate).
  - [ ] A release checklist that requires the live suite to pass on both
    CODE V releases; this closes Phase 1's second-version item (#25).
- [x] Reliability, in 0.4.0: per-call deadlines with recovery from a hung
  session (#26), `isError` on failed calls (#27), and local rotating logs
  with `export_support_bundle`, which the user sends by hand. No telemetry
  (#28).
- [x] DCO sign-off enforced in CI (#29).
- [x] GitHub issues for the Phase 2 trial's still-open points (7, 9 to 15):
  #30 to #37.

**Done when** a signed release made by the checklist has passed the live
suite on both CODE V versions, and no tool outside the ask list can run an
arbitrary CODE V command.

## Phase 5: capability for lens designers

Claude already has CODE V for the calculations. What it can add is keeping
track of the requirements, catching what was missed and doing the repetitive
comparisons. The first two items do that on every project; the next three
widen the range of lenses. In this order, one at a time:

- [x] **Spec sheet.** Record a lens's requirements once (first-order data,
  image quality per field, distortion, packaging), check any version of the
  lens against them with pass or fail and the margin, and compare snapshots.
- [x] **Manufacturability check.** Edge and centre thickness, sag at the clear
  aperture, margins above the limits, diameter growth against a snapshot
  (#31); glass availability in tiers that compare across catalogues (#33);
  one glass swapped on several surfaces in one call (#36).
- [x] **Aspheres, conics, decenters and tilts**: typed edits with read-back,
  and as variables in `set_variables` and `optimize`.
- [x] **MTF through focus and in object space** (#16), and reversing a system
  with its aperture kept (#17).
- [x] **Zoom and multi-configuration editing**: positions, a value per position,
  and optimization with a target, weight and variables for each.
- [x] **Global search**, run unattended, with the candidates ranked by their
  as-built performance as well as the nominal one.
- [x] **Handoff to manufacturing**: test-plate fitting, vendor catalog lenses
  (#15), and a report with the prescription, tolerances and yield.
- [ ] **A pilot** with three to five designers on their own lenses, noting
  where they fall back to `run_command` or give up. The guide,
  tasks and feedback form are in [docs/pilot.md](docs/pilot.md). Their notes
  reorder what comes next.

Tools that read the data CODE V ships, such as its vendor catalogs, stay off
until the user turns them on, like the manual and glass tools.

**Done when** a designer in the pilot takes one of their own lenses from its
requirements to a toleranced design with a passing spec sheet, using
`run_command` at most once.

## Alongside, last: Keysight

A side item: it holds nothing else up, and starts once the pilot has results
to show.

- A short, fixed-fee legal review of EULA §4.2, §4.4 and §5.2 and the name,
  used to draft the questions to Keysight.
- Before writing to Keysight, decide what happens if they refuse, rule
  against §4.4 or do not reply. These rules are recorded in
  [ADR 0004](docs/adr/0004-open-source-toward-keysight.md).
- Get Keysight's position on its EULA (May 2025, doc 5991-3402): written
  consent under section 5.2, which bars integrating or combining the
  Software with third-party software without it; and whether section 4.4,
  which bars using the Software (defined to include its documentation and
  data) as prompt-based input to a generative AI program, covers
  `search_manual`, `read_manual_page` and the glass lookups. Ask about the
  name "codev-mcp" at the same time.
- Approach Keysight with demo results, the safety design (read-back,
  snapshots, ask rules, licence handling) and early users: adoption,
  co-maintenance, sponsorship, or a reference for their own connector.
- With Keysight involved, submit the plugin to Anthropic's directory (which
  no longer accepts `.mcpb` extensions), with a test licence for reviewers:
  its policy expects reviewers to test every tool.
- Ask whether a licensed machine may run the live suite unattended in CI.
- Parked until Keysight answers: a paid product, LightTools, renaming.

## Risks

- Keysight's EULA: sections 5.2 (integration with third-party software) and
  4.4 (prompt input to generative AI) read literally against this project.
  The largest unknown, and building first raises what a refusal would cost
  (ADR 0005). A site's separate signed agreement, or an older
  Synopsys-era contract, may override it.
- Most testing needs a CODE V licence, so CI covers only the unit layer.
- Windows-only, single maintainer.
