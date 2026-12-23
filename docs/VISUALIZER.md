# Visualizer and dark theme spec

Reference: `docs/visualizer-reference.png`. A glowing wireframe sphere that ripples and deforms, thin bright lines over a faint cloudy fill, soft bloom, dark background. The default palette (no cover) reproduces it in cyan. With a cover, the same orb takes the cover's colours and mood, and moves with the music.

## Orb
- Geometry: icosphere (`IcosahedronGeometry(1, detail)`), converted to non-indexed with a barycentric attribute. Detail by quality: Low 24, Medium 48, High 80, Ultra 128.
- Two draws of the same displaced geometry, both `AdditiveBlending`, `depthWrite: false`, `DoubleSide`:
  1. **Lines**: fragment shader draws edges from barycentrics with `fwidth` anti-aliasing. Width 0.6-1.6 px (vibe contrast). Brightness rises with fresnel.
  2. **Fill**: same mesh, alpha 0.04-0.09, so the inside reads as a soft cloud like the reference.
- Vertex shader displacement along the normal (3D simplex noise, stegu/Ashima MIT GLSL):
  `d = fbm(p * uFreq + uTime * uSpeed, 2-3 octaves) * uAmp + uBass * 0.12 + ripples + uPunch`
- Ripples: up to 8 live ripple sources (uniform array). Each onset above threshold spawns one at a random point on the sphere: `r = A * sin(k * geodesicDist - w * age) * exp(-age / 0.6)`. Strong onsets spawn larger ones.
- Downbeat punch: `uPunch` jumps to 0.04, eases out over 120 ms. Beat 1 of a phrase: 0.07.
- Rotation: one full turn every 16 bars, locked to beat phase (so motion breathes with tempo), slight axial tilt drift.
- Recompute normals in the shader from neighbour offsets (finite difference on the noise), so fresnel stays right on a lumpy surface.

## Sound mapping
All inputs are telemetry from CONTRACTS section 4. Smooth per input with frame-rate independent exponential smoothing: `x += (target - x) * (1 - exp(-dt / tau))`, tau attack 15 ms, release 180 ms (bass release 250 ms).
| Input | Drives |
|---|---|
| bass | radial size (+12% max), bloom strength (+30%) |
| mid | noise amplitude `uAmp` |
| high | fine noise octave strength, line sharpness, particle sparkle |
| onset | spawns ripples |
| beat.phase, is_downbeat | punch, rotation lock, particle bursts |
| energy (track curve) | base amplitude and particle count (calm intro vs peak hook) |
| bpm | `uSpeed` scale so idle motion matches tempo |
| crossfade, transition.progress | palette and vibe blend between decks |
| rms near 0 (silence, brake) | orb settles to a slow breathing idle |

## Colour
- From `Palette.roles`: `uCore` (body), `uEdge` (line highlights, fresnel rim), `uGlow` (bloom tint), `uAccent` (particles), `uShadow` (background tint).
- Line colour = `mix(uCore, uEdge, pow(fresnel, 2))`. Fill = `uCore` at fill alpha.
- Blend palettes in **OKLab**, never RGB, so crossfades don't go muddy grey. During a transition, `t = smoothstep(0.35, 0.65, transition.progress)`. Hard cuts (drop on 1/4) snap on the downbeat with an 80 ms white-hot flash.
- Contrast guard (also used by job D and the UI): line, glow and accent (particle) colours need OKLab L >= 0.72 on the dark background; raise L, keep hue, clamp chroma to stay in sRGB gamut.

