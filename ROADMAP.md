# Roadmap

The long-term goal is for this to become an official Claude connector for
CODE V. Two facts shape the plan:

- **"Official" needs Synopsys.** CODE V is a Synopsys trademark, and an
  official connector would normally be published or endorsed by the vendor.
  Reviewers also cannot test it without a CODE V licence. The realistic path
  is a project good enough that Synopsys wants to adopt or sponsor it.
- **It ships as a local extension, not a remote connector.** The server drives
  CODE V over COM on the user's Windows machine, so it is distributed as a
  Claude Desktop Extension (`.mcpb`), a Claude Code plugin, and a listing in
  the MCP Registry, rather than as a remote connector in claude.ai.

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
- [ ] Publish to PyPI (trusted publishing from a release tag).
- [x] `codev-mcp-doctor`: checks install, COM registration, AppData
      redirection, data folder, reference data, leftover processes, and
      optionally the licence (`--engine`).
- [x] Contribution sign-off (DCO), so a later handover stays simple.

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
- Aspheres and zoom.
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

Installable by Claude users without Python setup.

- Read the current requirements for the Desktop Extension directory, the
  Claude Code plugin marketplace and the MCP Registry.
- Desktop Extension: Windows-only, with settings for the CODE V path and idle
  timeout.
- Claude Code plugin: server, skills and ask rules together.
- MCP Registry listing, a documentation page, demos and a short video.
- A security and privacy write-up: what the agent can change, what is asked
  first, and that nothing leaves the machine except what Claude sees.
- A name that does not claim to be official ("codev-mcp, for CODE V").

## Phase 4: toward official status

- Confirm that CODE V's licence terms allow third-party automation over COM.
- Approach Synopsys with demo results, the safety design (read-back,
  snapshots, ask rules, licence handling) and early users: adoption,
  co-maintenance, sponsorship, or a reference for their own connector.
- With Synopsys involved, submit to Anthropic's extension directory, with a
  test licence for reviewers.
- Support channel, a table of supported CODE V versions, a release cadence.

## Risks

- Synopsys's terms on automation and third-party tools: the largest unknown.
- Most testing needs a CODE V licence, so CI covers only the unit layer.
- Windows-only, single maintainer.
