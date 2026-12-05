# Second trial: a double Gauss through optimization, a glass change and tolerancing

The Phase 2 trial, on 5 December 2026: a Claude Code session in this project
drove CODE V 2025.03 through the `codev` server alone, following the four
workflow skills in `skills/`. It started from a CODE V sample lens, optimized it,
replaced a discontinued glass, toleranced the result and predicted its yield.

**Result: one `run_command` for the whole trial, which meets the Phase 2 bar
("at most once").** That call was a workaround for a gap in `set_tolerances`
(friction point 2), not something a typed tool doesn't cover at all.

No lens files are included. The starting point ships with CODE V, and the
intermediate designs were saved under `lenses/` (git-ignored):
`dbgauss-opt4.len` (optimized) and `dbgauss-stim5-toleranced.len` (final, with
the budget). Every number below is what a tool returned.

## 1. The lens: `cv_lens:dbgauss`

*Double Gauss, U.S. Patent 2,532,751.* Six elements in four groups (singlet,
cemented doublet, stop, cemented doublet, singlet). EFL 100.0 mm, EPD 50 mm,
f/2.0, fields 0 / 10 / 14° (image height ±24.9 mm), C-d-F wavelengths, object at
infinity. Vignetting factors are 0.2/0.3 at 10° and 0.4/0.4 at 14°. Overall length
(S1 to S11) is 75.0 mm, and the back focus is held by a paraxial image solve (PIM).

| Surfaces | Element | Glass | nd / Vd | Status (`lookup_glass`) |
|---|---|---|---|---|
| 1–2 | positive meniscus | BSM24 (OHARA) | 1.6176 / 55.1 | Discontinued |
| 3–4 | doublet, positive | SK1 (SCHOTT) | 1.6103 / 56.7 | Discontinued |
| 4–5 | doublet, negative | F15 (SCHOTT) | 1.6057 / 37.8 | Discontinued |
| 7–8 | doublet, negative | F15 (SCHOTT) | 1.6057 / 37.8 | Discontinued |
| 8–9 | doublet, positive | SK16 (SCHOTT) | 1.6204 / 60.3 | Discontinued, replacement N-SK16 |
| 10–11 | positive | SK16 (SCHOTT) | 1.6204 / 60.3 | Discontinued, replacement N-SK16 |

All four glasses are discontinued, and `open_lens` said so in its warnings.

### Review (design-review skill)

Here "Nominal" means the image plane as stored: the paraxial focus with no
defocus. Polychromatic RMS wavefront error is in waves, and the spot is the RMS
diameter.

| Field | RMS WFE, nominal | RMS WFE, own best focus (shift) | Strehl (PSF) | RMS spot (µm) | MTF 20 lp/mm R / T | MTF 40 lp/mm R / T |
|---|---|---|---|---|---|---|
| 0° | 3.131 | 0.766 (−0.181 mm) | 0.011 | 68.9 | 0.150 / 0.150 | 0.090 / 0.090 |
| 10° | 1.753 | 1.550 (−0.060 mm) | 0.006 | 94.8 | 0.032 / 0.461 | 0.097 / 0.225 |
| 14° | 2.005 | 1.996 (+0.014 mm) | 0.009 | 101.3 | 0.098 / 0.159 | 0.128 / 0.064 |

- **Not diffraction-limited anywhere.** Even at its own best focus no field gets
  near 0.07 waves.
- **What limits it.** On axis it is higher-order spherical aberration. The
  tangential fan swings ±0.05 mm with the S-shape of fifth order, so the
  paraxial image plane lies 0.18 mm behind best focus. Spherochromatism is
  small next to that. Off axis there is strong sagittal oblique spherical flare,
  plus field curvature (`get_field_aberrations`): at 14° the sagittal focus is
  0.283 mm and the tangential 0.235 mm in front of the image surface.
  Astigmatism peaks at 0.083 mm (11.2°). Distortion is negligible (−0.02%).
- **Manufacturing.** No glass in it can be bought today. Element shapes are
  reasonable in the layout, and the thinnest air space is 0.30 mm (S2, S9).
- **Next moves.** Let focus move with the S12 defocus (the stored focus is
  paraxial). Optimize radii and air spaces on a wavefront error function, then
  free the glass thicknesses. Replace the flint F15, which sits in both cemented
  doublets and so does the colour correction.

