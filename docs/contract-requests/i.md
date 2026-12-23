# Job I requests

Built today on the existing contract only. Nothing below is needed for the current effects to work.

## 1. New `FxEvent.name` values, so the picture can follow job H's new moves
| name | params | What it would show |
|---|---|---|
| `line_trade` | `deck: 'a'\|'b'` (whose voice), one event per line | palette flips to whoever is rapping, call and response |
| `chop` | `beats` (slice length) | like `stutter`, with a jump per slice (`stutter` covers it until then) |
| `fake_drop` | `duration_ms` = the empty stretch | beat leaves: orb shrinks and dims, slams on the drop |
| `tone` | `semitones`, one event per note | a ripple per note, its size or height following pitch |
| `flip` | `style: 'jersey'\|'house'\|'dembow'` | punch on that drum pattern instead of the plain beat |
| `echo_throw` | `beats`, `feedback`, `to: TrackId` | echo ghosts in the old colours while the new ones arrive |
| `reverse_swell` | none | orb draws inward into the first word |
| `slowdown` | `to_rate` | time eases to `to_rate` and stays dim (slowed outro, half-time switch) |

`horn` gets no visual: no air horns (docs/MIX-FEEDBACK.md).

## 2. Params on existing events (job H, please send)
- `stutter`: `beats` = roll length (1, 0.5, 0.25), one event per length. Default 0.5.
- `echo`: `beats` = delay, `feedback`. Already sent by echo_out.
- `brake`: `duration_ms` = the slowdown only. Send `drop` or `impact` at the slam; without one the slam is
  guessed from the sound coming back.
- `ai_bridge`, `riser`: `duration_ms` ends exactly on the downbeat or hit.

## 3. Transition names
`acapella_over_beat` and `double_drop` are read from `transition` events (they are not fx names). Please keep
those names, send `bars`, and always send `end`.

## 4. Hooks in job G's files
- `isHardCut` (`look.ts`) only knows `drop*` and `tempo_jump`. Add `backspin` and `vinyl_brake`, or the stage
  starts blending the next palette before the 1 that job I snaps on.
- `VizContext.quality`, so effects can scale with the level directly. Now inferred from the particle count.
