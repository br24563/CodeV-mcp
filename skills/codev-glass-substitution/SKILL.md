---
name: codev-glass-substitution
description: Replace a glass in a CODE V lens through the codev tools - find a substitute with matching index and dispersion, swap it, re-optimize and compare. Use when a glass is discontinued, unavailable, costly, from the wrong vendor, or when asked to change or substitute a glass.
---

# CODE V glass substitution

A substitution is judged by the lens after re-optimization, not by how close the catalogue numbers are. It ends with a recommendation: the replacement glass, the performance before and after, and what else had to change.

## Steps

1. **Baseline.** Measure image quality on every field (`get_wavefront_error`, `get_rms_spot`, or `get_mtf` at the user's frequencies) and record `(EFL)`. `save_snapshot` labelled `before-glass-change`.
2. **Read the current glass.** `get_surface_table` for which surfaces use it, then `lookup_glass` for its nd, vd and status. Done when you know the element (both surfaces) and why it must change.
3. **Find candidates.** `search_glass` around its nd and vd, limited to the user's preferred catalogues if any. Widen the tolerances if fewer than three come back. Prefer matching vd over nd in a colour-correcting element. Compare availability across catalogues by `availability_tier`, not by the catalogues' own codes; `rank_by: "availability"` puts preferred glasses first. Treat `unknown` as a question for the vendor. Done when you have up to three candidates with their nd and vd differences.
4. **Swap and re-balance each candidate.** `replace_glass` with `old` changes every element of that glass at once, or `surfaces` only those you name (the change is read back, all or nothing). Then the `codev-optimization-loop` skill with curvatures and air spaces free and the focal length held. Measure the same numbers as step 1, and run `check_manufacturability` with `snapshot: "before-glass-change"`, since re-optimizing can thin an edge or widen an element. `restore_snapshot` to `before-glass-change` before the next candidate.
5. **Recommend.** A table of candidate versus baseline per field, the focal length, and how much the curvatures moved. Recommend the one that recovers performance with the smallest change; restore and apply it last, and leave a snapshot of the final lens.

## Reference

- `lookup_glass` and `search_glass` are off unless the user has turned on the manual and glass tools setting (`CODEV_REFERENCE_TOOLS`). If they return `ok: false` naming it, tell the user, and ask for candidate glasses or for them to turn it on.
- Glass names use CODE V's `NAME_CATALOG` form, e.g. `NBK7_SCHOTT`; `lookup_glass` accepts either and suggests near names.
- Opening a lens can say, in `lens_notices`, that a glass is no longer available and name CODE V's own replacement. Treat that as a candidate to test, not an answer.
- Thermal and transmission data matter for some uses; mention them when the user's application involves temperature range or UV/IR.