## 2. Optimization (optimization-loop skill)

All passes used `optimize` with `error_function: "wavefront"`,
`EFL = 100` and thickness limits
`MNT 2, MNE 1, MNA 0.2, MAE 0.3` (MXT as shown). The lens arrived with its radii,
air spaces and image defocus (S12) already variable (`list_variables`). The
PIM solve on S11 was left in place, and focus moved through S12.

| Pass | Change | MXT | Error function | Cycles run | OAL (mm) | Kept? |
|---|---|---|---|---|---|---|
| 1 | radii + air spaces + defocus (as shipped) | 16 | 4.561 → 1.417 | 4 | 79.4 | yes |
| 2 | + all six glass thicknesses, S4 and S8 radii (were flat) | 16 | 1.417 → 1.229 | 6 | 82.3 | yes |
| 3 | rerun, same variables | 16 | 1.229 → 1.049 | 6 | 91.9 | snapshot only: S8 hit MXT, rear doublet 27 mm thick, 17 mm longer |
| 4 | from pass 3, `OAL S1..11 ≤ 80`, MXT 12 | 12 | 1.049 → 1.171 | 6 | 80.0 | **yes, the chosen design** |

Pass 4 gives up 12% of pass 3's error function to stay 12 mm shorter with
thinner glass. It still beats pass 2 at a shorter length.

**Per field, original vs optimized (pass 4), nominal focus:**

| Field | RMS WFE (waves) | Best-focus WFE | RMS spot (µm) | Strehl (PSF) | MTF 20 R / T | MTF 40 R / T |
|---|---|---|---|---|---|---|
| 0° | 3.131 → **1.068** | 0.766 → 0.946 | 68.9 → **26.8** | 0.011 → 0.083 | 0.150 / 0.150 → **0.457 / 0.457** | 0.090 / 0.090 → 0.113 / 0.113 |
| 10° | 1.753 → **0.998** | 1.550 → 0.790 | 94.8 → **32.8** | 0.006 → 0.032 | 0.032 / 0.461 → **0.506 / 0.547** | 0.097 / 0.225 → 0.369 / 0.321 |
| 14° | 2.005 → **0.865** | 1.996 → 0.709 | 101.3 → **30.7** | 0.009 → 0.025 | 0.098 / 0.159 → **0.481 / 0.484** | 0.128 / 0.064 → 0.261 / 0.094 |

Intermediate passes (nominal RMS WFE, 0 / 10 / 14°): pass 1 gave
1.389 / 0.946 / 1.125, pass 2 gave 1.179 / 0.945 / 0.899, and pass 3 gave 0.876 / 1.087 / 0.798.

What improved: nominal-focus wavefront error fell by 57–66% at every field, and
the spot shrank by about 3×. Contrast at 20 lp/mm went from 0.03–0.46 to
0.46–0.55. What did not: on axis, the best-focus wavefront got slightly worse
(0.77 → 0.95 waves). The original's on-axis figure needed a 0.18 mm refocus that
would ruin the field, so the optimizer traded it for one common focus. The
on-axis image is now the worst field, at about 1 wave, and MTF at 40 lp/mm
stays low on axis (0.11) and at 14° tangential (0.09). Higher-order spherical
remains the limit. Two design concerns:

- **The front element grew.** Its clear semi-diameter went from 28.0 to 33.2 mm
  in pass 2 because the vignetting factors were held while the pupil moved.
- **The last element is thin-edged.** Its edge is at the MNE 1.0 mm limit, which
  I checked by hand from the sags (friction point 9).

## 3. Glass substitution (glass-substitution skill)

**Glass replaced: F15 (SCHOTT, discontinued)**, nd 1.6057, Vd 37.8. It is the
flint in both cemented doublets (S4–5 and S7–8), so it carries the colour
correction, and replacing it means changing two elements. It was swapped on both
surfaces with `set_surface`. Each candidate started from the pass 4 design
(`before-glass-change`) and was re-optimized with pass 4's exact settings
(all variables, EFL = 100, OAL ≤ 80, MXT 12).

