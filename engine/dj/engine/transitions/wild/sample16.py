"""Sample 16, after its own script (hype2/b5.py). Where two decks can't play it, it says so."""

import os
import random
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d

from dj.analysis.lyrics import REAL
from dj.engine.dsp import CONTROL, SR, sweep
from dj.engine.fx import Groove, ReverseSwell
from dj.engine.grid import BAR
from dj.engine.transitions import AudioFn, Echo, FxContext, Lane, RenderPlan, Sweep, TransitionContext
from dj.engine.transitions.wild import limits
from dj.engine.transitions.wild.base import Choice, Settings, WildMove, exits, rate
from dj.engine.transitions.wild.build import Builder, glide_tempo, in_range
from dj.engine.transitions.wild.keys import kick_hz
from dj.engine.transitions.wild.song import Part, fits_over, snap

PAUSE_S = 0.4  # a pause this long starts a new line
ANSWER_REST = (0.5, 2.0)  # beats from the old line's end to the new voice, for the one to answer the other
ANSWER_LEAD_S = 0.12  # the full song comes in this long before the answering word
# The voice bridge's climb. A stem is "not playing" in a beat under this share of its loud passages.
BREAK = 0.1
NO_BEAT = 0.25  # the new song's drums under this over the first half: it has no beat to bring in yet
RISE_BEATS = 8  # and then what the move adds on top comes up over this long
PART_PEAK = 1.0  # no one part of the climb may peak higher than a song itself can
HOLD_S = 0.02  # how gently a peak is turned down, each side of it
GRUNTS = frozenset({"ah", "ha", "hah", "heh", "hm", "hmm", "huh", "huhh", "mm", "uh", "ugh"})


class BeatJuggle(WildMove):
    """The two beats trade places faster and faster while the new song's singer goes straight through."""

    name = "beat_juggle"
    enabled = False
    min_bars = 10
    edges = (0, 4, 8, 10, 12, 13, 14, 14.5, 15, 15.5, 16)

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:
        drop, fold = drop_after(b, 16), b.side.fold
        if not drop or not in_range(ctx.out.bpm / ctx.in_bpm):
            return None
        src = drop[0]
        first = src - 16 * fold
        enters = snap(b, first, first + 1.5 * fold)
        if not b.sings(enters, src):
            return None
        for way in exits(a, ctx.bars - 4, early=4, late=0):
            if fits_over(b, enters, src, a, way.land, way.land + 16):
                return rate(way.cost), dict(land=way.land + 16, src=src, first=first, enters=enters,
                                            end=way.line.end)
        return None

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, first, fold = s["land"], s["first"], m.fold("b")
        start = land - 16
        m.old_song(s["end"], start)
        for i, (x, y) in enumerate(pairwise(self.edges)):
            if i % 2:
                m.bed("b", start + x, start + y, first + x * fold, gain=((start, 1.05),))
            else:
                m.bed("a", start + x, start + y, start + x, gain=((start, 1.15),))
        # Its hats all the way through tie the two beats together.
        m.add("b", start, 16, first, source="drums", gain=((start, .35),),
              sweeps=(Sweep("hpf", ((start, 5000),)),))
        m.voice("b", start + (s["enters"] - first) / fold, s["enters"], s["src"], gain=1.15, onward=True)
        tail = m.new_song(land, s["src"], None)
        return m.plan(land, tail, "The beats trade places under the new singer")


