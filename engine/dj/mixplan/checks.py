"""The seven checks on a rendered mix. The rules themselves are job H's (transitions/wild/rules.py).

This sorts H's findings under the names in the RecipeCheck contract and adds what H doesn't measure on a
finished mix, including sustained level losses and movement relative to each song's own timing.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from dj.analysis import lyrics
from dj.analysis.stems import hit_times_ms, usual_offset_ms
from dj.contracts import RecipeCheck
from dj.engine import lines, points
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.mixdown import Rendered
from dj.engine.stretch import slice_padded
from dj.engine.tracks import Song
from dj.engine.transitions import Side
from dj.engine.transitions.wild import rules
from dj.mixplan.recipe import Replayed, entered_at, landed_at

NAMES = ("cut_word", "silent_voice", "hole", "off_grid", "key_clash", "two_voices", "clipping")
OFF_GRID_MS = 20.0  # how far hits may move, against the song itself or from one song to the next
FLAM_MS = 25.0
OFF_BAR = 0.2  # beats. Lining up the drums may move a landing by a few hundredths
LISTEN_BEATS = (24, 48)
OVER_DB = 3.0  # the limiter has to push the mix down this much more than it does the songs themselves
STEP_DOWN_DB, STEP_UP_DB = 8.0, 12.0  # a bar each side of the drop. A drop is meant to be louder
OPENING_S = 2.0
BASS_CUT_DB, BASS_CUT_HZ = -6.0, 60.0  # from here on a clip has its bass turned down on purpose


@dataclass(frozen=True)
class Verdict:
    checks: list[RecipeCheck]
    opening_db: float  # the first two seconds of the new song against its usual level, the worse of two bands
    carry: int = 0  # bars of old drums over the drop that would fill the hole in it
    facts: rules.Facts | None = None  # for ear.ear_score

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failed(self) -> str:
        return "; ".join(f"{c.name}: {c.note}" for c in self.checks if not c.ok)


def _name(problem: rules.Problem) -> str:
    if problem.rule == 1:
        return "cut_word"
    if problem.rule == 9:
        return "silent_voice"
    if problem.rule == rules.PITCH:
        return "key_clash"
    if problem.rule == 3 or problem.what.startswith("both voices"):
        return "two_voices"  # one song owns the voice and one the bass
    return "hole"


def _starts_with_the_file(problem: rules.Problem, played: Replayed) -> bool:
    """A song played from its first sample can sing at once: there is nothing before it to cut off."""
    if problem.rule != 1:
        return False
    made, side = played.made, played.ctx.in_
    # H samples the voice every STEP. Only the very first observation of the
    # clip can be a file start. A cue at zero with an offset clip isn't one.
    for clip in made.plan.clips:
        if clip.deck != "b" or clip.fn or clip.source not in ("mix", "vocals"):
            continue
        start = side.cue_s + clip.src * 60 / side.bpm
        elapsed = made.tempo.seconds(problem.beat) - made.tempo.seconds(clip.at)
        if round(start * SR) == 0 and -1e-7 <= elapsed < rules.STEP:
            at, gain = zip(*clip.gain, strict=True)
            if np.interp(clip.at, at, gain) <= rules.ON:
                continue
            # Never excuse an outgoing cut on the same beat.
            old = played.ctx.out
            words = lines.heard(lyrics.load(old.track_id), old.analysis)  # as rules.check reads it
            if words is None:
                return False
            voice = rules._look(made.plan, old, "a", words)
            return not any(
                p.beat == problem.beat for p in rules._edges(voice, words, made.plan, "a", 60 / old.bpm)
            )
    return False


def _veto_name(what: str) -> str:
    if "voices" in what or "bassline" in what:
        return "two_voices"
    words = ("breath", "sentence", "inside a line", "voice cut")
    return "cut_word" if any(s in what for s in words) else "hole"


def judge(name: str, played: Replayed, old: Song, new: Song) -> Verdict:
    """Every check on a finished mix, in the order of NAMES."""
    made, ctx, plan = played.made, played.ctx, played.made.plan
    opening = opening_db(played, new)
    if not np.isfinite(made.audio).all():
        broken = [RecipeCheck(name=n, ok=False, value=None, note="invalid samples") for n in NAMES]
        return Verdict(broken, opening)

    size = len(made.audio)
    heard = rules.Layers(
        made, played.outgoing, made.audio - played.outgoing, slice_padded(old.audio, made.a_from, size),
        slice_padded(new.audio, made.b_to - size, size), (old.audio, new.audio),
    )  # fmt: skip
    found: dict[str, list[str]] = {key: [] for key in NAMES}
    values: dict[str, float | None] = dict.fromkeys(NAMES, 0.0)
    problems = rules.check(plan, ctx, heard, name)
    # A coincident second edge could be a different cut. Keep ambiguous findings.
    edges = [p.beat for p in problems if p.rule == 1]
    problems = [
        p for p in problems if edges.count(p.beat) != 1 or not _starts_with_the_file(p, played)
    ]
    for problem in problems:
        found[_name(problem)].append(f"{problem.what} (beat {problem.beat:.1f})")
    # The gate the live engine holds every mix against, so nothing is kept that it would throw out.
    fault = rules.veto(made, ctx, old.audio, new.audio, played.outgoing, name)
    if fault:
        key = _veto_name(fault.what)
        if not any(note.startswith(fault.what) for note in found[key]):
            found[key].append(fault.what)
    if not points.room(new.duration_s, max(landed_at(made, ctx), entered_at(made, ctx)), made.b_to / SR):
        found["hole"].append("too little music after the landing")

    for key in ("cut_word", "silent_voice", "two_voices"):
        values[key] = float(len(found[key]))
    unread = [side.track_id for side in (ctx.out, ctx.in_) if lyrics.load(side.track_id) is None]
    if unread:
        for key in ("cut_word", "silent_voice", "two_voices"):
            values[key] = None
            if not found[key]:
                found[key].append(f"can't be measured: no lyrics for {', '.join(unread)}")

    found["hole"] += _losses(heard, name)
    step = _step_db(made)
    if not -STEP_DOWN_DB <= step <= STEP_UP_DB:
        found["hole"].append(f"level step of {step:+.1f} dB at the drop")
    gaps = [p.seconds for p in problems if p.rule == 8]
    values["hole"] = round(max(gaps, default=0.0), 2)

    values["off_grid"], late = _off_grid(heard, played, old, new)
    found["off_grid"] += late
    values["key_clash"] = float(len(found["key_clash"]))
    values["clipping"], over = _clipping(heard)
    found["clipping"] += over

    checks = [
        RecipeCheck(name=key, ok=not found[key], value=values[key], note="; ".join(found[key][:3]))
        for key in NAMES
    ]
    facts = rules.facts(made, ctx, old.audio, new.audio, played.outgoing, name)
    return Verdict(checks, opening, fault.carry if fault else 0, facts)


def _losses(heard: rules.Layers, name: str) -> list[str]:
    """Beyond veto: 12 dB sustained for half a second, and integrated two-bar losses
    even across the landing or on the incoming side. Brief hits can hide either in rules.losses.
    """
    from scipy.signal import butter, sosfilt

    made = heard.both
    plain = np.concatenate((heard.plain_a[:made.land], heard.plain_b[made.land:]))
    high = butter(4, 300, "highpass", fs=SR, output="sos")
    hop = SR // 50
    count = len(plain) // hop
    zero = made.tempo.seconds(made.plan.start)
    times = np.arange(count + 1) * hop / SR + zero
    beats = np.array([made.tempo.beat(t) for t in times])
    solo = np.zeros(count, dtype=bool)
    if name in ("fake_drop", "reverse_swell"):
        solo = (beats[:-1] >= made.plan.land - BAR) & (beats[:-1] < made.plan.land)

    def power(x: np.ndarray) -> np.ndarray:
        return np.square(x[:count * hop].reshape(count, -1), dtype=np.float64).mean(axis=1)

    # Where the move took the bass out itself, the full band says nothing the upper one doesn't.
    exempt = {"full": solo | _bass_out(made, times[:-1]), "above 300 Hz": solo}
    notes = []
    for label in ("full", "above 300 Hz"):
        audio = made.audio
        if label != "full":
            audio, plain = (sosfilt(high, x, axis=0) for x in (audio, plain))
        level, reference = power(audio), power(plain)
        # Half-second windows every 20 ms. Compare energy, so gaps between
        # individual hits don't interrupt a sustained loss.
        window = np.ones(25)
        actual, own = (np.convolve(p, window, "same") for p in (level, reference))
        db = 10 * np.log10((actual + 1e-12) / (own + 1e-12))
        for left, _right in rules._runs((db < -12) & ~exempt[label], 25):
            notes.append(f"{label} hole at beat {beats[left]:.1f}")
            break
        # Also compare every two-bar interval directly, including ramps.
        ends = np.searchsorted(beats, beats + 2 * BAR)
        start = np.flatnonzero(ends <= count)
        end = ends[start]
        deficit = np.r_[0, np.cumsum(reference * 10**-0.6 - level)]
        skip = np.r_[0, np.cumsum(exempt[label])]
        low = (deficit[end] - deficit[start] > 1e-9) & (skip[end] == skip[start])
        if low.any():
            notes.append(f"{label} loss over 6 dB for two bars at beat {beats[start[low][0]]:.1f}")
    return notes


def _bass_out(made: Rendered, times: np.ndarray) -> np.ndarray:
    """Which moments of the plan have no clip on either deck that brings its song's bass."""
    bass = np.zeros(len(times), dtype=bool)

    def lane(points: tuple[tuple[float, float], ...]) -> np.ndarray:
        at, values = zip(*points, strict=True)
        return np.interp(times, [made.tempo.seconds(beat) for beat in at], values)

    for clip in made.plan.clips:
        # A whole song through a function is a swell or a throw. A bass stem through one is still a bass.
        if clip.source not in ("mix", "bass") or (clip.source == "mix" and clip.fn is not None):
            continue
        begin, end = made.tempo.seconds(clip.at), made.tempo.seconds(clip.at + clip.beats)
        full = (times >= begin) & (times < end) & (lane(clip.gain) > rules.ON)
        if clip.low_db:
            full &= lane(clip.low_db) > BASS_CUT_DB
        for sweep in clip.sweeps:
            if sweep.kind == "hpf":
                full &= (lane(sweep.wet) < 0.5) | (lane(sweep.hz) < BASS_CUT_HZ)
        bass |= full
    return ~bass


