"""Moves built around one gesture on or just before the drop: rolls, spins, solo lines, tempo climbs."""

from __future__ import annotations

import math
import random

from dj.contracts import Tier
from dj.engine.fx import Backspin, Brake, HeldNote, ReverseSwell, ToneLead
from dj.engine.grid import BAR
from dj.engine.transitions import AudioFn, Lane, RenderPlan, Sweep, TransitionContext
from dj.engine.transitions.wild.base import (
    Choice,
    Settings,
    WildMove,
    covered_cut_settings,
    covered_entry,
    exits,
    rate,
)
from dj.engine.transitions.wild.build import Builder, cut_tempo, glide_tempo
from dj.engine.transitions.wild.keys import clash, scale
from dj.engine.transitions.wild.song import Part

# Sizes in beats of the same hit, a bar at a time: denser and denser.
ROLLS = {
    4: (1.0, *(0.5,) * 2, *(0.25,) * 4, *(0.125,) * 8),
    8: (*(1.0,) * 2, *(0.5,) * 4, *(0.25,) * 8, *(0.125,) * 16),
}
ROLL_GAIN = {1.0: 1.6, 0.5: 1.5, 0.25: 1.35, 0.125: 1.2}  # over kick and bass, level as it gets denser


class BeatRepeat(WildMove):
    """The old song's last bars catch on one beat, repeated denser and denser, and the last hit is the drop.

    Its kick and bass play on under the roll, so the repeat carries the change.
    """

    name = "beat_repeat"
    tier: Tier = "spicy"
    min_bars = 6

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        drop = b.landing()
        if drop is None:
            return None
        best: tuple[float, Settings] | None = None
        for way in exits(a, ctx.bars - 2, early=8.0, late=0.1):
            for roll in ROLLS:
                begin, land = way.land, way.land + roll
                # Kick and bass under it: from right here, or a fuller bar a little back.
                groove = max(
                    (begin - back for back in range(0, 17, BAR)),
                    key=lambda g: (min(a.plays("drums", g, g + BAR), a.plays("bass", g, g + BAR), 0.6), g),
                )  # fmt: skip
                if min(a.plays("drums", groove, groove + BAR), a.plays("bass", groove, groove + BAR)) < 0.3:
                    continue
                # The beat to catch: drums and melody both in it, here or a few bars back.
                hits = [begin - back for back in range(0, 17, BAR)]
                hit = max(hits, key=lambda h: (
                    min(a.plays("drums", h, h + 0.5), a.plays("other", h, h + 1), 0.7), h))  # fmt: skip
                strength = min(a.plays("drums", hit, hit + 0.5), a.plays("other", hit, hit + 1))
                if strength < 0.3:
                    continue
                # Never louder than the music it grows out of: a groove or hit from a fuller bar comes down.
                caps = [
                    1.4 * min(a.plays(stem, begin - bars * BAR, begin) for bars in (1, 2))
                    / max(a.plays(stem, at, at + size), 0.01)
                    for stem, at, size in (("drums", groove, BAR), ("bass", groove, BAR), ("other", hit, 1))
                ]
                bed = round(min(1.0, max(caps[:2])), 2)
                lift = min(1.5, max(1.0, 0.8 / strength), max(caps[0], caps[2]))
                if bed < 0.5 or lift < 0.5:
                    continue
                cost = way.cost + (0.0 if roll == 8 else 0.6)
                if best is None or cost < best[0]:
                    best = cost, {
                        "land": land, "roll": roll, "hit": hit, "groove": groove,
                        "lift": round(lift, 2), "bed": bed, "voice_end": way.line.end,
                        "last": way.line.last, "src": drop[0], "voice_from": drop[1],
                        "snare_bar": b.best_bar("drums", 0, 64),
                    }  # fmt: skip
        return (rate(best[0]), best[1]) if best else None

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, roll = s["land"], s["roll"]
        begin = land - roll
        m.old_song(s["voice_end"], begin)
        m.throw("a", s["last"], s["voice_end"], begin + 3 - s["voice_end"])
        for bar in range(roll // BAR):
            at = begin + bar * BAR
            level = ((at, s.get("bed", 1.0)),)
            m.add("a", at, BAR, s["groove"], source="bass", gain=level)
            m.add("a", at, BAR, s["groove"], source="drums", gain=level,
                  sweeps=(Sweep("lpf", ((at, 180.0),)),))  # fmt: skip
        at = begin
        for size in ROLLS[roll]:
            for stem in ("drums", "other"):
                m.add("a", at, size, s["hit"], source=stem, gain=((at, ROLL_GAIN[size] * s["lift"]),),
                      low_db=((at, -18.0),))  # fmt: skip
            at += size
        for stem in ("drums", "other"):  # and the hit it was all leading to
            m.add("a", land, 1, s["hit"], source=stem, gain=((land, 0.8), (land + 1, 0.0)),
                  low_db=((land, -18.0),), follow=False)  # fmt: skip
        m.cue("stutter", begin, roll, {"beats": 0.5})
        m.snares(land, s["snare_bar"])
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, "a beat repeat on the old song that lands on the drop")


