---
name: codev-optimization-loop
description: Improve a CODE V lens by optimization through the codev tools - choose variables and constraints, run optimize, judge the result, iterate or roll back. Use when asked to optimize, improve, correct or re-balance a design, or to hold a focal length or other target while doing so.
---

# CODE V optimization loop

Each pass is: snapshot, change one thing, optimize, compare against the **baseline**, then keep or restore. The loop ends when a pass no longer improves the merit that matters to the user, or a target is met.

## Steps

1. **Baseline.** If the user says what the lens must achieve, record it with `set_requirements` (`list_requirements` shows what is there already), then `check_requirements`: what fails, and by how much, is what to optimize for. Record the other numbers the user cares about (`get_wavefront_error`, `get_rms_spot` or `get_mtf` on every field) plus `(EFL)` and anything they want held (`evaluate`). `save_snapshot` with a label such as `baseline`. Done when the baseline numbers are written down in your reply.
2. **Choose variables.** `list_variables` shows what is free now. Free curvatures first, then air spaces, then glass thicknesses; leave the image distance to a solve or vary it. When spherical surfaces have run out, make one surface aspheric: `set_asphere` with `shape: "even_asphere"`, then vary `conic` or `r^4`, and add `r^6` and higher only while they still help. Set them with `set_variables`. Done when every variable has a reason (it can move the limiting aberration).
3. **Choose constraints.** Hold what the user needs (focal length, f-number, total length, distortion) with `optimize`'s constraints, and keep thicknesses physical with its thickness limits. `optimize` names any constraint CODE V rejects; replace it rather than drop it.
4. **Optimize.** `optimize` with the variables, constraints and a modest cycle count. Read the result: error function before and after, each constraint's achieved value, variables before and after. If it is still running, `get_optimization_result`.
5. **Judge against the baseline.** With requirements recorded, `compare_versions` with the `baseline` snapshot shows each margin before and after: a pass that gains on one requirement and breaks another is not an improvement. Re-measure the same numbers as step 1 on every field, run `check_manufacturability` with `snapshot: "baseline"`, and the same `min_edge` as the optimization if it had one, for edges that cross or sit at a limit and diameters that grew, and `plot` the `layout` for odd shapes and huge curvatures. Keep the pass only if the user's metric improved, every constraint holds, and the lens is buildable; otherwise `restore_snapshot`.
6. **Iterate or stop.** Kept passes get a new snapshot label. Stop after a pass that gains under a few percent, or when `check_requirements` gives the verdict "pass" (not "incomplete") or the user's target is met, and report baseline versus final per field with what changed.

## Reference

- Requirements are not constraints: `optimize` holds only the constraints you give it, so pass it those the design is likely to break.
- `min_edge` in `optimize` holds CODE V's own edge thickness, each surface at its own ray footprint. The finished element's edge can be thinner: `check_manufacturability` gives both (`edge_thickness` and `codev_edge_thickness`), so leave some margin.
- If the MTF falls short, look at `get_mtf_through_focus` before optimizing: when `all_fields` has its `best_focus` away from 0, refocusing alone gains it.
- Solves override edits silently, and varying a solved thickness deletes its solve: check `list_variables`' `solves` before choosing a thickness.
- A lower error function with a worse metric means the error function does not match the user's goal: change the error function type or field weights, not just the cycle count.
- Aspheric coefficients: vary the conic or `r^4`, not both at first, as they do nearly the same and trade off against each other. Put the first asphere near the stop for spherical aberration, far from it for distortion and astigmatism. Afterwards check `sag` with `set_asphere`'s result or the `layout`, and run `check_manufacturability`: high powers can swing at the edge.
- Decenters and tilts (`tilt_alpha`, `decenter_y`) can vary too, on a surface that `set_decenter` has given a decenter. In a tilted system `(EFL)` and other first-order values may not describe the real beam, so judge by spot or wavefront.
- A zoom lens: `set_zoom` gives each position its thicknesses, usually with `paraxial_image_solve` true so that all of them are in focus. In `optimize` give each position its own focal length (`EFL` with `qualifiers` "Z1", "Z2", ...), since a constraint without a position holds at position 1 only. A zoomed thickness varies on its own at each position; radii are shared. Judge the worst position in `by_zoom`, not position 1, and raise its `zoom_weights` if it lags. Check that no group runs into another at any position with `check_manufacturability`.
- Glass changes are their own branch: use the `codev-glass-substitution` skill.