`search_glass` around (1.6057, 37.8) gave only 603380-type glasses (S-TIM5, E-F5,
H-F1, F5). I added a second search near 620363 for a different index.

| | F15 (baseline) | **S-TIM5 (OHARA)** | S-TIM2 (OHARA) | H-F2 (CDGM) |
|---|---|---|---|---|
| nd / Vd | 1.6057 / 37.83 | 1.6034 / 38.03 | 1.6200 / 36.26 | 1.6129 / 37.00 |
| Δnd / ΔVd | | −0.0022 / +0.20 | +0.0144 / −1.57 | +0.0073 / −0.83 |
| Availability | Discontinued | Frequent production | High volume production | Low frequency melt |
| EFL right after swap | 100.00 | 99.45 | 103.77 | 101.85 |
| Error function after re-opt | 1.171 | 1.163 | 1.151 | 1.154 |
| RMS WFE 0 / 10 / 14° | 1.068 / 0.998 / 0.865 | 1.054 / 0.952 / 0.879 | 1.019 / 1.005 / 0.878 | 1.035 / 0.974 / 0.871 |
| RMS spot µm 0 / 10 / 14° | 26.8 / 32.8 / 30.7 | 26.2 / 30.1 / 32.4 | 25.4 / 31.7 / 34.1 | 25.8 / 30.7 / 32.5 |
| MTF 20 T 0 / 10 / 14° | 0.457 / 0.547 / 0.484 | 0.474 / 0.583 / 0.423 | 0.498 / 0.567 / 0.416 | 0.490 / 0.579 / 0.417 |
| MTF 40 T 0 / 10 / 14° | 0.113 / 0.321 / 0.094 | 0.113 / 0.318 / 0.057 | 0.117 / 0.322 / 0.044 | 0.116 / 0.319 / 0.053 |
| Largest radius moves | | S4 478→390, S8 122→99 | S4 478→169, S8 122→188 | S4 478→218, S8 122→134 |

Swapping in S-TIM5 without re-optimizing raised the wavefront error to
1.673 / 2.183 / 1.765 waves, mainly through focus and EFL. Re-optimization (3
cycles) recovered all of it.

**Recommendation: S-TIM5 (OHARA).** All three candidates recover the baseline
within about 3%. S-TIM5 does it with the smallest change to the lens (the
radii move least), the closest catalogue match, and frequent-production status.
S-TIM2 scores marginally best on error function but needs S4 bent from 478 to
169 mm. One regression is common to all three: tangential MTF at 14° falls at both
20 lp/mm (0.48 → 0.42) and 40 lp/mm (0.09 → 0.06). The wavefront figure doesn't
show it. The final design is snapshot `glass-STIM5`. BSM24, SK1 and SK16 are
still discontinued; replacing them is a follow-up.

## 4. Tolerancing (tolerancing skill)

### Criterion and threshold

**Polychromatic tangential MTF at 20 lp/mm of at least 0.30 on every field,
target yield 95%.**

- **Why 20 lp/mm.** It is the usual photographic "contrast" frequency. This lens
  only reaches 0.11–0.32 at 40 lp/mm, so 40 lp/mm would be a resolution spec it
  was never designed to meet.
- **Why 0.30.** The nominal values are 0.47 / 0.58 / 0.42. A floor of 0.30 still
  looks crisp on a 50 mm image circle and leaves about 0.12 of margin at the
  weakest field (14°).
- **Why tangential.** It is the weaker azimuth at the edge of the field.

The same criterion was used in TOR and in Monte Carlo.

### Sensitivities, default tolerances

`set_tolerances` with `defaults` over S1–S11 gave 94 tolerances. The
compensator was `DLZ S12 ±0.5 mm` (focus). Results from
`tolerance_analysis`, sensitivity mode:

| Field | Nominal | Probable change (97.7%) | 97.7% of builds at least | Focus range |
|---|---|---|---|---|
| 0° | 0.476 | −0.303 | 0.173 | 0.60 mm |
| 10° | 0.573 | −0.368 | 0.205 | |
| 14° | 0.414 | −0.252 | 0.162 | |

Defaults fail the threshold badly. The dominant terms:

1. **Roll of the rear cemented doublet on its cemented surface** (`RLY S7..8 R`,
   0.025 mm). Changes MTF by −0.173 at 10° and −0.125 at 14°: the largest single term.