class TitleEcho(WildMove):
    """The last line echoes over the beat and into the drop."""

    name = "title_echo"
    tier: Tier = "spicy"

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        drop = b.landing()
        if drop is None:
            return None
        entry = covered_cut_settings(a, b, ctx, drop[0])
        if entry["voice_end"] is None:
            return None
        return rate(exits(a, ctx.bars, early=2.5)[0].cost, 0.8), entry

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        tail = covered_entry(m, s)
        return m.plan(s["land"], tail, "last line over the beat, its echo rings over the drop")


class Stutter(WildMove):
    """The old song's last word rolls over its drums and the new snare, then lets go into the drop."""

    name = "stutter"
    chops_words = True
    tier: Tier = "spicy"

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        drop = b.landing()
        ways = [w for w in exits(a, ctx.bars - 1, early=2.0, late=0.1)
                if 0.25 <= w.line.end - w.line.last <= 2.0
                and a.word_starts(w.line.last - 0.1, w.line.last + 0.1)]  # fmt: skip
        if not ways or drop is None:
            return None
        way = ways[0]
        # The roll needs a beat under it: the old drums here, or a fuller bar of them from before.
        bars = [way.land - BAR * back for back in range(9)]
        full = next((s for s in bars
                     if a.steady("drums", s, s + BAR) >= 0.45 and a.plays("bass", s, s + BAR) >= 0.3), None)
        if full is None:
            return None
        return rate(way.cost, 0.8), {
            "land": way.land + BAR, "drum_bar": full,
            "voice_end": way.line.end, "last": way.line.last, "src": drop[0],
            "voice_from": drop[1], "snare_bar": b.best_bar("drums", 0, 64),
        }  # fmt: skip

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, start = s["land"], s["land"] - BAR
        m.old_song(s["voice_end"], start)
        length = s["voice_end"] - s["last"]
        at, whole = start, land - math.ceil(length * 4 - 0.2) / 4
        longest = max(0.25, min(1.0, math.floor(length * 4 + 0.4) / 4))  # no silence between two of them
        while at < whole - 1e-6:
            size = min(longest, 1.0 if whole - at > 2 else 0.5 if whole - at > 1 else 0.25, whole - at)
            m.add(
                "a", at, min(size, length), s["last"], source="vocals", gain=((at, 1.25),),
                low_db=((at, -12.0),),
            )  # fmt: skip
            at += size
        # Let go: the whole word once more, up to the drop and ringing over it.
        m.voice("a", at, s["last"], s["voice_end"], last=s["last"], ring=4.0, follow=False,
                echo_bpm=m.ctx.in_bpm)  # fmt: skip
        m.cue("stutter", start, BAR, {"beats": 1.0})
        m.add("a", start, BAR, s["drum_bar"], source="drums", gain=((start, 1.0), (land, 0.9)),
              sweeps=(Sweep("hpf", ((start, 40.0), (land, 160.0))),))  # fmt: skip
        m.add("a", start, BAR, start, source="other", gain=((start, 0.9), (land, 0.7)))
        m.add("a", start, BAR, s["drum_bar"], source="bass", gain=((start, 1.0), (land, 0.9)))
        m.snares(land, s["snare_bar"])
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, "the last word rolls into the drop")


