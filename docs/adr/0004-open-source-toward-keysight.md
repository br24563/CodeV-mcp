# Stay open source, earn from consulting, and aim for Keysight adoption

**Partly superseded by [ADR 0005](0005-capability-before-keysight.md):** steps 5 to 7 of the order below no longer apply. The rest stands.

codev-mcp stays Apache-2.0, with no licence keys, tiers or trial. Income, if any, comes from consulting and support for mid-size optics firms that already run CODE V teams. The long-term aim is for Keysight to adopt, sponsor or endorse it. We judge Keysight's EULA (May 2025, doc 5991-3402) to be binding on the project: §5.2 needs Keysight's written consent to combine CODE V with third-party software, §4.4 bars products whose principal purpose duplicates CODE V and bars feeding the Software (documentation and data included) to generative AI as prompt input, and §4.5 rules out a hosted service ([research](../research/commercial-readiness.md)). A paid product cannot be built until Keysight has answered, and building one would make Keysight's answer less likely to be yes. Because of §4.4, the manual and glass tools are off by default and a user turns them on with a setting. CODE V's analysis output, which §4.4 permits as AI input, stays on.

The work runs in this order. Nothing commercial happens before the project is safe and its releases can be trusted, because that is what Keysight will judge it on.

1. Close the command-injection paths in tools that are not on the ask list, and turn the manual and glass tools off by default.
2. Run the clean-install trial.
3. Make releases trustworthy: a lockfile, a signed `.mcpb`, a changelog, a statement of supported versions, and a release checklist that requires the live suite to pass on the two latest CODE V releases.
4. Reliability: per-call timeouts, `isError` on failures, local logs and a support bundle that is sent only by hand. No telemetry.
5. One short, fixed-fee legal review of §4.2, §4.4, §5.2 and the name.
6. Approach Keysight through a partner or product contact, with a signed release and a demo.
7. Only then, new optics capability.

## Consequences

- **If Keysight refuses §5.2 consent:** stop public distribution and archive the repository with an explanation. Consulting continues privately, on each client's own licence and agreement.
- **If Keysight permits integration but rules against §4.4:** remove the manual and glass tools permanently.
- **If Keysight does not reply within about 60 days:** follow up once through a second channel. If there is still no reply, carry on under the cautious defaults and keep a record of what was asked and when.

These rules are written down before Keysight is contacted, so their answer cannot sway the response.

The following stay open until Keysight answers: whether a paid product is ever possible, whether LightTools is in scope, automated live tests on a licensed CI runner, and the name. Support is best-effort on GitHub. Response times are promised only in a consulting contract. Supported versions are the two latest CODE V releases on Windows 10 and 11. Contributions are signed off under the DCO, and CI checks this from now on, so any later handover has a clean provenance.

## Considered Options

- **Own paid product (licence keys, tiers, trial).** Rejected for now. It needs §5.2 consent and runs into §4.4's rule against duplicating CODE V. It would also cost the project Keysight's goodwill.
- **Leave the manual and glass tools on.** Rejected. Of all the tools, they are the most exposed under §4.4.
- **Remove the manual and glass tools now.** Rejected. Keysight may yet allow them, and they could not easily be brought back.
- **Approach Keysight first.** Rejected. Today the project would be shown with a command-injection hole and unsigned, unpinned releases.
