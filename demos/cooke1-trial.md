# First trial: an agent works through the Cooke triplet

The first real use of the server, on 2 December 2026: a Claude Code session in
this project, with the `codev` server registered from `.mcp.json` and the ask
rules from `.claude/settings.json`. It ran ten prompts of increasing difficulty
against CODE V 2025.03, all starting from the `cv_lens:cooke1` sample lens.

No lens files are included. The starting point ships with CODE V, so every
step can be reproduced from the prompts below on your own install. The numbers
are what the tools returned during the trial.

## The prompts

1. Find three currently available glasses close to N-SF6 and explain the
   trade-offs (no licence needed).
2. How to constrain maximum center thickness in optimization, with the command
   syntax from the manual (no licence needed).
3. Open `cv_lens:cooke1` and summarise it: focal length, f-number, field,
   surface table, stop.
4. RMS spot, RMS wavefront with Strehl, and MTF at 20 and 40 cycles/mm for
   every field. Which field is worst, and why?
5. Set the last air space (before the image) to 30 mm.
6. Make all radii variable, plus the two air spaces between elements.
7. Snapshot the lens, delete surface 4, show the layout, restore the snapshot
   and confirm it is exactly back.
8. Optimize for better image quality at all fields, keeping f/4.5, EFL 50 mm
   and the same glasses, with reasonable thickness limits. Undo it if worse.
9. Save the optimized lens.
10. Replace the middle element's glass with nearby Schott or Ohara
    alternatives, re-optimize each, pick the best, restore the original.

## Optimization (prompt 8)

Variables: all six radii, the five thicknesses between surfaces 1 and 6, and
image defocus; glasses frozen; back focus held by the paraxial image solve.
Constraints: `EFL = 50`, `MXT 6`, `MNT 1`, `MNE 1`, `MNA 0.5`, `MAE 0.5`.

- **Run 1**, default merit function: the error function fell from 207 to 83,
  but the on-axis image got worse (Strehl 0.62 to 0.33). The agent said so
  rather than reporting success.
- **Run 2**, continuing with the on-axis field weighted double: kept, final
  error function 45.94.

| | Field | Original | Optimized |
|---|---|---|---|
| RMS spot diameter (µm) | 0° / 14° / 20° | 8.6 / 46.5 / 40.6 | 6.1 / 37.1 / 19.4 |
| RMS wavefront (waves) | 0° / 14° / 20° | 0.110 / 0.844 / 0.707 | 0.103 / 0.873 / 0.467 |
| On-axis Strehl | 0° | 0.62 | 0.66 |
| MTF at 20 cy/mm, R / T | 14° | 0.40 / 0.42 | 0.42 / 0.36 |
| | 20° | 0.28 / 0.28 | 0.58 / 0.69 |
| MTF at 40 cy/mm, R / T | 20° | 0.00 / 0.17 | 0.05 / 0.31 |

The spot is smaller at every field and the 20° image improved most; the agent
flagged the one real loss, tangential contrast at 14°.

## Glass substitution (prompt 10)

The middle element is F4, which HOYA has discontinued. Each candidate started
from the optimized design, had its glass swapped, and was re-optimized with the
same constraints.

| | F4 (baseline) | N-F2 | S-TIM5 | S-TIM27 | **S-FTM16** |
|---|---|---|---|---|---|
| nd / Vd | 1.617 / 36.6 | 1.620 / 36.4 | 1.603 / 38.0 | 1.640 / 34.5 | 1.593 / 35.3 |
| Error function | 45.94 | 45.61 | 51.86 | 46.25 | **41.16** |
| RMS spot, µm: 0° / 14° / 20° | 6.1 / 37.1 / 19.4 | 5.6 / 37.2 / 19.2 | 9.6 / 37.0 / 21.7 | 6.0 / 36.8 / 18.1 | **4.6 / 33.5 / 17.4** |
| On-axis Strehl | 0.66 | 0.71 | 0.30 | 0.54 | **0.79** |
| Sum of 12 MTF values | 5.95 | 5.97 | 5.74 | 5.88 | **6.21** |

S-FTM16 won on nearly every measure; N-F2 is the drop-in choice if the design
should stay as it is. The original lens was restored and checked surface by
surface afterwards.

## What the agent did well

- Used the typed tools throughout; raw commands only for optimization
  constraints, which have no typed tool.
- Hit the paraxial image solve on prompt 5, explained it, took a snapshot, then
  released it, and pointed out the 13 mm defocus that resulted.
- Did not trust the snapshot restore's own check alone, and compared the whole
  lens itself (prompt 7).
- Reported what got worse as well as what improved, and its caveats (one
  re-optimization per glass, outer elements still on discontinued SK16).

## What it exposed, and what changed

| Found in the trial | Change |
|---|---|
| Strehl read 6×10⁻¹³ at 14°: CODE V's value is the Maréchal formula, meaningless above about 0.1 wave. The agent caught it itself. | `get_wavefront_error` returns `strehl_psf` from the PSF (0.028 at 14°) and gives the Maréchal value only up to 0.15 waves. |
| "Aperture has not been defined" warnings after an edit, caused by the tool's own read-back. | The read-back reports no aperture as `null` and drops that warning. |
| Snapshots in `%TEMP%`, which cleanup can empty. | Data moved to `%USERPROFILE%\codev-mcp` (`%LOCALAPPDATA%` is redirected inside the Claude desktop app, so CODE V cannot see it). |
| No distortion or field-curve numbers; the agent estimated distortion from image heights and described the 20° foci as behind the image plane, which is the wrong way round. | `get_field_aberrations`, with an explicit sign convention: the foci are 0.46 mm (sagittal) and 0.68 mm (tangential) in front of the image surface. |
| The licence seat stayed held for hours. | An idle timeout releases it after 20 minutes and restores the lens on the next call. |

All five have tests in `scripts/`.

The Strehl values in the tables above are from the trial, before the Strehl
change, and are all on-axis. Most are below 0.15 waves RMS, where the Maréchal
approximation holds (for the original lens the PSF gives 0.628 against 0.620).
S-TIM5's on-axis error was 0.174 waves, so its 0.30 is only approximate.