2. **Surface tilts in the rear doublet** (`TRY S7`, `TRY S9`, 0.025 mm TIR).
   Changes of −0.130 and ±0.088 at 10°.
3. **Group tilts** (`BTY S7..9`, `S3..5`, `S10..11`, 0.001 rad). Up to −0.082.
4. **Radius of S5**, the strong concave rear surface of the front doublet
   (`DLR S5`, 0.025 mm). −0.091 on axis, refocused by 0.17 mm.
5. **Index of all four doublet glasses** (`DLN S3/S4/S7/S8`, 0.001). About −0.06 on
   axis each, with 0.17–0.24 mm of refocus each.

### Inverse mode and the budget

Inverse mode (degradation 0.01 per tolerance) sized:

- DLR and DLT down to TOR's floor of 0.02 mm;
- DLN to 0.0002–0.0004;
- BTY to 0.0003 rad and TRY S7 to 0.002 mm;
- DLF S10 up to 10 fringes.

Its own probable performance was 0.336 / 0.406 / 0.297. I used it as a guide
rather than a budget. An index of ±0.0002 or a TIR of 2 µm is not a realistic
shop tolerance, and the inverse list does not show the loosened tolerances
(friction point 6). I tightened only the dominant terms to precision-grade
values and loosened air spaces where TOR showed they did not matter. Four
`set_tolerances` rounds plus the one `run_command`:

| Round | 97.7% value 0 / 10 / 14° |
|---|---|
| Defaults | 0.173 / 0.205 / 0.162 |
| Rolls, tilts, decenters, DLN 0.0005, key radii and thicknesses tightened | 0.323 / 0.413 / 0.287 |
| + BTY S1..2, DLV S4/S7 0.005; DLT S1/S2/S6/S10 loosened to 0.05 | 0.332 / 0.417 / 0.289 |
| + DLT S2 back to 0.02, DLN S3/S4 0.0003, TRY S7 0.0075 | 0.342 / 0.430 / 0.299 |
| **+ DLT S1 0.03 (final)** | **0.343 / 0.432 / 0.302** |

**Final budget** (lens units mm; TRX/TRY are TIR in mm; BTX/BTY radians;
DLF/CYD/CYN fringes):

| Tolerance | Surfaces | Value | vs default |
|---|---|---|---|
| DLR, test-plate radius | S5 | ±0.010 | tighter |
| | S3, S7 | ±0.015 | tighter |
| | S1, S2, S4, S8, S9, S10, S11 | ±0.025 | default |
| DLF, power | all | 5 fr | default |
| CYD / CYN, irregularity | all | 1 fr | default |
| DLT, thickness | S3, S4 | ±0.015 | tighter |
| | S2 (air) | ±0.020 | tighter |
| | S1 | ±0.030 | looser |
| | S6 (stop space), S10 | ±0.050 | looser |
| | S5, S7, S8, S9 | ±0.025 | default |
| DLN, index | S3, S4 (front doublet) | ±0.0003 | tighter (melt-selected) |
| | S1, S7, S8, S10 | ±0.0005 | tighter |
| DLV, Abbe (fraction) | S4, S7 (flints) | ±0.005 | tighter |
| | S1, S3, S8, S10 | ±0.008 | default |
| TRX / TRY, surface tilt as TIR | S7 | 0.0075 | tighter |
| | S5, S9 | 0.010 | tighter |
| | S1, S3, S10 | 0.015 | tighter |
| RLX / RLY R, cemented roll | S7..8 | 0.010 | tighter |
| | S3..4 | 0.015 | tighter |
| BTX / BTY, group tilt | S1..2, S3..5, S7..9, S10..11 | 0.0005 rad (1.7′) | tighter |
| DSX / DSY, group decenter | S1..2, S3..5, S7..9, S10..11 | ±0.015 | tighter |
| Compensator DLZ (focus) | S12 | ±0.5 mm (TOR used ±0.29) | |

With the final budget, TOR's 97.7% values are 0.343 / 0.432 / 0.302, so every
field meets 0.30. The probable change is −0.133 / −0.141 / −0.112. The leading
terms are still DLR S5 and DLN S7/S8 on axis, and the rear-doublet roll, TRY S7
and BTY S7..9 off axis. Building this means a precision cell for the rear doublet
and melt-selected glass for the doublets.