def _step_db(made: Rendered) -> float:
    """How much louder the bar after the drop is than the bar before it."""
    size = round(BAR * 60 / made.tempo.bpm_after(made.plan.land) * SR)

    def power(x: np.ndarray) -> float:
        return float(np.mean(np.square(x, dtype=np.float64))) + 1e-9 if len(x) else 1e-9

    before, after = made.audio[max(0, made.land - size) : made.land], made.audio[made.land :][:size]
    return 10 * float(np.log10(power(after) / power(before)))


def _usual_offsets(audio: np.ndarray, beat_ms: float, first_ms: float) -> list[float]:
    """How late a song's hits usually sit against its beat, within each of LISTEN_BEATS of the change.

    Time 0 is the change, before or after it. One stretch can have only snares or only swung hats near a beat,
    so there are two. Empty when there are too few hits.
    """
    hits = np.asarray(hit_times_ms(audio, SR), dtype=np.float64) + first_ms
    found = []
    for beats in LISTEN_BEATS:
        near = hits[(hits >= -beats * beat_ms) & (hits < beats * beat_ms)]
        found.append(usual_offset_ms(near - np.round(near / beat_ms) * beat_ms, least=4))
    return [offset for offset in found if offset is not None]


def _own_offsets(played: Replayed, old: Song) -> list[float]:
    """The old song just before the mix."""
    side = played.ctx.out
    beat = 60_000 / side.bpm
    first = max(0, round((side.cue_s - max(LISTEN_BEATS) * beat / 1000) * SR))
    return _usual_offsets(
        old.audio[first : round(side.cue_s * SR)], beat, (first / SR - side.cue_s) * 1000
    )


