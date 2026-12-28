---
name: codev-design-review
description: Review a CODE V lens through the codev tools - first-order data, image quality, aberration balance, manufacturability. Use when asked to review, assess, critique or summarise a lens design, or before changing a design you have not yet seen.
---

# CODE V design review

A review ends in a short written verdict: what the lens is, how well it performs against what it is for, what limits it, and what to try next. Every number in it comes from a tool result, never from memory of similar designs.

## Steps

1. **Identify the lens.** `get_system_summary`, `get_system_data` and `get_surface_table`. Done when you can state the focal length, f-number or NA, field, wavelengths, element count, glasses and stop position, whether the object is at infinity, and which surfaces are aspheric, decentered or tilted (`shape` and `decenter` in the surface table; no entry means a centred sphere or plane). For a zoom lens also the focal length and f-number at each position (`by_zoom` in the summary) and what moves between them (`zoom` in `get_system_data`); then do steps 3 and 4 at every position with their `zoom` (`plot` draws all positions unless given one).
   Then `list_requirements`. If the lens has none, ask the user what it must achieve and record the answer with `set_requirements`; without an answer, say in the verdict that there was nothing to judge it against.
2. **Look at it.** `plot` with `layout`. Note element shapes, edge and centre thicknesses, air gaps, vignetting and any ray clipping. Done when you can say what each element is (step 5 measures the edges).
3. **Measure image quality** on every field: `get_wavefront_error` (with `best_focus` too, so a pure focus error shows up), `get_rms_spot`, and `get_mtf` at frequencies that suit the use (from the user, or ask; for a sensor, its Nyquist and half-Nyquist; with `frequency_space: "object"` when the specification is written at the object, as for a microscope or a relay). `get_mtf_through_focus` shows whether the fields share a focus: a `best_focus` that differs between `fields` is field curvature or tilt, and with `threshold` the `depth` of `all_fields` is what is left for assembly and temperature. Done when you have per-field numbers and know whether each field is diffraction-limited (Strehl at least 0.8, or about 0.07 waves RMS).
4. **Find the limiting aberrations.** `get_field_aberrations` for distortion, field curvature and astigmatism; `plot` with `ray_fan` for spherical, coma and colour. Done when you can name the aberration that limits the worst field, with its number.
5. **Check manufacturability.** `check_manufacturability`, with the user's supplier's limits if they have them. Report every finding with its margin, those `near_limit` too, and everything in `not_judged`, which is not fine but unknown: the verdict leaves it out, so `pass_where_judged` is never a plain pass. The default limits are rules of thumb, so a verdict of "review" is something to ask the supplier, not a fault. It does not judge steep surfaces or glasses: look at the surface table for those (`lookup_glass` gives `availability_tier`). If the user cares about as-built performance, use the `codev-tolerancing` skill.
6. **Check the requirements**, if there are any: `check_requirements`. Report every one that fails, with its margin and worst field, and every one that is `not_checked`, with its reason; neither counts as met. Done when each requirement has a status in your reply and each of its `warnings` is explained.
7. **Write the verdict**: whether the lens meets its requirements, the lens in one line, a per-field table (wavefront RMS, Strehl, spot, MTF), the limiting aberration and its cause, manufacturing concerns, and two or three concrete next moves (which variable, which constraint, which glass).
8. **Offer the handoff** only if the verdict is that the lens is ready: `write_handoff_report` writes the page and prescription a manufacturer needs. Without tolerances and a yield it says that they are missing, so use the `codev-tolerancing` skill first, whose last step is the handoff.

## Reference

- Every tool returns `ok`, `errors` and `warnings`. A warning about an undefined aperture belongs in the review, and so does a discontinued glass, which `open_lens` reports in `lens_notices` (other tools mention it once per lens).
- Surface 0 is the object, the last surface the image. Negative focus values in `get_field_aberrations` lie in front of the image surface; read its `sign_convention`.
- To see a lens the other way round, as for a projector designed from the screen, use `reverse_system` after `save_snapshot`. It checks itself; report `before` and `after`, and ask before `discard`.
- A review changes nothing. If the user wants changes afterwards, `save_snapshot` first.