### Monte Carlo yield

`monte_carlo`, metric `mtf` at 20 lp/mm tangential, threshold 0.30. The
compensator was its default, the back focus THI S11 (the PIM solve is deleted on
the copy).

| | Field | Nominal (MC) | Mean | Std | 97.7% of builds at least | Worst | Yield |
|---|---|---|---|---|---|---|---|
| **Final budget, 200 trials (317 s)** | 0° | 0.440 | 0.437 | 0.063 | 0.323 | 0.254 | 0.99 |
| | 10° | 0.545 | 0.545 | 0.037 | 0.476 | 0.467 | 1.00 |
| | 14° | 0.414 | 0.395 | 0.035 | 0.331 | 0.303 | 1.00 |
| | **All fields** | | | | | | **0.99** |
| Default tolerances, 100 trials (157 s) | 0° | 0.440 | 0.399 | 0.091 | 0.236 | 0.204 | 0.84 |
| | 10° | 0.545 | 0.525 | 0.063 | 0.425 | 0.397 | 1.00 |
| | 14° | 0.414 | 0.377 | 0.072 | 0.234 | 0.219 | 0.86 |
| | All fields | | | | | | 0.70 |

**Predicted yield is 99%** (200 trials) against the 95% target, up from 70% with
CODE V's default tolerances. TOR is more pessimistic than Monte Carlo. TOR's
97.7% change is −0.133 / −0.141 / −0.112, against Monte Carlo's
−0.117 / −0.069 / −0.083, and at 10° TOR's figure is twice Monte Carlo's. That is
consistent with TOR's Gaussian sum on strongly non-linear tilt and roll terms.
Monte Carlo's on-axis nominal (0.440) is below TOR's (0.476) because it re-focuses
the nominal with AUT on THI S11 rather than using the session's focus (friction
point 7). CODE V also warned that the lens has only default apertures, which
"can change as the lens is perturbed". User-defined clear apertures should be
set before a production-grade figure.

## `run_command` count: 1 (and 0 `start_long_command`)

| # | Command | Why |
|---|---|---|
| 1 | `RLY S7..8 R 0.01; RLX S7..8 R 0.01; RLY S3..4 R 0.015; RLX S3..4 R 0.015` | CODE V's default cemented-roll tolerances carry the `R` qualifier. `set_tolerances` has no `qualifiers` field. Asked for `RLY S7..8 0.01`, it added four duplicate, unqualified roll tolerances (94 → 98), left the `R` ones at 0.025 and reported failure. `delete_tolerances` removed the duplicates but also reported failure. The raw command was the only way to resize the `R` rolls, which are the largest sensitivity in the lens. Read back with `list_tolerances`. |

Everything else had a typed tool: review, four optimizations, three glass trials,
six TOR runs, two Monte Carlo runs, 10 named snapshots and two lens saves. One manual
search (`search_manual`, `read_manual_page`) confirmed the `R` syntax.

## Friction points, ranked