def _displaced(made: Rendered, deck: str, side: Side) -> list[tuple[float, float]]:
    """(plan beat, ms late) of drum and full-mix clips that miss their own deck's beat line.

    The line is the song's own: from its cue for the old song, back from where it plays on for the new one.
    A clip may jump by whole steps along it (loops, rolls), and one that keeps its own speed while the plan
    is at another tempo only meets it at one end. Swing and early hits move with the song, so they pass.
    """
    plan, tempo = made.plan, made.tempo
    beat_ms = 60_000 / side.bpm
    if deck == "a":
        cue_beat, nudge = 0.0, 0.0
    else:
        cue_beat = plan.tail_end
        nudge = (made.b_to / SR - side.cue_s) * side.bpm / 60  # song beats from the cue at tail_end
    found = []
    for clip in plan.clips:
        if clip.deck != deck or clip.fn is not None or clip.source not in ("mix", "drums"):
            continue
        if max(gain for _, gain in clip.gain) <= rules.ON:
            continue
        end = clip.at + clip.beats
        seconds = tempo.seconds(end) - tempo.seconds(clip.at)
        length = clip.beats * side.fold if clip.follow else seconds * side.bpm / 60
        misses = []
        for at, src in ((clip.at, clip.src), (end, clip.src + length)):
            # The coarsest step this edge is on: a wide one can't mistake a late clip for an early one.
            step = next((s for s in (0.5, 0.25, 0.125) if abs(at / s - round(at / s)) * s < 0.01), None)
            if step is not None:
                step *= side.fold
                miss = src - nudge - (at - cue_beat) * side.fold
                misses.append((miss - round(miss / step) * step) * beat_ms)
        worst = min(misses, key=abs, default=0.0)
        if abs(worst) > OFF_GRID_MS:
            found.append((clip.at, worst))
    return found