class _Platter(WildMove):
    """Spin the melody after the line finishes. The rhythm section keeps time."""

    tier: Tier = "spicy"
    beats = 1.0
    pickup = 1.0

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        drop = b.landing()
        ways = exits(a, ctx.bars, early=4.0, late=-self.beats)
        if not ways or drop is None:
            return None
        way = min(ways, key=lambda w: w.cost - 0.4 * (w.land - w.line.end))
        spun = way.land - self.beats, way.land
        if a.steady("drums", way.land - 4, way.land) < 0.45 or a.plays("bass", *spun) < 0.35:
            return None  # the groove has to go on under it, or it is slow down, stop, start again
        return rate(way.cost - 0.4 * (way.land - way.line.end), 0.8), {
            "land": way.land, "voice_end": way.line.end, "last": way.line.last, "src": drop[0],
            "voice_from": drop[1], "snare_bar": b.best_bar("drums", 0, 64),
            "thin": b.steady("drums", drop[0], drop[0] + 2 * b.side.fold) < 0.5,
        }  # fmt: skip

    def gesture(self, m: Builder, start: float) -> None:
        raise NotImplementedError

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land = s["land"]
        m.old_song(s["voice_end"], land - self.beats)
        start = land - self.beats
        m.add("a", start, self.beats, start, source="drums", follow=False)
        m.add("a", start, self.beats, start, source="bass", follow=False,
              gain=((start, 1.0), (land, 0.75)))
        self.gesture(m, start)
        if s["thin"]:  # two old beats on the new grid, so a thin first bar still has a pulse
            m.chopped_drums("a", land, land + 2, land - 2,
                            gain=((land, 0.75), (land + 1, 0.6), (land + 2, 0.0)),
                            sweeps=(Sweep("hpf", ((land, 220.0), (land + 2, 650.0))),))  # fmt: skip
        # The last word keeps echoing through the gap and over the drop, so nothing just stops.
        m.throw("a", s["last"], s["voice_end"], land + 3 - s["voice_end"])
        m.snares(land, s["snare_bar"])
        # Bring the new colour in before its bass.
        at = m.later(land, -self.pickup * m.fold("b") * m.b.beat_s)
        for stem in ("drums", "other"):
            m.add("b", at, land - at, s["src"] - self.pickup * m.fold("b"), source=stem,
                  follow=False, gain=((at, 0.15), (land, 0.75)),
                  sweeps=(Sweep("hpf", ((at, 300.0),)),))
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, f"{self.name.replace('_', ' ')} on the old beat")


class BackspinMove(_Platter):
    name = "backspin"
    pickup = 1.5

    def gesture(self, m: Builder, start: float) -> None:
        spin = Backspin()
        back = spin.source_beats(self.beats)
        m.add("a", start, self.beats, start - back, source="other", fn=spin, src_beats=back,
              sweeps=(Sweep("hpf", ((start, 350.0),)),))
        m.cue("backspin", start, self.beats, {"beats": self.beats})


class VinylBrake(_Platter):
    name = "vinyl_brake"

    def gesture(self, m: Builder, start: float) -> None:
        m.add("a", start, self.beats, start, source="other", fn=Brake(0.6), src_beats=self.beats,
              sweeps=(Sweep("hpf", ((start, 320.0),)),))
        m.cue("brake", start, self.beats, {"beats": self.beats})


def solo_into(b: Part, dice: random.Random, room: float, reach: float = 48.0) -> list[Settings]:
    """Lines of the new song that lead into one of its bar lines, best first.

    The voice sings one alone, and the full song joins under it on that bar line without missing a word.
    """
    fold = b.side.fold
    marks = {round(p, 1) for p in b.phrases(-reach * fold, reach * fold)}
    found = []
    for bar in b.bars(-reach * fold, reach * fold):
        for line in b.lines:
            alone = (bar - line.start) / fold
            if not 3.5 <= alone <= room or line.end < bar - 1.5 * fold:
                continue
            if b.sung_share(line.start, bar) < 0.6 or not (b.safe(bar) or line.end > bar):
                continue
            if b.plays("drums", bar, bar + 8 * fold) < 0.4:
                continue  # no drop without drums
            if b.steady("vocals", line.start, bar) < 0.2:
                continue  # a voice alone with a pause in it is a hole
            cost = abs(alone - 4) * 0.3 + abs(bar) / 32 + (0 if round(bar, 1) in marks else 1.2)
            found.append((cost + dice.random() * 0.2, {"drop": bar, "from": line.start, "cost": cost}))
    return [s for _, s in sorted(found, key=lambda x: x[0])]