| # | Friction | Evidence | Suggested fix |
|---|---|---|---|
| 1 | **Warnings arrive one call late.** CODE V's last event from a call lands in the next call's `warnings`. | Two cases: after `get_wavefront_error` reported PSF-grid warnings for fields 1 and 2, the next `get_rms_spot` (which computes no PSF) carried the field 3 PSF warning; after another wavefront call, a `layout` plot carried it. It happened repeatedly through the trial. An agent that trusts `warnings` attributes them to the wrong tool. | Drain the event queue until the command's own `Command End` before returning, or tag each event with the command that raised it and drop stray ones. |
| 2 | **Tolerance tools cannot express qualifiers**, and a failed `set_tolerances` leaves partial changes behind. | See the `run_command` above. `list_tolerances` reports `"qualifiers": "R"`, but `ToleranceEntry` and `ToleranceRef` cannot send it. The failed call added four unwanted tolerances to the lens. `delete_tolerances` then returned `ok: false` with `still_present` naming the `R` entries it rightly kept. | Add `qualifiers` (R, V/F, Zk) to the entry and ref schemas. Match on type + range + qualifiers in read-back and delete. Apply atomically, or undo the batch on any failure. |
| 3 | **`optimize` flags an equality constraint as "not met" at 2×10⁻⁵ relative error.** | Every run with `EFL = 100` ended `"warning": "1 constraint(s) not met"`, with EFL off by 0.0001–0.0018 mm. It trains the agent to ignore the warning. | Judge equality with a relative tolerance (about 1e-4) or CODE V's own satisfaction flag. Always give the deviation, and warn only beyond tolerance. |
| 4 | **`optimize` stops after 3–6 cycles whatever `cycles` says**, with no reason given. | `MXC 25/40/60` all stopped at 4–6 cycles while the error function was still falling 2–3% per cycle. Rerunning the same setup (pass 3) gave another 15%. | Parse and return CODE V's termination message (converged, step limit, MXC reached). If convergence ended the run, say so and suggest a rerun when the last cycle still gained more than 1%. |
| 5 | **`tolerance_analysis` names the wrong worst field for a threshold question.** | `worst_field` is the largest probable change. It named 10° (0.43 at 97.7%) while 14° (0.29) was the only field failing. | Report the worst by `with_tolerances_97_7`, direction-aware (lowest MTF, highest RMS), and keep the largest-change field as a second item. |
| 6 | **Inverse mode hides most of the draft budget.** | Only the top-N tolerances per field come back, ranked by effect. The insensitive ones (the ones to loosen) are missing unless `top` is about 94, and nothing says which sizes hit TOR's limits (DLR/DLT at the 0.02 floor, DLF at 10). DLR S5 shows a −0.072 change against a 0.01 target, which reads as a contradiction. | Return a `budget` list of every variable tolerance: default value, sized value and an `at_limit` flag. Ideally make it in a form `set_tolerances` accepts directly. |
| 7 | **Monte Carlo's nominal and focus differ from TOR's and the session's.** | MC nominal on axis was 0.440 against 0.476 from TOR and `get_mtf`. MC deletes the PIM solve and refocuses with AUT's default error function on THI S11, while TOR used `DLZ S12`. The 3 percentage points are visible only if you compare. MC also warned that default apertures can change under perturbation, but no tool sets clear apertures on all surfaces at once. | Show the session's nominal next to MC's. Offer the image defocus (S12) as a compensator to match TOR's `CMP`, and say which error function compensates. Offer to freeze current semi-diameters as user apertures before MC. |
| 8 | **`set_tolerances` doc string misleads on units and contents.** | It says "radians for tilts", but TRX/TRY are TIR in lens units (default 0.025 mm); only BTX/BTY are radians. It lists "irregularity" among the defaults, but CODE V generated CYD/CYN, and RLX/RLY rolls with `R`, which are not mentioned. TOR prints `RLY S8..7` where `list_tolerances` gives S7..8. | Fix the doc string. Add a `units` field per row in `list_tolerances`. Normalise range order. |
| 9 | **No edge thickness anywhere.** | `evaluate("(ETY S1..2)")` returned "Invalid data". I computed the edge thicknesses from sags by hand: the last element sat exactly at MNE 1.0 mm. Nothing flagged the front element's clear diameter growing from 56 to 66 mm. | Add edge thickness (and sag at the clear aperture) to `get_surface_table`, or add a manufacturability check (edges, MNE margin, diameter growth relative to a snapshot). |
| 10 | **Glass names lose their catalogue.** | `get_surface_table` and `set_surface` read back `F15`, `STIM5` and `HF2`, while `search_glass` shows HF1 exists in both NHG and CDGM. | Return `NAME_CATALOG`, as `set_surface` accepts. |
| 11 | **`search_glass` availability cannot be compared across catalogues.** | Codes 0 "Preferred", 1 "Standard glass", 10 "Highest frequency melt" and 23 "Frequent production" mean similar things, and ranking ignores them. | Add a normalised tier (preferred / standard / inquiry / discontinued) and optionally rank by it. |
| 12 | **The same lens warnings repeat on every restore, inverse TOR and MC.** | Four or five discontinued-glass and OHARA temperature (ATP) warnings came back on each `restore_snapshot`, `tolerance_analysis` (inverse) and `monte_carlo`. That buries real warnings, such as the aperture one. | Report lens-level notices once per lens in a separate `lens_notices` field, and remove them from `warnings`. |
| 13 | **`strehl_psf` comes back without a flag when the PSF grid is overfilled.** | Warnings said up to 48% of the energy was at the grid edge, yet values like 0.006 were returned plainly. The best-focus call also computed a PSF (and warned) without returning a Strehl. | Mark `strehl_psf_reliable: false` for fields the grid warning names, or enlarge the grid automatically. Skip the PSF when `best_focus` is true. |
| 14 | **A glass swap on two elements takes one `set_surface` per surface.** | Six calls for three candidates. Minor. | Accept a list of surfaces, or add `replace_glass(old, new)`. |
| 15 | **Polychromatic wavefront reports `wavelength_nm: 546.09`.** | That is not one of the system's wavelengths (656 / 588 / 486); the system reference is 587.6. Unexplained. | Say in the note which reference wavelength the waves are counted in, and why. |