MS = SR // 1000
REACH_MS = 100
ALIKE = 0.6  # correlation from which a match says where the drums are
COVER = 0.75  # of a window that has to have the song's drums in it


def _envelope(audio: np.ndarray) -> np.ndarray:
    """Level per ms between 1.5 and 8 kHz, where drum hits have their edges."""
    from scipy.signal import butter, sosfilt

    band = butter(2, (1500, 8000), "band", fs=SR, output="sos")
    mono = (audio[:, 0] + audio[:, 1]) * 0.5
    level: np.ndarray = np.abs(sosfilt(band, mono))[: len(audio) // MS * MS].reshape(-1, MS).mean(axis=1)
    return level


def _reference(made: Rendered, deck: str, side: Side, audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the untouched song's envelope laid out as the plan says, which ms have its drums in them).

    Follows every loop and tempo change clip by clip. The deck trace won't do: a vocal or an instrument
    can overwrite it. Clips made by a function have no way back to the song, so they aren't in it.
    """
    plan, tempo = made.plan, made.tempo
    zero = tempo.seconds(plan.start)
    ref = np.zeros(len(made.audio) // MS)
    drums = np.zeros(len(ref), dtype=bool)
    for clip in plan.clips:
        if clip.deck != deck or clip.fn is not None or clip.source not in ("mix", "drums"):
            continue
        begin = tempo.seconds(clip.at)
        first = max(0, round((begin - zero) * 1000))
        end = min(len(ref), round((tempo.seconds(clip.at + clip.beats) - zero) * 1000))
        if first >= end:
            continue
        times = zero + np.arange(first, end) / 1000
        gain = np.interp(times, [tempo.seconds(b) for b, _ in clip.gain], [g for _, g in clip.gain])
        elapsed = times - begin
        if clip.follow:
            knots = np.r_[times[::10], times[-1] + 0.001]
            beats = np.interp(times, knots, [tempo.beat(t) for t in knots])
            elapsed = (beats - clip.at) * side.fold * 60 / side.bpm
        source = side.cue_s + clip.src * 60 / side.bpm + elapsed
        frame = round(source[0] * SR)
        size = round((source[-1] - source[0]) * 1000) + 2
        own = _envelope(slice_padded(audio, frame, size * MS))
        ref[first:end] += gain * np.interp((source * SR - frame) / MS, np.arange(size), own)
        drums[first:end] |= gain > rules.ON
    return ref, drums


def _lags(made: Rendered, audio: np.ndarray, reference: tuple[np.ndarray, np.ndarray]) -> dict[int, int]:
    """Start of each bar, every two beats, in ms -> how late the render is against the untouched song.

    Bars without a clear match are left out: too few of the song's own drums, or too much on top of them.
    """
    heard = _envelope(audio)
    ref, drums = reference
    padded = np.pad(ref, REACH_MS)
    tempo, plan = made.tempo, made.plan
    zero = tempo.seconds(plan.start)
    first = plan.land - BAR / 2 * np.floor((plan.land - plan.start) / (BAR / 2) + 1e-6)
    found = {}
    for beat in np.arange(first, plan.tail_end - BAR + 1e-6, BAR / 2):
        start = round((tempo.seconds(beat) - zero) * 1000)
        end = min(len(ref), round((tempo.seconds(beat + BAR) - zero) * 1000))
        q = heard[start:end]
        if len(q) < 2 * REACH_MS or drums[start:end].mean() < COVER:
            continue
        q = q - q.mean()
        region = padded[start : end + 2 * REACH_MS]
        spans = np.lib.stride_tricks.sliding_window_view(region, len(q))
        norm = np.sqrt(spans.var(axis=1) * len(q) * (q @ q)) + 1e-10
        score = np.correlate(region, q, mode="valid") / norm
        best = int(score.argmax())
        if score[best] > ALIKE:
            found[start] = REACH_MS - best
    return found


def _off_grid(
    heard: rules.Layers, played: Replayed, old: Song, new: Song
) -> tuple[float | None, list[str]]:
    """(how far the hits move against the beat during or after the change in ms, what is wrong)."""
    made, ctx, plan = played.made, played.ctx, played.made.plan
    notes = []
    for song, side in ((old, ctx.out), (new, ctx.in_)):
        if side.cue_s not in points.phrase_starts(song.analysis):
            notes.append(f"{song.id} cue is not a phrase start")
    bpms = [bpm for _, bpm in plan.tempo]
    low, high = min(bpms[0], bpms[-1]) * 0.98, max(bpms[0], bpms[-1]) * 1.02
    if any(not low <= bpm <= high for bpm in bpms):
        notes.append("the tempo leaves the range between both songs and comes back")

    # The landing has to be on the grid of the new song too, and the drop on one of its bar lines.
    drop_s = made.b_to / SR - (plan.tail_end - plan.peak) * 60 / ctx.in_bpm
    bar = new.grid.bar_position(new.grid.beat_at(drop_s))
    if min(bar, BAR - bar) > OFF_BAR:
        notes.append(f"the drop is {min(bar, BAR - bar):.2f} beats from a bar line of the new song")

    zero = made.tempo.seconds(plan.start)
    bpm = plan.tempo[-1][1]
    beat = 60_000 / bpm
    since = plan.land if plan.tempo[-1][0] <= plan.land + 1e-6 else plan.tail_end  # once the tempo is steady
    first = round((made.tempo.seconds(since) - zero) * SR)
    frames = round(max(LISTEN_BEATS) * beat / 1000 * SR)
    # A riff played on a voice or a melody has hits of its own. The song under it says where the beat is.
    riff = any(
        c.fn is not None and c.source != "drums" and c.at + c.beats > since
        and made.tempo.seconds(c.at) < made.tempo.seconds(since) + frames / SR
        for c in plan.clips
    )  # fmt: skip
    after = new.audio[made.b_to : made.b_to + frames]
    audio = np.concatenate(((heard.plain_b if riff else heard.b)[first:], after))[:frames]
    # The cue's distance from the song's own beat is known exactly, however far it is. Only what the hits
    # do around that beat has to be measured. Further on in the file means early.
    ahead = (bar - round(bar)) * beat
    theirs = [offset - ahead for offset in _usual_offsets(audio, beat, ahead)]
    ours = _own_offsets(played, old)
    late = None
    if not ours:
        notes.append("can't be measured: too few hits before the change")
    elif not theirs:
        notes.append("can't be measured: too few hits near a beat after the landing")
    else:
        late = round(min((b - a for a in ours for b in theirs), key=lambda apart: abs(apart)), 1)
        if abs(late) > OFF_GRID_MS:
            notes.append(f"hits move {late:+.0f} ms against the beat over the landing")

    # Each song against itself. The other song or an even grid would fail swing, fills and early snares.
    a = _lags(made, heard.a, _reference(made, "a", ctx.out, old.audio))
    b = _lags(made, heard.b, _reference(made, "b", ctx.in_, new.audio))
    if any(abs(a[i] - b[i]) > FLAM_MS for i in a.keys() & b.keys()):
        notes.append("both songs' drums are out of time within a bar")
    for deck, side, lags in (("a", ctx.out, a), ("b", ctx.in_, b)):
        misses = _displaced(made, deck, side)
        if misses:
            beat, miss = max(misses, key=lambda one: abs(one[1]))
            # Playing from further on in the file is hearing the hits early.
            notes.append(f"deck {deck} is {-miss:+.0f} ms off its own beat at beat {beat:.1f}")
        worst = max([*map(float, lags.values()), *(-miss for _, miss in misses)], key=abs, default=0.0)
        if max(map(abs, lags.values()), default=0) > OFF_GRID_MS:
            notes.append(f"deck {deck} hits move {max(lags.values(), key=abs):+d} ms from the untouched song")
        if late is not None and abs(worst) > abs(late):
            late = round(worst, 1)
    return late, notes


def _peak(audio: np.ndarray) -> float:
    return float(np.abs(audio).max(initial=0.0))


def _clipping(heard: rules.Layers) -> tuple[float, list[str]]:
    """dB the mix peaks over what the limiter gets from the songs by themselves."""
    alone = max(1.0, _peak(heard.plain_a), _peak(heard.plain_b))
    over = 20 * float(np.log10(max(_peak(heard.both.audio), 1e-6) / alone))
    note = [f"peaks {over:.1f} dB over the songs themselves"] if over > OVER_DB else []
    for channel in heard.both.audio.T:
        peak = np.abs(channel).max(initial=0.0)
        if peak == 0:
            continue
        flat = (channel[1:] == channel[:-1]) & (np.abs(channel[:-1]) == peak)
        if np.count_nonzero(flat[1:] & flat[:-1]) >= 3:
            note.append("flattened peaks")
            break
    return round(over, 1), note


def opening_db(played: Replayed, new: Song) -> float:
    """How full the first two seconds after the landing are, against the new song's usual level.

    Everything heard counts, old drums too. Also above 300 Hz, which is all a phone plays.
    """
    from scipy.signal import butter, sosfilt

    made = played.made
    size = round(OPENING_S * SR)
    first = made.audio[made.land : made.land + size]
    first = np.concatenate((first, new.audio[made.b_to : made.b_to + size - len(first)]))
    usual = new.audio[made.b_to : made.b_to + 60 * SR]
    high = butter(4, 300, "highpass", fs=SR, output="sos")

    def power(x: np.ndarray) -> float:
        return float(np.mean(np.square(x, dtype=np.float64))) + 1e-9

    pairs = ((first, usual), (sosfilt(high, first, axis=0), sosfilt(high, usual, axis=0)))
    return round(min(10 * float(np.log10(power(a) / power(b))) for a, b in pairs), 1)