class FakeDrop(WildMove):
    """Everything drops out, the new voice sings one whole line alone, then its beat drops under it."""

    name = "fake_drop"
    tier: Tier = "spicy"
    min_bars = 5
    swell = False

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known:
            return None
        ways = exits(a, ctx.bars - 1, early=3.5)
        best: tuple[float, Settings] | None = None
        for solo in solo_into(b, dice, 7.0)[:12]:
            # The solo runs at the new song's own speed; count back from the drop to see where it starts.
            head = (solo["drop"] - solo["from"]) / b.side.fold - BAR
            for way in ways[:8]:
                starts = way.land - max(0.0, head) * ctx.out.bpm / ctx.in_bpm
                if starts < way.line.end + 0.1:
                    continue
                cost = way.cost + solo["cost"] + 0.3 * max(0.0, -head)
                if best is None or cost < best[0]:
                    best = cost, {
                        "land": way.land + BAR, "voice_end": way.line.end, "last": way.line.last,
                        "src": solo["drop"], "solo_from": solo["from"], "swell": self.swell,
                        "pad": clash(a.key, b.key) < 3 or way.land - way.line.end > 1,
                    }  # fmt: skip
        return (rate(best[0]), best[1]) if best else None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return cut_tempo(ctx, s["land"] - BAR)

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, out = s["land"], s["land"] - BAR
        m.old_song(s["voice_end"], out)
        m.throw("a", s["last"], s["voice_end"], land + 1 - s["voice_end"])
        solo_line(m, land, s)
        tail = m.new_song(land, s["src"], None)
        return m.plan(land, tail, "fake drop: one line alone, then the beat")


def solo_line(m: Builder, land: float, s: Settings) -> float:
    """The new voice alone up to the drop, over a thread of its own melody. Returns where it starts."""
    seconds = (s["src"] - s["solo_from"]) * m.b.beat_s
    at = m.map.beat(m.map.seconds(land) - seconds)
    m.voice("b", at, s["solo_from"], s["src"], follow=False, gain=1.15, onward=True)
    fold = m.fold("b")
    if s["pad"]:
        m.add(
            "b", land - BAR, BAR, s["src"] - BAR * fold, source="other", low_db=((0, -24.0),),
            gain=((land - BAR, 0.0), (land - BAR + 1, 0.4), (land, 0.5)),
            sweeps=(Sweep("lpf", ((land - BAR, 400.0), (land, 2500.0))),),
        )  # fmt: skip
    if s["swell"]:
        length = min(2.0, at)
        m.add("b", at - length, length, s["solo_from"], source="vocals", fn=ReverseSwell(),
              src_beats=fold)  # fmt: skip
    return at


class ReverseSwellMove(FakeDrop):
    """The fake drop, with the solo line's own reverb sucked backwards into its first word."""

    name = "reverse_swell"
    swell = True


# Hits of the approved riff: (beat, step). Steps are resolved to notes of the song's scale.
RIFFS = (
    ((0, 0), (1.5, 0), (3, 1), (4, 0), (5.5, 0), (7, -1), (8, 0), (9.5, 0), (11, 1), (12, 2), (12.75, 2),
     (13.5, 2), (14, 3), (14.5, 3), (15, 3)),
    ((0, 0), (1.5, 0), (3, 0), (4, 1), (5.5, 1), (7, 0), (8, 0), (9.5, 0), (11, 1), (12, 1), (13, 2),
     (14, 3), (14.5, 3), (15, 3)),
)  # fmt: skip


def riff_steps(midi: float, camelot: str) -> dict[int, int]:
    """Semitones for a riff's steps, staying in the scale and close to the sung note."""
    note, notes = round(midi), scale(camelot)

    def nearest(*options: int) -> int:
        return next((o for o in options if (note + o) % 12 in notes), options[0])

    return {-1: nearest(-2, -1, -3), 0: 0, 1: nearest(3, 4, 2), 2: nearest(5, 4, 6), 3: nearest(7, 8, 5)}