What worked well:

- `optimize` named every variable before and after, gave a per-cycle history and
  snapshotted automatically, so passes could be compared and rolled back.
- `set_tolerances` read every change back.
- TOR's per-field sensitivities, with the compensator moves, pointed straight at
  the right elements.
- `monte_carlo` gave a clear per-field spread and yield, and put the lens back
  afterwards.
- The licence was released at the end with `stop_session`.

## What changed after the trial

The top six friction points were fixed the same day, each checked live:

- **1, warnings one call late.** CODE V hands over a call's last event only
  when the next request arrives. The engine now makes a cheap request
  (`EvaluateExpression`) before collecting a call's events. That request
  clears `CommandOutput`, so the engine keeps a copy of a finished long
  command's listing for the tools that parse it. The wavefront call now
  carries all three PSF warnings and the next tool none.
- **2, qualifiers and partial changes.** `set_tolerances` and
  `delete_tolerances` take `qualifiers` (`R`, `Zk`, `Ck`, `V`/`F`,
  `L'abc'`), match on them in read-back, and flag an unqualified entry that
  sits beside a qualified row. Both are all or nothing: the lens is saved first
  and put back if any command is rejected or any read-back differs. The trial's
  `run_command` is now `set_tolerances(... qualifiers="R")`.
- **3, equality constraints.** Met within 1e-4 relative, with the deviation
  on every row.
- **4, early stops.** `optimize` returns AUT's closing message
  (`stopped_because`), the last cycle's gain, a rerun hint when AUT stopped on
  its 5% improvement rule while still gaining, AUT's thickness-limit
  violations, and a `min_improvement` option (IMP).
- **5, worst field.** Now the poorest value with tolerances, direction-aware;
  the largest change is `largest_change_field`.
- **6, inverse budget.** Inverse mode returns `budget`: every tolerance with
  its sized value, the lens's value, its worst change and `limited` where the
  size sits at a limit, each with an `entry` that `set_tolerances` takes.
- **8, units.** Tool descriptions give each type's units; `list_tolerances`
  rows carry `units`, and ranges are listed low to high everywhere.

Still open: 7 (Monte Carlo's focus and nominal), 9 (edge thickness), 10–15.

## Summary

The trial covered review, optimization, a glass change and tolerancing with
**one `run_command`**, which meets the Phase 2 bar.

The two highest-ranked fixes are about trust and coverage:

- **Trust.** Warnings land in the following call (1).
- **Coverage.** The tolerance tools lack qualifiers and leave partial state on
  failure (2). That was the cause of the one `run_command`.

Then come the tool's own judgements:

- **`optimize`.** Equality constraints are called "not met" at 10⁻⁵ relative
  error (3), and runs stop early with no reason (4).
- **`tolerance_analysis`.** The worst field is ranked by change instead of
  performance (5). Inverse mode returns only the top tolerances, not the draft
  budget (6).
- **`monte_carlo`.** Its focus and nominal differ from TOR's and the session's (7).

Smaller issues: unit and content errors in the tolerancing doc string (8), no
edge-thickness read-out (9), glass names without catalogue (10), availability
tiers that cannot be compared across catalogues (11), repeated lens warnings (12),
unflagged unreliable PSF Strehl (13), one surface per glass swap (14), and an
unexplained wavefront wavelength (15).