## Palette (job D implements, viz consumes)
1. Downscale cover to 128 px, convert to OKLab, k-means k = 6 (k-means++ init, fixed seed).
2. Drop clusters with L < 0.12 or L > 0.96 unless they cover > 60% of the image (then it's the point of the cover; keep it as shadow or edge).
3. Rank by `chroma * sqrt(weight)`. core = top, edge = lightest of the top 3 after the contrast guard, glow = second hue at least 40 degrees from core if one exists, else core shifted 20 degrees, accent = highest chroma left, shadow = darkest cluster with L capped at 0.18.
4. Monochrome cover (max chroma < 0.04): keep its lightness structure, and give the song its own tint: the default palette's core/edge/glow/accent with their hue rotated in OKLab, lightness and chroma kept as far as sRGB allows. If at least 0.5% of the pixels are clearly coloured (chroma > 0.08), use their dominant hue, so small red lettering gives a red orb. Otherwise take a hue from the track id, stable forever and spread evenly round the wheel, so songs sharing a cover still differ. `is_monochrome = true`.
5. No cover: default palette matching the reference: core `#5FD6E6`, edge `#D8FBFF`, glow `#7FE9F5`, accent `#A9F3FF`, shadow `#0B1E24`.

## Vibe
Computed from the cover (0..1 each): brightness = mean L; saturation = mean chroma / 0.25 clamped; warmth = share of pixels with hue in red-orange-yellow; contrast = L std-dev / 0.3 clamped; texture = Sobel edge density at 128 px.

## Vibe mapping
| Vibe | Visual |
|---|---|
| saturation | bloom strength 0.6 to 1.4 |
| brightness | exposure and background lift |
| contrast | line width 0.6 to 1.6 px, fill alpha inverse |
| texture | noise frequency `uFreq` 1.2 to 3.5 (busy covers make a rougher orb) |
| warmth | noise speed and ripple sharpness (warm = punchier, cool = smoother and floatier like the reference) |
Blend vibe with the same OKLab transition timing as colour.

## Post
pmndrs `postprocessing` EffectComposer, half-float buffers:
- Bloom (mipmap blur): luminance threshold 0.15, smoothing 0.3, intensity from vibe and bass, radius 0.7. Tint via the glow colour in the line shader rather than a colour pass.
- Vignette (darkness 0.55), subtle noise/grain (opacity 0.03), SMAA.
- Tone mapping ACES Filmic, exposure from vibe brightness.

## Background
- Base `#07080B`. Radial gradient behind the orb toward `uShadow` at 25% strength, so the scene picks up the cover's darkest tone like the teal fog in the reference.
- Optional (toggle, default on): the cover art blurred 80 px, scaled to cover, at 6% opacity, slowly drifting.

## Particles
1,500 to 6,000 points (by quality), additive, size by distance, colour `uAccent`, orbiting in a loose shell at radius 1.3 to 2.2. Downbeat at energy > 0.7 sends a burst outward that falls back over 1 bar. Highs add twinkle.

## Transitions (wave 1 part, job G)
- Blend transitions (bass_swap, filter_fade, echo_out): colour and vibe glide over the middle of the transition; on the bass swap bar the orb does one deep pulse.
- Drop on 1 / 4: snap with flash on the exact downbeat.
- Filter fade: line brightness follows the filter sweep (darker as the filter closes).

## Wild move visuals (wave 2, job I)
| Event | Visual |
|---|---|
| backspin | orb spins backwards fast following the reverse envelope, lines smear (motion trail pass), snap to the new palette on the 1 |
| brake | time scale eases to 0 with the audio, orb freezes and dims, the slam re-ignites it with a flash |
| stutter | displacement freezes and repeats in step with the roll length; outline strobes at each repeat |
| echo | 3 fading ghost orbs expand outward per echo tap |
| acapella_over_beat | fill alpha drops, lines thin, the incoming palette creeps in from one side of the sphere |
| double_drop | orb splits into two overlapping shells, one per palette, merging over 2 bars |
| ai_bridge | orb dissolves into particles during the bridge and reforms on the next downbeat |
| tag | quick ring shockwave on the sphere surface |
| riser | orb tightens and brightens over the riser, line width thins, releases in a burst on the hit |
| impact | single hard punch + white rim flash |
| go_crazy | RGB-split glitch + chromatic aberration for 1 bar, ripples doubled |

## Sync
- Clock: keep an offset from the `clock` event (engine_ms vs `performance.now()`). Render at `now - output_latency_ms` by interpolating between the two telemetry samples around that time. Event effects start at their `at_ms` / `starts_at_ms` mapped through the same offset.
- Target: beat flash within ±20 ms of the audible click on the 120 BPM fixture.

## Performance
- Render loop in `requestAnimationFrame` with refs only. No React state updates per frame. Pause when the window is hidden or minimized.
- Quality auto-step: if frame time exceeds the display's frame budget for 2 s, drop one level; try one level up after 30 s of headroom. Manual override in settings.
- Target on RX 6800 XT: High at 2560x1440 at 144 fps. Never below 60 fps on Medium.
- Reuse geometry and materials across tracks; palette changes are uniform updates only. Dispose everything on unmount.

---

## Dark theme and layout (job F)

### Tokens
```
--bg #07080B        --surface #0E1015      --surface-2 #151821
--border #232734    --text #E8EAF0         --text-dim #8B90A0
--danger #FF4D5E    --ok #3DDC97
--accent, --accent-2, --accent-glow   live from palette core/edge/glow (contrast-guarded), 600 ms ease
--radius 14px       --blur 20px            --glass rgba(14,16,21,0.62)
```
Fonts: Inter (UI), JetBrains Mono with tabular numbers for BPM, key, time. Bundle both locally.

### Layout
- Frameless window, 36 px custom title bar (drag region) with app name and engine status dot. Windows caption buttons come from `titleBarOverlay`.
- The visualizer fills the whole window behind everything.
- Glass panels float over it (`--glass` + backdrop blur, 1 px `--border`, soft shadow):
  - **Top centre**: now playing. Cover (64 px, rounded), title, artist, BPM, Camelot key, energy bar, "next mix in 0:42" countdown. Next track as a smaller line under it.
  - **Bottom**: two stacked deck waveforms with beat grid, phrase markers, vocal spans tinted with accent at 25%, playhead, crossfader position line between them.
  - **Right drawer** (toggle Q): queue, requests with votes, playlist match report (missing tracks list).
  - **Bottom-left controls**: play/pause, skip, lock, chaos dial (4-step segmented knob), Go crazy (accent-filled, pulses on the beat when chaos > 0).
  - **Bottom-right**: decision log toggle, settings (library path, playlist URL, quality, background cover toggle).
- Full-screen visualizer mode (F): panels fade out, only a minimal now-playing line at the bottom, panels reappear on mouse move.

### Motion and polish
- 150 to 250 ms ease-out for UI, accent colour 600 ms. Respect `prefers-reduced-motion` (pause particles, no pulses).
- Focus rings in accent. Icons: lucide-react (installed by the lead).
- Empty states: "Point me at your music folder" with a folder picker (`window.dj.pickFolder()`); "Paste a YT Music playlist link to match it against your files".