class TonePlay(WildMove):
    """A held note of the next song played as an instrument, up to the next song's tempo.

    Nothing leaves at once. The riff starts over the old song while that song's bass fades under it, the voice
    finishes its line, then the melody goes, and only the drums stay to climb. The last note is held under the
    solo line, and the riff comes back quietly over the first bars of the new song.
    """

    name = "tone_play"
    min_bars = 11
    over = 8.0  # beats the riff plays over the old song
    climb = 16.0

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if not b.known:
            return None
        tones = [t for t in b.tones() if t.quality > 0.5]
        solos = solo_into(b, dice, 5.5)
        if not tones or not solos:
            return None
        for way in exits(a, ctx.bars - 4, early=3.5, least=self.over + 4):
            drop_out = way.land + self.climb
            if drop_out > ctx.bars * BAR or a.steady("drums", way.land, drop_out) < 0.25:
                continue
            tone, solo = dice.choice(tones[:2]), solos[0]
            steps = riff_steps(tone.midi, b.key)
            if clash(a.key, b.key) > 1:
                return None  # the riff and the old voice share 8 beats
            jump = abs(ctx.in_bpm / ctx.out.bpm - 1)
            cost = way.cost + solo["cost"] + 3 * max(0.0, jump - 0.4) + 0.8 * (1.3 - tone.quality)
            return rate(cost), {
                "land": drop_out + BAR, "build": way.land, "voice_end": way.line.end,
                "last": way.line.last, "src": solo["drop"], "solo_from": solo["from"], "pad": False,
                "swell": False, "note": tone.start, "note_beats": tone.beats,
                "riff": dice.randrange(len(RIFFS)), "steps": [steps[i] for i in (-1, 0, 1, 2, 3)],
            }  # fmt: skip
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        return glide_tempo(ctx, s["build"] + BAR, s["land"] - BAR)

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, begin, out = s["land"], s["build"], s["land"] - BAR
        first = begin - self.over
        steps = dict(zip((-1, 0, 1, 2, 3), s["steps"], strict=True))
        riff = RIFFS[s["riff"]]
        beat_s = 60 / m.ctx.in_bpm
        m.old_song(s["voice_end"], begin, low_db=((first + 2, 0.0), (begin, -30.0)))
        m.throw("a", s["last"], s["voice_end"], begin + 3 - s["voice_end"])
        m.add("a", begin, BAR, begin, source="other", gain=((begin, 1.0), (begin + BAR, 0.0)),
              low_db=((begin, -30.0),))  # fmt: skip
        m.chopped_drums(
            "a", begin, land + 2, begin,
            gain=((begin, 1.0), (out, 1.0), (out + 0.01, 0.25), (land + 2, 0.0)),
            sweeps=(Sweep("hpf", ((begin, 30.0), (out, 500.0))),),
        )  # fmt: skip

        def hits(
            start: float, notes: tuple[tuple[float, int], ...], stop: float
        ) -> tuple[tuple[float, float, int], ...]:
            zero = m.map.seconds(start)
            ends = [p for p, _ in notes[1:]] + [stop]
            made = []
            for (p, step), until in zip(notes, ends, strict=True):
                at = m.map.seconds(start + p) - zero
                length = 0.92 * (m.map.seconds(start + until) - zero - at)
                made.append((round(at, 6), round(length, 6), steps[step]))
            return tuple(made)

        def played(at: float, beats: float, fn: AudioFn, gain: Lane) -> None:
            m.add("b", at, beats, s["note"], source="vocals", src_beats=s["note_beats"], fn=fn, gain=gain)

        opening = tuple(hit for hit in riff if hit[0] < 8)
        whole = opening + tuple((at + 8, step) for at, step in riff)
        played(first, 25, ToneLead(hits(first, whole, 23.5), round(0.75 * beat_s, 6)),
               ((first, 0.9), (begin, 1.4)))  # fmt: skip
        # Held on while the solo line plays and just past the drop.
        played(out - 0.5, BAR + 2.5, HeldNote((0, 7) if steps[3] == 7 else (0,)), ((out, 1.0), (land, 0.7)))
        solo_line(m, land, s)
        again = opening[:6] + tuple((at + 8, step) for at, step in opening[:6])
        played(land, 16, ToneLead(hits(land, again, 15.5), round(0.75 * beat_s, 6), 1500.0),
               ((land, 0.6), (land + 16, 0.0)))  # fmt: skip
        m.cue("filter", first, 24, {"kind": "lpf", "from_hz": 700.0, "to_hz": 9000.0})
        tail = m.new_song(land, s["src"], None, 5.0 * BAR)
        return m.plan(land, tail, "the next song's own note as the instrument in the build")


