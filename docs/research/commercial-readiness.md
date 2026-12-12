# Commercial readiness: known issues and gaps

Researched 2026-12-12 at release 0.2.1 (commit `039a67c`). Sources are the repository, its GitHub issues, and external primary sources. Each claim cites the source that owns it. Repository citations are `path:line` at that commit.

Labels used below:

- **[fact]**: stated by the cited source, or read directly from the code.
- **[judgment]**: this report's assessment, including every severity and priority.
- **[unverified]**: follows from reading the code but was not run against a live CODE V.

This builds on [phase3-distribution.md](phase3-distribution.md) (2026-12-05) and does not repeat it. Where that note already settles a distribution fact, this report cites it.

External sources read on 2026-12-12:

| Source | What it settles | Status |
| - | - | - |
| [MCP specification 2025-11-25, Tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) | Server and client security duties, `isError`, annotations | Read |
| [Keysight Software EULA, doc 5991-3402, published 2025-05-01](https://www.keysight.com/us/en/assets/ndx/9018-08224/exhibits/9018-08224.pdf) (linked from [keysight.com/find/sweula](https://www.keysight.com/find/sweula)) | Licence terms for CODE V under Keysight | Read (PDF text extracted) |
| [Keysight press release, 2025-10-17](https://www.keysight.com/us/en/about/newsroom/news-releases/2025/1017_pr25-083-keysight-completes-acquisition-of-synopsys-optical-solutions-group-and-ansys-powerartist.html) | Keysight owns CODE V | Found by search. The repo's earlier note cites the [Business Wire copy](https://www.businesswire.com/news/home/20251017434407/en/) |
| [Keysight blog: CODE V 2026, AI-driven starting points](https://www.keysight.com/blogs/en/tech/sim-des/code-v-faster-optical-design-ai-driven-starting-points) | Current CODE V capability names | Read |
| [Keysight CODE V product page](https://www.keysight.com/us/en/products/design-engineering-software/optical-design-engineering/optical-design-software-code-v.html), [CODE V brochure PDF](https://www.keysight.com/us/en/assets/3125-1222/brochures/CODE-V-Optical-Design-Software.pdf), [Keysight trademarks page](https://www.keysight.com/us/en/lib/resources/miscellaneous/trademarks.html) | Full capability list; trademark rules | **Could not be read**: timeouts and HTTP 504. Not cited for any claim |
| [MCP Registry API](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.br24563/codev-mcp) | Listing status | Read. 0.2.1 is `active` and `isLatest`, with the `pypi` package and the `.mcpb` |

---

## Summary

1. **The ask-first safety design can be bypassed.** [fact / unverified]
   - The five ask-listed tools are `run_command`, `start_long_command`, `save_lens`, `restore_snapshot` and `delete_snapshot` (`src/codev_mcp/server.py:98`).
   - At least three tools that are *not* on that list put caller text unescaped into CODE V command lines: `plot(settings)`, `set_surface(glass)` / `insert_surface(glass)`, and `open_lens(path)`.
   - CODE V's `Command` accepts several commands joined by `;` (`server.py:36`, `server.py:249`). So these tools can probably run any CODE V command without a prompt.
   - SECURITY.md says CODE V commands "can read and write files and run macros" (`SECURITY.md:17`).
   - `optimize` and the tolerance tools already validate their text (`optimize.py:3`, `optimize.py:19-20`, `toldata.py:33-37`), so the fix pattern exists.
2. **The legal blocker is unchanged and slightly wider than recorded.** [fact]
   - The Keysight EULA bars integrating or combining CODE V with third-party software without written consent (§5.2), and using the Software, which is defined to include documentation and data (§2), as "prompt-based input into any Generative AI Program" (§4.4).
   - §4.4 also bars distributing an application whose principal purpose is to "perform the same or similar functions as the Software". The repo's earlier note did not record that sentence.
   - No commercial step should come before Keysight's written position. [judgment]
3. **No monetization exists.**
   - The project is Apache-2.0 (`LICENSE`, `pyproject.toml:11`). It has no licence keys, tiers, trial or telemetry (`README.md:332`, and a code search found no such code). [fact]
   - There is one author. The CONTRIBUTING DCO rule ("Every commit must carry a `Signed-off-by` line", `CONTRIBUTING.md:176`) is met by 0 of the 30 commits (`git log`). [fact]
4. **Distribution works but is not product-grade.**
   - The `.mcpb` is unsigned (`release.yml:44-52` has no signing step).
   - Dependencies are open ranges with no lockfile (`pyproject.toml:25-30`; there is no `uv.lock` in `git ls-files`).
   - There is no CHANGELOG, and release notes are a fixed template (`release.yml:90-96`).
   - Desktop extensions do not auto-update (`README.md:58`).
   - The end-to-end clean-install trial ([#14](https://github.com/br24563/CodeV-mcp/issues/14)) has not been run. [fact]
5. **Reliability is good for a 0.x release but has holes.** [fact / judgment]
   - Licence-seat handling has been hardened repeatedly: idle release, failed-start cleanup, and an orphan ledger.
   - A hung CODE V call blocks the server with no timeout (`engine.py:225`).
   - Tool failures are reported with `isError: false` (`tests/test_envelope.py:23`). The MCP spec says tool execution errors use `isError: true`.
   - There is no logging at all.
6. **Feature coverage fits the main imaging workflow.** It has no typed tools for aspheres or conics, zoom editing, decenters or tilts, edge thickness, catalog lenses, or CODE V's expert features (Global Synthesis, Glass Expert, Asphere Expert, AI Start Expert). [fact]
7. **Tests:**
   - CI runs 194 unit tests against a fake CODE V on Windows with Python 3.11 to 3.13. All passed locally on 2026-12-12.
   - Behaviour against real CODE V is checked only by 16 manual scripts that need a licence.
   - Only CODE V 2025.03 has passed the live suite. 2026.01 was checked statically (`ROADMAP.md:31-37`). [fact]

---

## 1. Current issues

### 1.1 Open GitHub issues

| # | Title | Kind | Severity [judgment] | Summary |
| - | - | - | - | - |
| [#1](https://github.com/br24563/CodeV-mcp/issues/1) | Phase 3: distribution | infra (tracking) | Medium | Tracks ROADMAP Phase 3. Done when a Windows account with no Python installs from the plugin and the `.mcpb`, runs a design review with no terminal step, and the Registry listing is live. Only #14 remains. |
| [#14](https://github.com/br24563/CodeV-mcp/issues/14) | Clean-install trial on a fresh Windows account | infra / verification (`ready-for-human`) | **High** | This is the only end-to-end check of several things marked "not yet checked" in closed issues: the plugin's Ask hook firing in a live session ([#8](https://github.com/br24563/CodeV-mcp/issues/8)), a real plugin install ([#7](https://github.com/br24563/CodeV-mcp/issues/7)), and `diagnose` inside Claude Desktop ([#5](https://github.com/br24563/CodeV-mcp/issues/5)). |
| [#15](https://github.com/br24563/CodeV-mcp/issues/15) | Add a tool to look up and insert vendor catalog lenses | feature (`needs-triage`) | Medium | No tool covers off-the-shelf catalog lenses. The reporter had to grep `eocat.dat` from a shell. Proposes `lookup_catalog_lens`, `search_catalog_lens` and `insert_catalog_lens` (with `reversed`, and keeping catalog `cir` apertures). The comment shows that hand-entered stock lenses are drawn at beam size, so layouts look wrong. |
| [#16](https://github.com/br24563/CodeV-mcp/issues/16) | get_mtf: accept object-space frequencies for finite-conjugate systems | feature (`needs-triage`) | Medium | `get_mtf` takes image-space cycles/mm only (`server.py:595`). Converting object-space specs by magnification by hand is easy to get wrong. It also asks for through-focus and object-shift MTF. Wrong conversions give silently wrong pass/fail answers, which is why this is a correctness risk. [judgment] |

None of the open issues is a bug report. Every one of them was filed by the owner (`gh issue list`).

### 1.2 Known problems that are not in the tracker

The Phase 2 trial ranked 15 friction points. Points 1 to 6 and 8 were fixed. These are recorded as **still open** (`demos/phase2-trial.md:343`), and no GitHub issue tracks them:

| Trial # | Problem | Kind | Severity [judgment] | Source |
| - | - | - | - | - |
| 7 | Monte Carlo's nominal and focus differ from TOR's and the session's (on-axis MTF 0.440 vs 0.476). No tool freezes current semi-diameters as user apertures before a Monte Carlo run. | bug / feature | Medium. It undermines trust in yield numbers | `demos/phase2-trial.md:292` |
| 9 | No edge thickness anywhere. `(ETY S1..2)` returned "Invalid data". | feature | Medium. It is a manufacturability check every review needs | `demos/phase2-trial.md:294` |
| 10 | Glass names read back without their catalog (`F15`, not `F15_SCHOTT`). | bug | Low to Medium | `demos/phase2-trial.md:295` |
| 11 | Availability codes cannot be compared across catalogs. | feature | Low | `demos/phase2-trial.md:296` |
| 12 | The same lens warnings repeat on every restore, inverse TOR and Monte Carlo run, burying real ones. | bug | Medium. It trains agents to ignore warnings | `demos/phase2-trial.md:297` |
| 13 | `strehl_psf` is returned unflagged when the PSF grid is overfilled. | bug | Medium. A plain value is wrong | `demos/phase2-trial.md:298` |
| 14 | A glass swap takes one `set_surface` per surface. | feature | Low | `demos/phase2-trial.md:299` |
| 15 | Polychromatic wavefront reports `wavelength_nm: 546.09`, which is not a system wavelength. The reason is not explained. | docs / bug | Low | `demos/phase2-trial.md:300` |

This report's own findings, detailed in Section 2, that also have no issue:

- command injection through tools that are not ask-listed (2.5);
- `isError` is never set (2.4);
- no per-call timeout (2.4);
- no logging (2.7);
- no CHANGELOG (2.3);
- the DCO is not followed (2.1);
- no supported-version statement (2.3).

### 1.3 Closed issues and history: recurring problem areas

- **Licence-seat lifecycle.** This is the most revisited area. [fact]
  - Commit `4423b6d` added idle release and restore.
  - Commit `0063360` stopped failed starts from leaking processes.
  - [#10](https://github.com/br24563/CodeV-mcp/issues/10) measured the seat release when a server is killed. An instant kill leaks the seat, so commit `f3720d0` added the orphan ledger (`orphans.py:1-16`, `ROADMAP.md:119-124`).
  - [#10](https://github.com/br24563/CodeV-mcp/issues/10) was closed with no comment; the result is recorded only in the ROADMAP.
- **The Windows MSIX AppData redirect inside Claude Desktop.**
  - It came up in [#4](https://github.com/br24563/CodeV-mcp/issues/4) and commit `02203c9` ("data location").
  - It is still a standing warning (`README.md:186-190`). CODE V fails to start, or snapshots vanish, if the data folder is under AppData.
- **Trust in results.**
  - Warnings arrived one call late and constraints were judged "not met" at 2e-5 relative error (`demos/phase2-trial.md:286-289`). Both were fixed.
  - The envelope was made uniform (commit `d1457b4`).
  - The pattern [judgment]: CODE V accepts commands silently or with a warning, and every typed tool has had to add read-back to be trustworthy. New tools will keep needing the same work.
- **Verification debt.** Three closed issues ([#5](https://github.com/br24563/CodeV-mcp/issues/5), [#7](https://github.com/br24563/CodeV-mcp/issues/7), [#8](https://github.com/br24563/CodeV-mcp/issues/8)) defer their live check to #14. [fact]

---

## 2. Gaps against commercial viability

### 2.1 Licensing and ownership of this project

- **Licence.**
  - The project is Apache-2.0, with a NOTICE disclaiming any affiliation (`LICENSE`, `NOTICE:1-14`, `pyproject.toml:11-12`). [fact]
  - Apache-2.0 lets anyone, Keysight or a competitor included, fork, sell or host the code. A paid product would need something the licence does not cover: proprietary add-ons, support, a hosted service (EULA §4.5 rules that out, see 2.2), or a relicence. [judgment]
- **Provenance.**
  - All 30 commits are by one author, and 0 carry `Signed-off-by` (`git shortlog`, `git log`). CONTRIBUTING requires it (`CONTRIBUTING.md:174-186`). No CI job enforces it (`.github/workflows/ci.yml`). [fact]
  - Every commit carries a `Co-Authored-By: Claude …` trailer (`git log`). [fact]
  - What that means for copyright ownership of AI-assisted code, and therefore for any later relicence or sale, is a question for counsel. [judgment]
  - The DCO certifies the right to submit under Apache-2.0. It is not a copyright assignment, so a later move to a proprietary or dual licence would need every contributor's consent or a CLA. Today that is one person. [judgment]

### 2.2 Legal and IP risk of wrapping CODE V

- **Owner.**
  - Keysight completed its purchase of Synopsys's Optical Solutions Group, including CODE V, on 2025-10-17 ([press release](https://www.keysight.com/us/en/about/newsroom/news-releases/2025/1017_pr25-083-keysight-completes-acquisition-of-synopsys-optical-solutions-group-and-ansys-powerartist.html)). [fact]
  - The project's development install is CODE V 2025.03 (`C:\CODEV202503`, quoted in [#15](https://github.com/br24563/CodeV-mcp/issues/15)), a Synopsys-era release. Which terms govern a given customer depends on their contract (EULA §20, below). [fact / judgment]
- **EULA 5991-3402, published 2025-05-01** ([PDF](https://www.keysight.com/us/en/assets/ndx/9018-08224/exhibits/9018-08224.pdf)). The text below is quoted from the PDF and read literally. It is not legal advice.
  - §2 defines "Software" to include its related documentation (online and electronic included), data and licence files.
  - §4.4 bars use "as training input or prompt-based input into any Generative AI Program", and allows training on the Software's *output*. Exposure:
    - `search_manual`, `read_manual_page`, `lookup_glass` and `search_glass` return documentation and data to Claude (`server.py:712-758`, `SECURITY.md:89`). [fact]
    - Whether CODE V listings, which are output, are safe is unclear. [judgment]
  - **§4.4 also bars** developing products, or distributing an application, whose principal purpose (as Keysight reasonably determines) is to compete with the Software, to perform "the same or similar functions", or to replace one of its components.
    - codev-mcp drives CODE V and does not replace it. [judgment]
    - Features that duplicate CODE V functions, such as a glass or catalog database independent of CODE V, could come closer. [judgment]
    - This sentence is not in `docs/research/phase3-distribution.md:270-275`. [fact]
  - §4.2 bars "create derivative works". Whether the locally built SQLite index of the manual (`build_data.py`; README "indexes your CODE V help", `README.md:149`) counts is an open legal question. [judgment]
  - §4.5 bars providing access "via a web or network application" and time-sharing. A hosted or remote connector is out. [fact; already in `ROADMAP.md:12-15`]
  - §4.6 bars letting third parties access or use the Software, beyond the customer's own employees, agents and contractors. Anthropic directory reviewers cannot use a customer's seat. [fact; already in `ROADMAP.md:9-11`]
  - §5.2 bars integrating "or otherwise combin[ing]" the Software with any third-party software without Keysight's prior written consent. CODE V ships its own COM API, so how far this reaches is unclear. It reads directly against the project. [fact / judgment; `ROADMAP.md:157-160`]
  - §20 says a separate written, executed agreement with Keysight takes precedence, and supplemental terms in the documentation may grant more rights. [fact]
- **Who is exposed.** The EULA binds the *licensee*: each customer and the owner's own licence, not the Apache code itself. [judgment]
  - Selling codev-mcp would mean selling something whose normal use may breach the buyer's licence.
  - The owner's own development and testing with Claude on a licensed install falls under the same §4.4 and §5.2. See Open questions.
- **Trademark.**
  - The product name is "codev-mcp for CODE V", marked unofficial everywhere (`README.md:1`, `README.md:17-19`, `.claude-plugin/plugin.json:3-5`, `server.json:4-5`). [fact]
  - Keysight's trademarks page could not be read (timeout), so no Keysight rule on third-party use of "CODE V" is cited here. The registrant of the mark was not confirmed (`phase3-distribution.md:263`, `phase3-distribution.md:276`). [fact]
  - The GitHub repository description, "MCP server that lets a coding agent drive CODE V through its COM API" (`gh repo view`), does not say "unofficial", unlike every other listing. [fact]
  - The directory holds names that could be confused with a well-known brand for a reviewer (`phase3-distribution.md:28`). [fact]

### 2.3 Installation and distribution

What exists [fact]:

- Three channels: PyPI with the MCP Registry, the Claude Code plugin with this repo as its marketplace, and a `.mcpb` on GitHub Releases (`README.md:34-117`).
- One `v*` tag publishes all three, with versions checked in lockstep (`CONTRIBUTING.md:111-130`, `tests/test_versions.py`).
- PyPI uses trusted publishing behind a reviewer gate (`release.yml:62-73`).
- The Registry lists 0.2.1 with both packages (Registry API, read 2026-12-12).

Gaps:

| Gap | Evidence | Why it matters [judgment] |
| - | - | - |
| `.mcpb` not signed | No `mcpb sign` step in `release.yml:44-52`. The `mcpb sign` CLI exists, and its effect in Claude Desktop is undocumented (`phase3-distribution.md:97-101`, `phase3-distribution.md:261`) | Enterprise IT, and later any directory, will expect signed artefacts |
| Install not reproducible | `mcp>=2.3,<3`, `pillow>=10`, `pywin32>=306` (`pyproject.toml:25-30`); no lockfile. The plugin and `.mcpb` pin only `codev-mcp==X` (`plugin.json:40`, `CONTRIBUTING.md:104-105`) | A future `mcp` 2.x or Pillow release changes every user's environment for already-released versions. The directory's own pattern is `uv run --locked` (`phase3-distribution.md:168`, `phase3-distribution.md:175`) |
| Network needed to install | `uvx` fetches from PyPI; the plugin declares `pypi.org` and `files.pythonhosted.org` (`plugin.json:12-14`). Desktop fetches Python itself (`README.md:51-52`) | No offline or air-gapped install path. Optical-design sites with restricted networks are a plausible segment; see Open questions |
| No auto-update | Extensions do not update (`README.md:58`). Third-party marketplace auto-update is off by default (`phase3-distribution.md:188`) | Security fixes, such as the one in 2.5, reach users only by hand |
| Directory route blocked | MCPB submissions are closed (`phase3-distribution.md:17`). Plugin review needs a test account, and nothing provides one for licensed third-party software (`phase3-distribution.md:111`, `phase3-distribution.md:252`) | Discoverability inside Claude depends on Keysight (ROADMAP Phase 4) |
| Desktop chat reachable only by `.mcpb` | Chat ignores a plugin's MCP servers (`phase3-distribution.md:18`) | Two artefacts to maintain |
| Registry is a preview | "breaking changes or data resets may occur" (`phase3-distribution.md:222`). `server.json` has no platform field (`phase3-distribution.md:26`) | A listing cannot say "Windows only" in a machine-readable way |
| No supported-version statement | README says "Windows" and "CODE V installed" only (`README.md:27-32`). Live tests cover CODE V 2025.03; 2026.01 passed static checks only (`ROADMAP.md:31-37`). CI tests Python 3.11 to 3.13 (`ci.yml:18`). No Windows version is named anywhere (repo search) | Buyers need a support matrix; ROADMAP defers it to Phase 4 (`ROADMAP.md:153`) |
| No CHANGELOG | None in `git ls-files`. Release notes are the same template every time (`release.yml:90-96`) | Users cannot see what changed or what was fixed |
| No enterprise installer | Only uv, `uvx` and `.mcpb` (`README.md:34-117`) | No MSI or Intune or SCCM path, and no central policy file |

### 2.4 Reliability

Strengths [fact]:

- All COM calls run on one worker thread (`engine.py:1-14`, `engine.py:132-134`).
- A start is probed for a silent licence failure (`engine.py:331-341`), and a failed start ends the processes it created (`engine.py:368-388`).
- An idle stop snapshots first and keeps the seat if the snapshot fails (`engine.py:244-281`). The next call restores the lens and says so (`engine.py:351-366`).
- An orphan ledger lets the next server end CODE V instances a dead server left (`orphans.py`, `server.py:1031`).
- Typed edits are read back, all or nothing for tolerances (`README.md:200-224`). Restores are verified against a fingerprint (`snapshots.py:1-11`).

Gaps:

- **No overall timeout on a tool call.**
  - `_run` waits on the worker with `.result()` and no timeout (`engine.py:225`). [fact]
  - `CommandTimeout` is set only when `run_command` passes `timeout_s` (`engine.py:511-512`), and then stays on the COM object for later calls. [fact]
  - A CODE V that hangs, for example on a modal dialog or a lost licence server, would block every later tool call, because they queue on the one thread. The only way out is to restart the client. [judgment / unverified]
  - The MCP spec says clients "SHOULD … Implement timeouts for tool calls" ([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). A client timeout would leave the server's worker still stuck. [judgment]
- **Failures are not marked `isError`.**
  - Tools return `ok: false` inside a successful MCP result. The envelope test asserts `not r.is_error` for every call, including the failure cases (`tests/test_envelope.py:23`, `tests/test_envelope.py:73`, `tests/test_envelope.py:105`, `tests/test_envelope.py:108`). [fact]
  - The spec says tool execution errors are "Reported in tool results with `isError: true`" ([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). Clients and audit logs that key on `isError` will show failed CODE V calls as successes. [judgment]
- **Orphan reaping happens only when a server starts.** A seat leaked by a crash stays held until the user next starts codev-mcp; `diagnose` reports it in the meantime (`SECURITY.md:73-78`). [fact]
- **Process matching by "new `cvgui.exe` since I started".**
  - Both the failed-start cleanup and the ledger record any `cvgui.exe` that appeared during the start (`engine.py:310`, `engine.py:347`, `engine.py:387-388`). The code notes the race (`engine.py:371-374`). [fact]
  - Two servers starting CODE V at the same moment could record each other's process. If one then dies, the next server could end the live one. The window is short. [judgment / unverified]
- **Seat use.**
  - Each background session holds a seat until `stop_session`, a disconnect, or 20 idle minutes (`SECURITY.md:60-66`). A single-seat user cannot have the GUI open and use a background session (`README.md:226-228`). [fact]
  - Each client runs its own server, so two Claude windows can take two seats (`orphans.py:14-15`). [fact / judgment]
  - Floating-licence customers will ask how agents count against seats. [judgment]
- **Concurrency.** Everything is serialized through one COM thread (`engine.py:132-134`). A long `optimize` or `monte_carlo` blocks other CODE V tools for up to its `wait_s` (180 to 300 s; `server.py:788`, `server.py:923`, `server.py:953`). This is fine for one agent. It should be documented. [fact / judgment]
- **Unpinned dependencies** are also a reliability risk (2.3).

### 2.5 Security

The MCP spec says servers "MUST … Validate all tool inputs" and "Sanitize tool outputs" ([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)).

**Arbitrary CODE V commands outside the ask list.** [fact from code; unverified live]

| Tool | Not ask-listed (`server.py:98`) | How caller text reaches `Command` |
| - | - | - |
| `plot` | annotated non-destructive (`server.py:606`) | `extra = f"; {settings…}"` is appended to the plot command (`plots.py:81`), and the docstring invites options (`server.py:622-623`) |
| `set_surface`, `insert_surface` | yes | `ops.cmd(f"GLA {n} {name}")` with the glass string unvalidated (`edits.py:215-217`). The read-back runs *after* the command |
| `open_lens` | yes (annotated destructive) | A path with `:` that is not absolute is sent unquoted (`res {target}`). Any other path is wrapped in quotes that are not escaped (`server.py:274-275`) |
| `evaluate` | yes, annotated read-only | Passed straight to `EvaluateExpression` (`engine.py:521`). Whether a CODE V expression can have side effects is not established here [unverified] |

- By contrast, snapshot labels, optimization quantities and qualifiers, and tolerance types and qualifiers are validated with regexes (`snapshots.py:29`, `optimize.py:19-20`, `toldata.py:33-37`). [fact]
- So the Ask hook (`hooks/hooks.json`) and the `.claude/settings.json` ask rules do not guarantee that arbitrary commands are confirmed, contrary to the framing in `SECURITY.md:31-42` and `README.md:85-87`. [judgment]

Other security points:

- **Claude Desktop asks only once.** Desktop asks before a tool's first use, remembers the answer, and ignores `requiresUserInteraction`. After the first approval, `run_command` runs without asking (`docs/adr/0002-desktop-extension-outside-the-directory.md:7`, `SECURITY.md:49-54`). [fact]
- **File-system reach.**
  - `save_lens` writes anywhere the user can write (`SECURITY.md:18`). `open_lens` and `build_reference_data(codev_dir)` read any path (`server.py:267-278`, `server.py:677`). [fact]
  - There is no allow-list or root folder setting. [fact]
  - Through `run_command`, and the paths above, CODE V "can do anything CODE V can do on your account" (`SECURITY.md:17`). [fact]
  - There is no sandbox. The server runs as the user, and CODE V is started by COM outside the client's process tree (`orphans.py:3-5`). [fact]
- **Prompt-injection surfaces.**
  - Text from outside sources reaches the model unfiltered: CODE V listings up to 20,000 characters (`engine.py:30`, `engine.py:90-94`), lens titles (`server.py:297`), manual pages (`server.py:724-727`), and lens files the user opens.
  - Together with the gap above, a lens file or listing carrying instructions could steer the agent to run commands that are never confirmed. [judgment]
  - There is no output marking or sanitizing. [fact]
- **Annotations are advisory.** The spec says clients "MUST consider tool annotations to be untrusted unless they come from trusted servers" ([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). The `read_only_hint` on `evaluate` is therefore not a control. [fact / judgment]
- **Supply chain.** Trusted publishing and reviewer-gated PyPI releases are good (`release.yml:62-73`), and the Registry publisher is verified with cosign ([#6](https://github.com/br24563/CodeV-mcp/issues/6)). The weak points are the unsigned `.mcpb` and unlocked dependencies (2.3). [fact]
- **Disclosure process.** Private vulnerability reporting is enabled, with a one-week reply target and best-effort fixes from a single maintainer (`SECURITY.md:97-102`, [#12](https://github.com/br24563/CodeV-mcp/issues/12)). [fact]

### 2.6 Tests and CI

| Layer | Runs without a CODE V licence? | Evidence |
| - | - | - |
| 194 unit tests against `tests/fake_codev.py`, on Windows, Python 3.11 to 3.13, every push | Yes | `ci.yml:11-29`; local run 2026-12-12: `194 passed` |
| Package build and `twine check` | Yes | `ci.yml:31-42` |
| `.mcpb` manifest checked against a pinned MCPB schema, at release only | Yes | `release.yml:44-52`, `tests/test_mcpb.py` |
| Skills name real tools, arguments and fields | Yes | `tests/test_skills.py`, commit `5e2afef` |
| `reference_test`, `version_check` | Yes (they need an install, not a seat) | `CONTRIBUTING.md:76-93` |
| 14 other live scripts (edits, analyses, plots, snapshots, optimize, tolerance, Monte Carlo, attach, idle, disconnect, coverage across 160 sample lenses, MCP client) | **No**: each takes a seat; run by hand | `CONTRIBUTING.md:74-97` |

Gaps [fact unless marked]:

- **No coverage measurement.** `coverage` is not installed and CI does not measure it.
- **Some modules have no direct unit tests.** No test file references `snapshots`. `edits`, `analyses` and `plots` are covered only by parser or envelope tests (a search of `tests/*.py`).
  - The fake checks the envelope's *shape*, not CODE V's behaviour (`tests/test_envelope.py:1-5`). [judgment]
- **No lint, type-check or security scan in CI** (`ci.yml`).
- **No test for the injection cases in 2.5.**
- **No automated live testing.** There is no self-hosted runner with a licence, and CODE V 2026 has never passed the live suite (`ROADMAP.md:36-37`, `ROADMAP.md:161`).
- **No DCO check** (2.1).

### 2.7 Observability, telemetry and support

- **No logging.**
  - The package does not use the `logging` module, and prints only in its two CLIs (`build_data.py:362-364`, `doctor.py:273-320`; repository search). [fact]
  - No log file is written, and the server records nothing about tool calls, COM errors or seat events beyond what it returns to the agent. [fact]
  - The MCP spec asks *clients* to "Log tool usage for audit purposes" ([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)). An enterprise buyer will also want a server-side, local audit trail. [judgment]
- **No telemetry, by design** (`README.md:330-336`, `SECURITY.md:27-29`). [fact]
  - This is a strength for privacy-sensitive customers. [judgment]
  - It also means no crash reports and no usage numbers for a business case. [judgment]
- **Support diagnostics.**
  - `diagnose` and `codev-mcp-doctor --json` cover Python, packages, COM registration and stale installs, folders and AppData redirection, reference data, leftover processes and settings (`server.py:691-709`, `doctor.py:40-269`). [fact]
  - Users are told to open an issue with its output (`README.md:327-328`). [fact]
  - There are no issue templates (`.github/` holds only workflows; `git ls-files`), and no support channel or SLA (`ROADMAP.md:153`, `SECURITY.md:101-102`). [fact]

### 2.8 Documentation and onboarding

Strengths [fact]:

- The README is organised around the channels, settings, safety, the tool list and troubleshooting (`README.md`).
- SECURITY.md, CONTRIBUTING.md, a glossary, three ADRs and two trial write-ups exist (`demos/`).

Gaps:

- No CHANGELOG and no support matrix (2.3).
- No per-tool reference beyond the one-line table (`README.md:267-299`). The schemas live in docstrings only. [fact]
- Onboarding has manual steps:
  - installing uv for the plugin (`README.md:62-67`);
  - building the reference data, which takes "a few minutes" (`README.md:147-153`);
  - keeping the data folder out of AppData (`README.md:186-190`).
  - [fact]
- SECURITY.md overstates the ask list as the boundary for arbitrary commands (2.5). [judgment]
- There is no material written for optical engineers, such as a quick start for designers, limits of the typed tools, or when to fall back to `run_command`. The trials partly serve that purpose. [judgment]

### 2.9 Feature coverage

What the tools cover (`README.md:267-299`) [fact]:

- session control;
- first-order data and the surface table;
- radius, thickness, glass and clear-aperture edits;
- fields, wavelengths and aperture;
- variables, typed optimization (AUT);
- RMS spot, wavefront and Strehl, field curves and distortion, MTF;
- six plot kinds;
- tolerances and compensators, TOR sensitivity and inverse modes, Monte Carlo yield;
- manual search, glass lookup and search;
- `run_command` for everything else.

Compared with capabilities named by Keysight and with gaps the project records:

| Capability | Status in codev-mcp | Source |
| - | - | - |
| Aspheres, including Q-type, and conics | No typed edit; `set_surface` takes radius, thickness, glass and clear aperture only (`server.py:432-449`). "Aspheres and zoom" is unchecked in Phase 2 | `ROADMAP.md:64`; Keysight names "Asphere Expert" ([blog](https://www.keysight.com/blogs/en/tech/sim-des/code-v-faster-optical-design-ai-driven-starting-points)) |
| Zoom and multi-configuration editing | Analyses take `zoom`, but nothing edits zoom data | `server.py:540-600`, `ROADMAP.md:64` |
| Decenters and tilts | Not in any edit tool (`server.py:425-497`). Tolerances cover them | `server.py:841-844` |
| Global Synthesis, Glass Expert, AI Start Expert | None | Keysight [blog](https://www.keysight.com/blogs/en/tech/sim-des/code-v-faster-optical-design-ai-driven-starting-points) names Global Synthesis, Glass Expert and the 2026 AI Start Expert |
| Ghost analysis, wave-aberration macros, LPD export, LightTools and ImSym links | None typed; reachable only through `run_command` | Same blog |
| Edge thickness and manufacturability check | None | `demos/phase2-trial.md:294` |
| Catalog (stock) lenses | None | [#15](https://github.com/br24563/CodeV-mcp/issues/15) |
| Object-space and through-focus MTF | None | [#16](https://github.com/br24563/CodeV-mcp/issues/16) |
| Encircled energy as an analysis | Only as a Monte Carlo metric | `server.py:947` |
| Macro (`.seq`) authoring and running | Only through `run_command` | `server.py:245-252` |

- The fuller capability list on Keysight's product page and brochure could not be fetched, so this table is limited to the blog and the repo. Polarization, beam propagation (BSP), environmental and thermal analysis, illumination, and CAD or lens-drawing export are likely gaps too. They are not confirmed from a primary source here. [judgment / unverified]
- **Platform.** COM only, so Windows only. The engine refuses to import elsewhere (`engine.py:710-711`). Phase 0 to 2 assumed one imaging-lens workflow, judged by trials on the Cooke triplet and a double Gauss (`demos/`). [fact]

### 2.10 Monetization mechanics

- **None exist.** No licence keys, activation, tiers, trial limits or payment (repository search). Distribution is free through PyPI, GitHub and the Registry. [fact]
- **Structural limits** [judgment]:
  - The addressable market is CODE V licensees on Windows.
  - §4.5 rules out SaaS.
  - Apache-2.0 means paid value must sit outside the open code: support, enterprise features, a proprietary add-on, or a vendor deal.
  - The ROADMAP's stated goal is adoption or sponsorship by Keysight, not direct sales (`ROADMAP.md:3-11`, `ROADMAP.md:138-153`).

### 2.11 Other findings

- **ROADMAP state.** Phase 1 is still "in progress" because CODE V 2026 has not passed the live suite (`ROADMAP.md:24`, `ROADMAP.md:31-37`, `ROADMAP.md:49-50`). Phase 2's "Aspheres and zoom" is unchecked (`ROADMAP.md:64`). [fact]
- **Bus factor of one** (`ROADMAP.md:162`, `SECURITY.md:101-102`, `git shortlog`). [fact]
- **Agent dependence.** Most commits are co-authored with Claude (`git log`). This is not a defect, but due diligence by a partner or acquirer will ask about it. [fact / judgment]

---

## 3. Recommended next phases (all priorities are [judgment])

Each item names the evidence it rests on.

### Do first: safety and legal gates

1. **Close the command-injection gaps** (2.5).
   - Validate `glass` (for example `^[A-Za-z0-9_+.-]+$`), reject `;` and `"` in `open_lens` paths, and validate `plot.settings` against an allow-list of option keywords, or put `plot` on the ask list.
   - Audit every `f"…{arg}…"` that reaches `ops.cmd` or `engine.command`.
   - Add unit tests with the fake that assert no second command is sent.
   - Then correct SECURITY.md and README so the ask list is described accurately.
   - Why first: it is cheap, it is a real hole in the project's core safety claim, and the MCP spec makes input validation a "MUST".
2. **Run [#14](https://github.com/br24563/CodeV-mcp/issues/14)**, the clean-install trial. It closes Phase 3 ([#1](https://github.com/br24563/CodeV-mcp/issues/1)) and retires the verification debt left by #5, #7 and #8.
3. **Get Keysight's written position** before any commercial step.
   - Cover EULA §5.2 (integration), §4.4 (prompt input of documentation and data, and the "similar functions" sentence), §4.2 (whether a locally built manual index is a derivative work), and the name.
   - This is already ROADMAP Phase 4 (`ROADMAP.md:140-146`). Treat it as a gate, not a later phase: it decides whether there is a product at all (2.2).
   - Meanwhile, consider a setting that turns off the manual and glass tools, which are the most exposed under §4.4.

### Next: product-grade release engineering

4. **Make installs reproducible and trustworthy.**
   - Ship a lockfile, or tight upper bounds, with each release.
   - Sign the `.mcpb`.
   - Add a CHANGELOG and per-release notes.
   - Publish a support matrix: CODE V versions, Windows versions, Python (2.3).
5. **Fix reliability.**
   - Add a per-call deadline on the COM worker, with a recovery path: end and restart a hung CODE V and restore the last snapshot.
   - Reset `CommandTimeout` per call.
   - Set `isError: true` when `ok` is false (2.4).
6. **Add local diagnostics without telemetry.**
   - A rotating log in the data folder: tool, duration, `ok`, CODE V errors, seat start and stop. No lens data by default.
   - A `diagnose` bundle (doctor JSON plus the last log lines) for issue reports.
   - GitHub issue templates (2.7).
7. **Finish Phase 1.**
   - Run the live suite on CODE V 2026.
   - Consider a self-hosted runner on the licensed machine for a nightly live smoke test, if the licence terms allow it (2.6).
8. **Hygiene.**
   - Turn Phase 2 friction items 7 and 9 to 15 into issues, and triage #15 and #16 (1.2).
   - Make `CONTRIBUTING.md` and practice agree on the DCO: sign off from now on and add a DCO check (2.1).
   - Add coverage measurement and a linter to CI (2.6).
   - Add "Unofficial" to the GitHub repo description (2.2).

### Then: coverage optical engineers will pay for

9. **Typed tools, in order:**
   1. aspheres and conics, with read-back;
   2. edge thickness and a manufacturability check (trial #9);
   3. catalog lenses ([#15](https://github.com/br24563/CodeV-mcp/issues/15));
   4. object-space and through-focus MTF ([#16](https://github.com/br24563/CodeV-mcp/issues/16));
   5. zoom and multi-configuration editing;
   6. decenters and tilts;
   7. Monte Carlo and TOR consistency (trial #7).
   - Expert features (Global Synthesis, Glass Expert, ghost analysis) after that, guided by customer demand (2.9).
10. **Enterprise posture**, if the target is companies (2.3, 2.5, 2.7):
    - an offline or air-gapped install;
    - an admin policy to turn off `run_command`, the manual tools, or writes outside a root folder;
    - a local audit log;
    - an MSI or Intune package.
11. **Business model**, after item 3. Choose among Keysight sponsorship or adoption (the ROADMAP's goal), paid support and enterprise builds, or a proprietary add-on (2.10). If relicensing is possible, add a CLA before outside contributions arrive (2.1).

---

## 4. Open questions only the owner can answer

1. **Business model and goal.** Is the aim a Keysight-adopted official connector (`ROADMAP.md:3`), a paid product of your own, consulting and support, or a portfolio project? This decides whether items 10 and 11 matter.
2. **Target customers.** Individual designers, optical-design firms, or large companies with IT controls and restricted networks? This drives offline install, signing, MSI and audit logging.
3. **Keysight relationship.**
   - Do you have a contact at Keysight, or a channel through your employer or licence reseller?
   - Under which agreement is your own CODE V licensed: the Keysight EULA, a Synopsys-era contract, or a site agreement that §20 would put first?
   - Does that agreement permit your current development use with Claude?
4. **Legal review.** Will you get counsel on §4.2, §4.4 and §5.2, on the "CODE V" name, and on copyright in AI-assisted commits before charging money or approaching an acquirer?
5. **Licence of this project.** Are you willing to relicense (dual or open-core) later? If so, do you want a CLA now, while you are the only contributor?
6. **Reference-data tools.** Under §4.4, would you ship with `search_manual`, `read_manual_page` and the glass tools off by default, or removed, if Keysight does not grant consent?
7. **Live CI.** Would you allow a self-hosted runner on a licensed machine for automated live tests? Do your licence terms allow unattended use?
8. **Scope.** Should the product stay CODE V-only, or is a second optics tool (for example LightTools, also Keysight per the press release) on the table?
9. **Support commitment.** What response time, release cadence and supported-version window can a single maintainer promise (`ROADMAP.md:153`, `SECURITY.md:101-102`)?