class VoiceBridge(WildMove):
    """A line starts on the old beat and ends on the new one while the tempo climbs.

    The sample took that line from a third song. With two decks it is one of the old song's own.
    """

    name = "voice_bridge"
    enabled = False
    min_bars = 10

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:
        drop, fold = drop_after(b, 16), b.side.fold
        if not drop or not in_range(ctx.in_bpm / ctx.out.bpm):
            return None
        src = drop[0]
        most = limits.HYPE[self.name].off_key_s
        starts = line_starts(b) if answering() else []  # none: the spots from before the rule
        for way in exits(a, ctx.bars - 4, early=4, late=0):
            found = []
            for line in a.lines:
                length = line.end - line.start
                if a.time(line.start) < 0 or not a.finished(line.end):
                    continue
                stop = snap(a, line.end - .2, line.end + .8)
                # It keeps its place in the bar, comes in after two bars and ends over the new song. Half
                # a bar earlier keeps the snare where it was, and is tried only to set up an answer.
                for shift in (0, -2):
                    into = 8 + shift + line.start % 4
                    if not 16.5 < into + length < 23:
                        continue
                    voice = answer(b, starts, src, 8 + into + stop - line.start)
                    alone = voice is None
                    if alone and shift:
                        continue
                    if voice is None:
                        voice = b.voice_in(src + (into + length - 16) * fold)
                    fits = fits_over(a, line.start, line.end, b, src + (into - 16) * fold,
                                     src + (into + length - 16) * fold)  # fmt: skip
                    if voice is not None and (fits or sung_s(a, line.start, line.end) <= most):
                        rank = (not fits, alone, abs(line.start - way.land), into)
                        found.append((rank, into, line, stop, voice))
            if found:
                _, into, line, stop, voice = min(found, key=lambda x: x[0])
                return rate(way.cost), dict(land=way.land + 16, src=src, voice=voice, end=way.line.end,
                                            into=into, quiet=snap(a, way.line.end - .2, way.land + .3),
                                            line=[line.start, stop, line.last])
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> Lane:
        return glide_tempo(ctx, s["land"] - 16, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, src, fold = s["land"], s["src"], m.fold("b")
        start = land - 16
        m.mute_from = min(s["quiet"], start)
        m.old_song(s["end"], start)
        # With no drums of the new song to hear yet, the added hats and the drum boost are all that is new,
        # so they rise instead of starting at full level: at full the climb
        # began 1.5 dB up (Dec 24, In Da Club into High Fashion).
        rising = no_beat_yet(m.b, src)
        if s["quiet"] > start:  # its last word finishes just over the bar line
            m.add("a", start, s["quiet"] - start, start, source="vocals",
                  gain=((s["quiet"] - .04, 1.), (s["quiet"], 0.)))
        # The script's own balance, 3 dB up: it levelled the climb against the songs afterwards.
        boost: Lane = ((start, 1.6), (land, 1.2))
        if rising:
            boost = ((start, 1.2), (start + RISE_BEATS, 1.4), (land, 1.2))
        low_cut = Sweep("hpf", ((start, 40), (land, 150)))
        m.chopped_drums("a", start, land, start, boost, (low_cut,))
        # The boost and the low cut stacked its hits to nearly twice a song's own peak, and the live gate
        # refused the sum (Dec 24). Only what goes over a song's own peak is turned down.
        drums = m.clips[-1]
        assert drums.fn is not None
        begins = m.map.seconds(drums.at)
        m.clips[-1] = replace(drums, fn=Held(
            drums.fn, PART_PEAK,
            tuple((m.map.seconds(beat) - begins, v) for beat, v in boost),
            tuple((m.map.seconds(beat) - begins, v) for beat, v in low_cut.hz),
            low_cut.q,
        ))  # fmt: skip
        # The script's bass is gone after 8 beats and its drums end at 500 Hz. That leaves 3 bars without any
        # low end, which the live gate stops, so here both stay longer.
        m.add("a", start, 16, start, source="bass", gain=((start, 1.3), (start + 14, .8), (land, 0.)),
              sweeps=(Sweep("lpf", ((start, 2500), (land, 200))),))
        runs = unbroken(m.b, src)
        for stem, gain, hz in (("other", (1.2, 3.6), (2500, 120)), ("drums", (.45, 1.6), (6000, 900))):
            for at, beats, back in runs:
                m.add("b", start + at, beats, src + (at - back - 16) * fold, source=stem,
                      gain=((start, gain[0]), (land, gain[1])),
                      sweeps=(Sweep("hpf", ((start, hz[0]), (land, hz[1]))),))
        first = len(m.clips)
        m.hats(start, land, start, .9)
        if rising:
            for i in range(first, len(m.clips)):
                m.clips[i] = replace(m.clips[i], gain=((start, .5), (start + RISE_BEATS, .9)))
        x, y, last = s["line"]
        # No echo on its end: the listener found it awkward (Dec 24).
        m.voice("a", start + s["into"], x, y, last=last, gain=1.3)
        # The echo also covered a 50 ms rest in the new beat. A trace of the old melody does that now.
        m.add("a", land, 6, land, source="other", gain=((land, .2), (land + 6, 0.)),
              sweeps=(Sweep("hpf", ((land, 300),)),))
        tail = m.new_song(land, src, s["voice"])
        return m.plan(land, tail, "One line from the old beat to the new one, over the climb")


@dataclass(frozen=True)
class Held:
    """An effect turned down where it would be heard over a ceiling once its clip's gain and high pass are on.

    `gain` and `hz` are that clip's lanes, in seconds from its start. Where it never gets there, the effect's
    own samples come out untouched.
    """

    fn: AudioFn
    ceiling: float
    gain: tuple[tuple[float, float], ...]
    hz: tuple[tuple[float, float], ...]
    q: float

    def __call__(self, audio: np.ndarray, fx: FxContext) -> np.ndarray:
        made = self.fn(audio, fx)
        times = np.arange(len(made)) / fx.sample_rate
        heard = made.copy()
        at, hz = zip(*self.hz, strict=True)
        cutoff = np.exp(np.interp(times[::CONTROL], at, np.log(hz)))
        sweep(heard, cutoff, np.ones(len(cutoff)), True, self.q)
        at, gain = zip(*self.gain, strict=True)
        peaks = np.abs(heard).max(axis=1, initial=0.0) * np.interp(times, at, gain)
        if peaks.max(initial=0.0) <= self.ceiling:
            return made
        # The lowest gain any peak near here needs, then smoothed, which never lets it rise above that.
        reach = round(HOLD_S * SR)
        need = np.minimum(1.0, self.ceiling / np.maximum(peaks, 1e-9))
        down = uniform_filter1d(minimum_filter1d(need, 2 * reach + 1), reach)
        return made * down[:, None].astype(np.float32)


def no_beat_yet(b: Part, src: float) -> bool:
    """Are the new song's drums silent over the first half of the climb to its drop at `src`?"""
    fold = b.side.fold
    return bool(b.levels.get("drums")) and b.plays("drums", src - 16 * fold, src - 8 * fold) < NO_BEAT


def unbroken(b: Part, src: float) -> list[tuple[int, int, int]]:
    """What the new song plays in the sixteen beats up to its drop: runs of (first beat, beats, beats back).

    Once the new beat is up it stays. Where the song itself breaks off in the second half of the climb, the
    old beat was left alone again (Dec 24, X Gon' into No Role Modelz), so the last beat that played at the
    same place in the bar is played once more.
    """
    fold = b.side.fold

    def playing(beat: int) -> bool:
        first = src + (beat - 16) * fold
        return max(b.plays(stem, first, first + fold) for stem in ("drums", "other")) >= BREAK

    runs: list[tuple[int, int, int]] = []
    for beat in range(16):
        back = 0
        if beat >= 8 and b.levels and not playing(beat):
            back = next((k for k in range(BAR, beat + 1, BAR) if playing(beat - k)), 0)
        if runs and runs[-1][2] == back:
            at, beats, _ = runs[-1]
            runs[-1] = at, beats + 1, back
        else:
            runs.append((beat, 1, back))
    return runs


def answering() -> bool:
    """May the voice bridge look for an answering line itself? On unless VOICE_BRIDGE_ANSWER says off.

    Read from the environment when a spot is chosen (not from engine/.env). A stored spot replays as it was.
    """
    return os.environ.get("VOICE_BRIDGE_ANSWER", "on").strip().lower() not in ("off", "0", "false", "no")


def line_starts(b: Part) -> list[float]:
    """Seconds where the singer starts again after a real pause, by the words themselves.

    The map of measured line ends is coarser: it can run two lines together over a short breath.
    """
    words = b.words.words if b.words else []
    return [w.start for before, w in pairwise(words) if w.start - before.end >= PAUSE_S]


def answer(b: Part, starts: list[float], src: float, stop: float) -> float | None:
    """Where the new song comes in with a line that follows the old one closely: a breath to two beats after
    plan beat `stop`, where that line ends. `src` is the drop, sixteen beats into the move's own count."""
    for start in starts:
        voice = b.src(start - ANSWER_LEAD_S)
        rest = 24 + (voice - src) / b.side.fold - stop
        if rest < ANSWER_REST[0]:
            continue
        if rest > ANSWER_REST[1]:
            return None
        quiet = b.words is not None and b.words.level(b.time(voice) - .05, b.time(voice)) < REAL
        if quiet and b.carries(src, voice):
            return voice
    return None


def after_grunt(b: Part, enters: float, src: float) -> float:
    """Past a lone "huh" before the first real word of a tag: the listener found it awkward (Dec 24).

    Only when the words say it is one and the stem is quiet before the next word, so nothing gets clipped.
    """
    if b.words is None:
        return enters
    words = [w for w in b.words.words if b.time(enters) - .05 <= w.start < b.time(src)]
    if len(words) < 2 or words[0].text.strip(" ,.!?-").lower() not in GRUNTS:
        return enters
    start = words[1].start
    return b.src(start) if b.words.level(start - .08, start) < REAL else enters


def sung_s(part: Part, first: float, last: float) -> float:
    """Seconds of real singing in a stretch, counted as the key rule does."""
    if part.words is None:
        return 0.0
    places = np.arange(part.time(first), part.time(last), .01).tolist()
    return .01 * sum(part.words.level(t - .02, t + .02) > .3 for t in places)


def drop_after(b: Part, beats: float) -> tuple[float, float] | None:
    """The drop, with this many plan beats of the song in front of it to build on."""
    room = beats * b.side.fold
    drop = b.landing()
    if drop and b.time(drop[0] - room) >= 0:
        return drop
    for src in sorted(b.phrases(room, 256 * b.side.fold)):
        if b.time(src - room) >= 0 and b.strong(src) and (voice := b.voice_in(src)) is not None:
            return src, voice
    return None


def jersey(m: Builder, s: Settings, start: float, stop: float, gain: float = 1.0) -> None:
    for beat in range(int(start), int(stop), 4):
        m.add("a", beat, 4, s["bar"], source="drums", src_beats=4,
              fn=Groove("jersey", s["hz"], fill=beat + 4 == stop), gain=((beat, gain),))


class SpokenTag(WildMove):
    """The new song's spoken intro over the old song's beat, which then hands over to the new one."""

    name = "spoken_tag"
    enabled = False
    min_bars = 8

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:
        ways = exits(a, ctx.bars - 2, early=4, late=0)
        drop, fold = b.landing(), b.side.fold
        if not ways or not drop:
            return None
        way, src = ways[0], drop[0]
        first = src - 8 * fold
        if b.time(first) < 0 or not b.sings(first, src):
            return None
        # The tag starts at the first quiet moment, not on the end of what was said before it.
        enters = after_grunt(b, snap(b, first, first + 1.5 * fold), src)
        return rate(way.cost), dict(land=way.land + 8, src=src, first=first, enters=enters, end=way.line.end)

    def tempo(self, ctx: TransitionContext, s: Settings) -> Lane:
        at = s["land"] - 8
        return glide_tempo(ctx, at, s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        at, land = s["land"] - 8, s["land"]
        m.old_song(s["end"], at)
        # The old song's own beat plays on under the tag. In the second bar its melody goes and the new one's
        # comes, and its drums ring on past the change, so the two beats never swap in one moment.
        half = at + 4
        m.add("a", at, 8, at, source="bass", gain=((at, 1.), (at + 1, .65), (half, .65), (land, .8)))
        m.add("a", at, 4, at, source="other", gain=((at, 1.), (at + 1, .28)))
        m.add("a", half, 4, half, source="other", gain=((half, .28), (land, .1)),
              sweeps=(Sweep("lpf", ((half, 9000), (land, 600))),))
        m.add("a", at, 6, at, source="drums", gain=((at, 1.), (at + 1, .8)))
        m.add("a", land - 2, 6, land - 2, source="drums", gain=((land - 2, .8), (land, .8), (land + 4, 0.)),
              sweeps=(Sweep("hpf", ((land - 2, 40), (land, 250), (land + 4, 900))),))
        m.add("b", half, 4, s["src"] - 4 * m.fold("b"), source="other", gain=((half, .1), (land, 1.)),
              sweeps=(Sweep("lpf", ((half, 500), (land, 14000))),))
        begin = at + (s["enters"] - s["first"]) / m.fold("b")
        m.voice("b", begin, s["enters"], s["src"], gain=3.2, onward=True)
        # It is spoken quietly, so it is lifted 10 dB over the beat. The bang in its last beat isn't.
        voice = m.clips.pop()
        m.clips.append(replace(voice, gain=((land - 1.4, 3.2), (land - 1.1, 1.2), (land, 1.))))
        m.cue("tag", at, 8)
        tail = m.new_song(land, s["src"], None)
        return m.plan(land, tail, "The new song's spoken intro over the old song's beat")


def finish(m: Builder, s: Settings) -> None:
    """What carries the gear shift over its last step, so the two songs don't meet in a bare cut (Dec 24)."""
    land = s["land"]
    # A swell of the drop's own melody pulls into its downbeat.
    m.add("b", land - 2, 2, s["src"], source="other", fn=ReverseSwell(.65), src_beats=m.fold("b"))
    # The old melody's last beat echoes on over the new song.
    echo = Echo(
        beats=.75, send=((land - 1, 1.), (land - .04, 1.), (land, 0.)), feedback=((land, .55),),
        wet=((land - .5, .3), (land, 1.6), (land + 1.5, 1.2), (land + 3, 0.)), damp=.3,
    )  # fmt: skip
    m.add("a", land - 1, 4, land - 1, source="other", follow=False, gain=((land - 1, 0.),), echo=echo)
    m.cue("echo", land, 3, {"beats": .75, "feedback": .55})
    # And its drums carry on into the first bar of the new song.
    m.chopped_drums("a", land, land + 4, land, ((land, .9), (land + 2, .6), (land + 4, 0.)),
                    (Sweep("hpf", ((land, 260), (land + 4, 900))),))


class GearShift(WildMove):
    name = "gear_shift"
    enabled = False
    chops_words = True
    min_bars = 8

    def choose(
        self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random
    ) -> Choice | None:
        drop = b.landing()
        if not drop or ctx.in_bpm <= ctx.out.bpm:
            return None
        src, fold = drop[0], b.side.fold
        # The words just before the drop lead into it.
        pickup = None
        if b.time(src - 4 * fold) > 0 and b.sings(src - 2 * fold, src):
            pickup = snap(b, src - 3.5 * fold, src - fold)
            if b.words is None or b.words.level(b.time(pickup), b.time(src)) < REAL:
                pickup = None
        for way in exits(a, ctx.bars - 4, early=4, late=0):
            words = a.word_starts(way.line.start, way.line.end)
            words = [(x, y) for x, y in words if y <= way.line.end and
                     (y - x) * ctx.in_bpm <= ctx.out.bpm and a.between_words(x)]
            if words:
                return rate(way.cost), dict(land=way.land + 16, src=src, voice=drop[1], pickup=pickup,
                                            end=way.line.end, word=list(words[-1]), bar=way.land,
                                            hz=kick_hz(a.key),
                                            hits=[0, 2, 4, 6, 8, 9, 10, 11, 12, 12.5, 13, 13.5])
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> Lane:
        return glide_tempo(ctx, s["bar"], s["land"])

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        at = s["bar"]
        m.old_song(s["end"], at)
        jersey(m, s, at, s["land"], .5)
        m.chopped_drums("a", at, s["land"], at, ((at, 1.), (s["land"] - 3, .95), (s["land"], .7)),
                        (Sweep("hpf", ((at, 60), (s["land"], 260))),))
        land = s["land"]
        # Melody and drums come down into the drop, so neither stops dead at its loudest.
        m.chopped_drums("a", at, land, at, ((at, 1.3), (land - 4, 1.45), (land, .8)), stem="other")
        m.chopped_drums("a", at, at + 12, at, ((at, 1.), (at + 12, .6)), stem="bass")
        x, y = s["word"]
        m.hats(at, s["land"], at, .35)
        for offset, after in pairwise([*s["hits"], 16]):
            # The word keeps its own speed while the beat climbs, so its stop is worked out on the beat.
            # The last one is sung to its end, or the word would be left hanging before the drop.
            stop = at + offset + (2.5 if after == 16 else .75 if after - offset >= 1 else .45)
            room = (m.map.seconds(stop) - m.map.seconds(at + offset)) / m.a.beat_s
            ring = 3.5 if after == 16 else 3 * .75 if after - offset >= 1 else 0.
            end = m.voice("a", at + offset, x, min(y, x + room), follow=False, gain=1.6, last=x, ring=ring)
            clip = m.clips[-1]
            if clip.echo:  # the script's quiet echo of every one but the last four, .28 under 1.8
                # The last word's rings on over the drop, so the climb doesn't just stop there.
                wet = (((end, .25), (at + 16, .2), (at + 17.5, 0.)) if after == 16 else
                       ((end, .25), (at + after - .05, .25), (at + after, 0.)))
                m.clips[-1] = replace(clip, echo=replace(clip.echo, feedback=((end, .5),), wet=wet))
        m.snares(s["land"], s["src"])
        finish(m, s)
        m.cue("stutter", at, 16)
        if s["pickup"] is not None:
            m.voice("b", s["land"] - (s["src"] - s["pickup"]) / m.fold("b"), s["pickup"], s["src"], gain=1.1,
                    onward=True)
        tail = m.new_song(s["land"], s["src"], s["voice"] if s["pickup"] is None else None)
        return m.plan(s["land"], tail, "Four-bar Jersey climb with one repeated word")