class TempoJump(WildMove):
    """Only the old drums stay and climb (or fall) to the new tempo, with the new drums fading in on them.

    `bridge` is the slot for an effects-bank or acestep clip: {"path", "hit_at_s", "start_offset_s"}.
    """

    name = "tempo_jump"
    min_bars = 8

    def choose(self, a: Part, b: Part, ctx: TransitionContext, dice: random.Random) -> Choice | None:
        if ctx.gap < 0.06:
            return None  # no jump to speak of
        drop = b.landing()
        if drop is None:
            return None
        fold = b.side.fold
        for way in exits(a, ctx.bars - 2, early=3.5):
            climb = 16.0 if way.land + 16 <= ctx.bars * BAR else 8.0
            land = way.land + climb
            bar = b.best_bar("drums", 0, 64)
            if land > ctx.bars * BAR or a.steady("drums", way.land, land) < 0.4:
                continue
            if b.plays("drums", bar, bar + BAR * fold) < 0.4:
                return None
            melody = clash(a.key, b.key) < 2 and b.plays("other", drop[0] - 8 * fold, drop[0]) > 0.3
            return rate(way.cost + 4 * max(0.0, ctx.gap - 0.35) + (0 if melody else 2), 0.8), {
                "land": land, "climb": way.land, "voice_end": way.line.end, "last": way.line.last,
                "src": drop[0], "voice_from": drop[1], "drum_bar": bar, "bridge": None,
                "melody": melody,
            }  # fmt: skip
        return None

    def tempo(self, ctx: TransitionContext, s: Settings) -> tuple[tuple[float, float], ...]:
        # Arrive half a bar early, so the last beats and the drop are already steady.
        return glide_tempo(ctx, s["climb"] + BAR, s["land"] - 4)

    def build(self, m: Builder, s: Settings) -> RenderPlan:
        land, begin = s["land"], s["climb"]
        m.old_song(s["voice_end"], begin)
        m.throw("a", s["last"], s["voice_end"], begin + 3 - s["voice_end"])
        # Too far to stretch, so the old bass and melody are cut per beat like the drums. That keeps them on
        # the climbing beat at their own pitch, and they fade the whole way instead of dropping out.
        joins = m.reach("b", begin, land)
        # Only a new bass and melody of its own may push them out before the drop.
        for stem, gone in (("bass", min(joins + 2, land)), ("other", land)):
            full = max(joins, begin + 1)
            going = ((full, 1.0), (gone, 0.0)) if s["melody"] else ((begin, 1.0), (land, 0.95))
            m.chopped_drums("a", begin, land, begin, stem=stem, gain=going)
        fold = m.fold("b")
        if s["melody"]:
            for stem, level in (("bass", 0.8), ("other", 0.9)):
                m.add("b", joins, land - joins, s["src"] - (land - joins) * fold, source=stem,
                      gain=((joins, 0.2), (min(joins + 2, land), level)),
                      sweeps=(Sweep("lpf", ((joins, 500.0), (land, 9000.0))),))  # fmt: skip
        m.chopped_drums(
            "a", begin, land + BAR, begin,
            gain=((begin, 1.0), (land - 0.01, 1.0), (land, 0.35), (land + BAR, 0.0)),
            # Its kick carries the build to the last beat, and leaves the first new one alone.
            sweeps=(Sweep("hpf", ((begin, 40.0), (land - 0.25, 45.0), (land, 300.0))),),
        )  # fmt: skip
        for at in range(round(begin), round(land), BAR):
            m.chopped_drums(
                "b", at, at + BAR, s["drum_bar"], gain=((begin, 0.3), (land, 0.95)),
                sweeps=(Sweep("hpf", ((begin, 500.0), (land, 150.0))),),
            )  # fmt: skip
        if s["bridge"]:
            from dj.engine.fx.pieces import sound

            sound(m, "ai_bridge", land, **s["bridge"])
        tail = m.new_song(land, s["src"], s["voice_from"])
        return m.plan(land, tail, "the drums climb to the new tempo while the next song comes in")


