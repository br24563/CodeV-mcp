---
name: codev-tolerancing
description: Tolerance a CODE V lens through the codev tools - set tolerances and compensators, find the sensitive ones with TOR, draft a budget, and predict yield with Monte Carlo. Use when asked about tolerances, sensitivity, manufacturability, as-built performance, yield, or a tolerance budget.
---

# CODE V tolerancing

The goal is a tolerance budget the user can hand to a manufacturer, with a predicted yield against a stated performance threshold. It ends with the budget, the dominant sensitivities, and the yield.

## Steps

1. **Agree the criterion and threshold.** Ask what the lens must achieve as built: an RMS wavefront, an MTF at a frequency, or a spot size, on which fields, and what fraction of builds must pass. Done when you have one metric, one threshold and one yield target.
2. **Set the starting tolerances.** `list_tolerances`. If there are none, `set_tolerances` with `defaults` over the optical surfaces, plus any values the user specified (shop tolerances), and a focus compensator (`DLZ` on the image surface) unless the user has others. Done when `list_tolerances` shows the set you intend.
3. **Find the sensitivities.** `tolerance_analysis` in `sensitivity` mode on the agreed criterion. Read the worst field, `with_tolerances_97_7` per field, and the top sensitivities. Done when you can name the three to five tolerances that dominate.
4. **Draft the budget.** `tolerance_analysis` in `inverse` mode sizes each variable tolerance for a degradation step; use it to loosen insensitive tolerances and tighten the dominant ones. Enter the chosen values with `set_tolerances` and rerun step 3. Done when `with_tolerances_97_7` meets the threshold on every field with the loosest values you can justify.
5. **Predict yield.** `monte_carlo` with the matching metric (`spot`, `mtf` at the same frequency, `strehl`, or `encircled_energy`), the agreed `threshold`, and at least 100 trials (200 or more for a final figure). Done when `yield_all_fields` is known; if it misses the target, return to step 4 on the lowest-yield field.
6. **Report**: the budget as a table (tolerance, surfaces, value), the dominant sensitivities, the compensator range, per-field performance at 50/84.1/97.7% of builds, and the yield.
7. **Hand it off**, if the lens is to be quoted or made. If the shop has a list of its test plates, fit the radii first: `fit_test_plates` with the constraints the design was optimized with, and `keep_requirements`; that changes the lens, so repeat steps 3 and 5 on the result. Then `write_handoff_report`, with the supplier's limits if you have them. Read its `sections`: anything "not run", "out of date" or "not recorded" is missing for the manufacturer, so run it and write the report again, or say so. Done when you have given the user the path, every verdict in it that is not a pass, what is missing, and that it is a design summary, not a certified drawing.

## Reference

- `tolerance_analysis` leaves the lens's tolerances as they were in both modes; only `set_tolerances` and `delete_tolerances` change them.
- TOR compensates with the lens's `CMP` compensators. `monte_carlo` compensates with its own `compensators` argument (default: the back focus) and ignores `CMP`. The lens's solves still act, except one on a compensator, which it replaces: a paraxial image solve (`PIM`) refocuses every trial. `compensators_note` names them.
- `monte_carlo` refocuses the nominal as it does every trial, on AUT's default error function rather than the metric. In each field, `nominal` is the lens after that refocus and `fields[].session_nominal` the lens as it is, which is TOR's nominal. When they differ, say so, and compare Monte Carlo's spread with TOR's as changes from each one's own nominal.
- Units differ by type; `list_tolerances` gives them per row. Surface tilts (`TRX`, `TRY`) are TIR in lens units, group tilts (`BTX`, `BTY`) radians, `DLF`/`CYD`/`CYN`/`IRR` fringes, `DLV` a fraction of the V-number. Group tolerances (`DSX`, `DSY`, `BTX`, `BTY`, `RLX`, `RLY`) need `end_surface`.
- Qualifiers are part of a tolerance's identity: CODE V's default cemented rolls are `RLY Si..j R`. To change one, pass `qualifiers: "R"`; without it `set_tolerances` adds a second tolerance (its `notes` say so).
- In inverse mode, `budget` lists every tolerance: the size TOR chose, the lens's value, the worst change, and `limited` where the size sits at a limit. Its `entry` items go straight into `set_tolerances`.
- `worst_field` is the field with the poorest value with tolerances, the one a threshold fails on first.
- Monte Carlo takes roughly half a second per trial for a triplet; if `monte_carlo` returns `executing`, call `get_monte_carlo_result`.
- To choose between designs rather than tolerance one, `rank_versions` runs this analysis on several snapshots with the same tolerances.
- TOR's probable change assumes a Gaussian distribution; Monte Carlo is the check on it. Report both when they disagree.
