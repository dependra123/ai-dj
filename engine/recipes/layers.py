"""Creative moments on top of a transition the live engine has already made.

Every function takes the engine's own RenderPlan and gives it back with a few clips added or gain lanes
changed. The engine's move, cues, tempo ramp and tail stay as they are. All numbers are plan beats (0 is the
outgoing cue) or source beats from a deck's cue, and come from the stored recipe.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Literal

from dj.engine.dsp import SR
from dj.engine.fx.turntable import Backspin
from dj.engine.mixdown import EARLY, EDGE
from dj.engine.tempo import TempoMap
from dj.engine.transitions import (
    Clip,
    Echo,
    FxCue,
    Lane,
    RenderPlan,
    Sweep,
    TransitionContext,
    fade,
)
from dj.engine.transitions.clean import BACKING, KILL_DB

from .edges import FADE_MS

type Spec = dict[str, Any]
type Source = Literal["mix", "vocals", "drums", "bass", "other"]

STEMS: tuple[Source, ...] = ("drums", "bass", "other", "vocals")
SEPARATE = 32.0  # beats the landed song is stretched stem by stem, which is cleaner than all of it at once
RING = 4.0  # beats the end of a reply is heard echoing over the old beat
RING_MS = 400.0  # the old drums across the landing, as in the approved clips
QUIET_ECHO = (0.35, 0.3)  # feedback and level of an echo that only keeps a pause from being empty


def at(lane: Lane, beat: float) -> float:
    """A lane's value at one beat."""
    if beat <= lane[0][0]:
        return lane[0][1]
    for (x, a), (y, b) in zip(lane, lane[1:], strict=False):
        if beat <= y:
            return b if y <= x else a + (b - a) * (beat - x) / (y - x)
    return lane[-1][1]


def times(lane: Lane, other: Lane) -> Lane:
    """Two lanes multiplied. A step (two points on one beat) survives in both."""
    tiny = 1e-6
    return tuple(
        (x, at(lane, x) * at(other, x))
        for beat in sorted({b for b, _ in (*lane, *other)})
        for x in (beat - tiny, beat + tiny)
    )


def beats(ctx: TransitionContext, ms: float) -> float:
    """Milliseconds in outgoing beats."""
    return ms / 1000 * ctx.out.bpm / 60


def shifted(plan: RenderPlan, a: float, b: float) -> RenderPlan:
    """Take a deck's sound from further on (or back) in its song, so that a cue stays on a phrase start while
    what the recipe wants to hear falls on the engine's landing."""
    move = {"a": a, "b": b}
    return replace(plan, clips=tuple(replace(c, src=c.src + move[c.deck]) for c in plan.clips))


def old(
    begin: float, end: float, stems: Sequence[str], gain: Lane = ((0.0, 1.0),), shift: float = 0
) -> list[Clip]:
    """The outgoing record where it would be by itself."""
    return [
        Clip("a", begin, end - begin, begin + shift, s, gain=gain, follow=False)  # type: ignore[arg-type]
        for s in stems
        if end - begin > 1e-6
    ]


def voice_out(ctx: TransitionContext, begin: float, spec: Spec, *, dry: bool = True) -> list[Clip]:
    """The outgoing voice alone up to a word edge, with its last word repeated quietly after it.

    dry=False: only the repeats, where the words are still in the whole record.
    """
    stop, tail = float(spec["stop"]), float(spec["tail"])
    last, cut = float(spec["last"]), beats(ctx, float(spec.get("fade_ms", FADE_MS)))
    guard = beats(ctx, 4)
    echo = Echo(
        0.5,
        # Nothing of the word after the edge gets in: the send is shut before it.
        ((last - guard, 0), (last, 1), (stop - cut, 1), (stop - guard / 4, 0)),
        ((stop, float(spec["feedback"])),),
        ((stop - cut, 0), (stop, float(spec["wet"])), (stop + tail, 0)),
        0.6,
    )
    gain: Lane = ((stop - cut, 1), (stop - guard / 4, 0)) if dry else ((begin, 0),)
    size, shift = stop + tail - begin, float(spec.get("shift", 0))
    return [Clip("a", begin, size, begin + shift, "vocals", gain=gain, echo=echo, follow=False)]


def early(ctx: TransitionContext) -> float:
    """The mixdown hands over 12 ms before the beat, so that no hit loses its start. Beats."""
    return beats(ctx, 1000 * EARLY / SR)


def over(ctx: TransitionContext, beat: float) -> float:
    """Where an old clip has to end to be gone on the beat itself, for on_beat() to take over."""
    return beat + beats(ctx, 1000 * (EARLY - EDGE) / SR)


def whole_frame(song_s: float) -> float:
    """The frame a stem is read from for this moment, counted the way the approved clips were read: from
    0.55 s ahead in a 44.1 kHz file. A frame more or less is nothing to the ear, but the stretcher then sets
    the waves differently and the clip isn't the approved one any more."""
    first = max(0, round((song_s - 0.55) * 44100)) / 44100
    frame = (song_s - first) * SR
    return round(frame, 2) + first * SR + (0.01 if round(frame, 2) <= frame else -1e-4)


def on_beat(clip: Clip, plan: RenderPlan, ctx: TransitionContext, song_s: float | None = None) -> Clip:
    """Hands over right on the beat instead, as the approved clips do, from a whole frame of the song.

    The time stretcher then starts on the downbeat too, which keeps the first kick as sharp as it is there.
    song_s: that moment in the song, where it is known better than from a straight line of beats.
    """
    side, tempo = ctx.out if clip.deck == "a" else ctx.in_, TempoMap(list(plan.tempo))
    begin = clip.at + early(ctx)
    heard = (round(tempo.seconds(begin) * SR) - EARLY) / SR  # when the mixdown really starts it
    ahead = (heard - tempo.seconds(begin)) * tempo.bpm_after(begin) / 60 * side.fold
    song = side.cue_s + clip.src * 60 / side.bpm if song_s is None else song_s
    src = (whole_frame(song) / SR - side.cue_s) * side.bpm / 60 - ahead
    return replace(clip, at=begin, src=src, beats=clip.beats - early(ctx))


def handover(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> list[Clip]:
    """The engine's bass swap from the swap on. The new song is held back until then, so it needs no fade or
    bass cut of its own; the old one leaves as the engine has it, without bass, but sooner."""
    swap, gone, level = plan.land, plan.land + float(spec["gone"]), float(spec["level"])
    ring, quick = beats(ctx, RING_MS), beats(ctx, 40)
    clips: list[Clip] = []
    for c in plan.clips:
        if c.deck == "a":
            clips += [
                on_beat(replace(c, at=swap, src=c.src + swap - c.at, beats=gone - swap, source=stem,
                        gain=fade(swap, gone, level, 0.0), high_db=((swap, 0.0), (gone, -9.0)),
                        low_db=((swap, 0.0), (swap + quick, KILL_DB))), plan, ctx)
                for stem in spec["stems"]
            ]  # fmt: skip
        else:
            begin = max(c.at, swap)
            if c.at + c.beats <= begin:
                continue
            c = replace(c, at=begin, src=c.src + (begin - c.at) * ctx.in_.fold, beats=c.at + c.beats - begin,
                        gain=((begin, 1.0),), low_db=None, mid_db=None)  # fmt: skip
            apart = min(SEPARATE, c.beats / 2) if c.source == "mix" and begin == swap else 0.0
            if apart:
                clips += [
                    on_beat(replace(c, beats=apart, source=s), plan, ctx, spec.get("lands_s")) for s in STEMS
                ]
                c = replace(c, at=begin + apart, src=c.src + apart * ctx.in_.fold, beats=c.beats - apart)
            elif begin == swap:
                c = on_beat(c, plan, ctx, spec.get("lands_s"))
            clips.append(c)
    if level < 1:
        clips.append(on_beat(
            Clip("a", swap, ring, swap, "drums", low_db=((swap, 0.0), (swap + quick, KILL_DB)),
                 gain=((swap, 1 - level), (swap + ring, 0)), follow=False), plan, ctx))  # fmt: skip
    return clips


def quick_cuts(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> RenderPlan:
    """The two drops trade first beats twice, then the engine's swap lands on the downbeat. Same edits and
    12 ms fades as the approved clips. The old voice runs through and ends its line over the new beat."""
    swap, cut = plan.land, beats(ctx, FADE_MS)
    seam = swap - 6.5
    lane: list[tuple[float, float]] = [(seam, 1)]
    clips = old(plan.start, seam, ("mix",))
    for back, deck in ((6, "b"), (5, "a"), (2, "b"), (1, "a")):
        a, z = swap - back, swap - back + 1
        lane += [(a, 1), (a + cut, 0), (z - cut, 0), (z, 1)]
        gain: Lane = ((a, 0), (a + cut, 1), (z - cut, 1), (z, 0))
        src = float(spec["hit"] if deck == "b" else spec["one"])
        hits = [Clip(deck, a, 1, src, stem, gain=gain) for stem in BACKING]  # type: ignore[arg-type]
        clips += [on_beat(hit, plan, ctx) for hit in hits] if deck == "b" else hits
    clips += old(seam, over(ctx, swap), BACKING, tuple(lane))
    clips += voice_out(ctx, seam, spec["voice"])
    clips += handover(plan, ctx, spec["after"])
    return replace(plan, clips=tuple(clips), cues=(*plan.cues, _echo(spec["voice"]), FxCue("drop", swap, 1)))


def rewind(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> RenderPlan:
    """The record spins back into the engine's swap, and that restarts the beat.

    spin ["other"]: only the melody spins under the voice and the drums. The three music stems: everything
    but the voice spins, and the voice ends its line over it. ["mix"]: the voice was done, all of it spins.
    """
    swap, size, source = plan.land, float(spec["beats"]), spec["spin"]
    begin, stop = swap - size, over(ctx, swap)
    whole = source != ["other"]
    spin = Backspin(fast=float(spec["fast"]), slow=float(spec["slow"]), end_gain=float(spec["end_gain"]))
    take = spin.source_beats(size)
    off, drums = beats(ctx, 20), float(spec["drums"])
    voice = spec["voice"]
    seam = min(begin - 1, float(voice["last"]) - 0.25)
    clips = old(plan.start, seam, ("mix",))
    clips += voice_out(ctx, seam, voice)
    clips += old(seam, stop, ("drums",), ((begin, 1), (begin + 0.05, drums)))
    clips += old(seam, stop, ("other",), ((begin - off, 1), (begin, 0)))
    clips += old(seam, stop, ("bass",), ((begin - off, 1), (begin, 0)) if whole else ((seam, 1),))
    clips += [
        Clip("a", begin, size, begin - take, s, fn=spin, src_beats=take, gain=((begin, float(spec["gain"])),))
        for s in source
    ]
    clips += handover(plan, ctx, spec["after"])
    cues = (*plan.cues, FxCue("backspin", begin, size), FxCue("drop", swap, 1))
    return replace(plan, clips=tuple(clips), cues=cues)


def acapella(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> RenderPlan:
    """The engine's long bass swap with one voice and one beat at a time: the new voice over the old beat, and
    from the swap on over its own."""
    swap, enters, lead = plan.land, float(spec["enters"]), float(spec["lead"])
    cut = float(spec["voice"]["stop"])
    clips = old(lead, cut, ("mix",)) + old(cut, over(ctx, swap), BACKING)
    if float(spec["voice"]["wet"]):
        clips += voice_out(ctx, lead, spec["voice"], dry=False)
    # One clip for the voice, so that nothing is heard in it when its own beat comes in under it.
    after = handover(plan, ctx, spec["after"])
    sung = next(c for c in after if c.deck == "b" and c.source == "vocals")
    # Shut until its line begins, then as loud as the old voice was, and itself again for the last four bars.
    sings, level = float(spec["sings"]) + early(ctx), float(spec["gain"])
    fade, itself = beats(ctx, FADE_MS), swap - 16
    held = max(sings + fade, itself - 4)
    fade_in: Lane = ((sings, 0), (sings + fade, level), (held, level), (max(itself, held + 1), 1))
    whole = replace(sung, at=enters, src=sung.src - (sung.at - enters) * ctx.in_.fold,
                    beats=sung.at + sung.beats - enters, gain=fade_in)  # fmt: skip
    clips += [on_beat(whole, plan, ctx, float(spec["enters_s"])) if c is sung else c for c in after]
    if "ahead" in spec:
        clips.append(_ahead(whole, ctx, spec["ahead"], level))
    return replace(plan, clips=tuple(clips), start=lead, cues=(*plan.cues, _echo(spec["voice"])))


def _ahead(voice: Clip, ctx: TransitionContext, line: Spec, level: float) -> Clip:
    """The first line of the new voice, whole beats before its place, with all up to the next line, so that
    nothing of it is cut. A quiet echo of its last word goes into what it leaves open."""
    begin, end = float(line["from"]), float(line["to"])
    at_, size, fade = begin - float(line["by"]) + early(ctx), end - begin, beats(ctx, FADE_MS)
    stop, last = at_ + float(line["stop"]) - begin, at_ + float(line["last"]) - begin
    guard, tail = beats(ctx, 4), min(2.0, end + early(ctx) - stop)
    gain: Lane = ((at_, 0), (at_ + fade, level), (at_ + size - fade, level), (at_ + size, 0))
    echo = Echo(
        0.5,
        ((last - guard, 0), (last, 1), (stop - fade, 1), (stop - guard / 4, 0)),
        ((stop, QUIET_ECHO[0]),),
        ((stop - fade, 0), (stop, QUIET_ECHO[1] * level), (stop + tail, 0)),
        0.6,
    )
    src, length = voice.src + (begin - voice.at) * ctx.in_.fold, max(size, stop + tail - at_)
    return replace(voice, at=at_, src=src, beats=length, gain=gain, echo=echo)


def _elsewhere(clip: Clip, bed: Spec) -> list[Clip]:
    """From a beat on, the old beat comes from some bars further on: the record stops under the reply. Where
    the keys clash its melody waits until the reply is over."""
    if clip.deck == "b" or clip.fn or clip.source == "vocals":
        return [clip]
    begin, more = float(bed["from"]), float(bed["more"])
    joins = begin if clip.source != "other" else max(begin, float(bed["melody"]))
    end, parts = clip.at + clip.beats, []
    if clip.at < begin:
        parts.append(replace(clip, beats=min(end, begin) - clip.at))
    if end > joins:
        at_ = max(clip.at, joins)
        parts.append(replace(clip, at=at_, beats=end - at_, src=clip.src + at_ - clip.at + more))
    return parts


def reply(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> list[Clip]:
    """The new song's line, in the old song's time. Its last word is thrown quietly while it is still said,
    and rings on over the old beat."""
    if spec.get("on"):
        return [going_on(plan, ctx, spec)]
    enters, ends, last = (float(spec[k]) for k in ("enters", "stop", "last"))
    up, ring, src = beats(ctx, FADE_MS), ends + RING, float(spec["src_s"])
    tail = Echo(
        0.5, ((ends - 1.02, 0), (ends - 1, 1), (ends - up, 1), (ends, 0)), ((ends, 0.7), (ring, 0.5)),
        ((ends - 0.02, 0), (ends, float(spec["wet"])), (ring - 1, 0.6 * float(spec["wet"])), (ring, 0)), 0.5,
    )  # fmt: skip
    first = enters + early(ctx)
    line = Clip("b", enters, ring - enters, 0.0, "vocals", echo=tail,
                gain=((first, 0), (first + up, 1), (ends - up, 1), (ends, 0)))  # fmt: skip
    line = on_beat(line, plan, ctx, src)
    throw = Echo(0.5, ((last - 1e-3, 0), (last, 1), (ends - up, 1), (ends, 0)), ((last, 0.25),),
                 ((last, 0.15), (ends + 1, 0.15), (ends + 2, 0)), 0.7)  # fmt: skip
    return [line, replace(line, gain=((last, 0),), echo=throw)]


def going_on(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> Clip:
    """The new voice from its reply on, without a break, up to where its own beat has come in under it."""
    enters, land = float(spec["enters"]), plan.land
    match, src = spec["match"], float(spec["src_s"])
    first, level = enters + early(ctx), 10 ** (float(match["db"]) / 20)
    back = max(first + 1, land - 4)  # brought nearer to the voice it answers, and itself again at the landing
    clip = Clip(
        "b", enters, land - enters, (src - ctx.in_.cue_s) * ctx.in_.bpm / 60, "vocals",
        gain=((first, 0), (first + beats(ctx, FADE_MS), level), (back, level), (land, 1)),
        low_db=((back, float(match["low"])), (land, 0)) if match["low"] else None,
        high_db=((back, float(match["high"])), (land, 0)) if match["high"] else None,
    )  # fmt: skip
    return on_beat(clip, plan, ctx, src)


def front(plan: RenderPlan, ctx: TransitionContext, spec: Spec, until: float) -> list[Clip]:
    """Question and reply over the old beat, which runs on to `until`, where the engine's move takes over."""
    voice, enters = spec["voice"], float(spec["enters"])
    if float(voice["stop"]) > enters + 1e-6:
        raise ValueError("The reply would start before the line it answers is over.")
    seam, shift = max(plan.start, float(voice["last"]) - 0.25), float(spec["shift"])
    if spec.get("bed"):  # from there on the beat comes from elsewhere, and the voice doesn't
        seam = max(plan.start, min(seam, float(spec["bed"]["from"])))
    clips = old(plan.start, seam, ("mix",), shift=shift)
    if spec.get("rest") is not None:
        at_, until_ = float(spec["rest"]), float(spec["bed"]["from"])
        echo = Echo(0.5, ((at_ - 1.02, 0), (at_ - 1, 1), (at_ - 0.02, 1), (at_, 0)), ((at_, 0.8),),
                    ((at_ - 0.02, 0), (at_, 0.7), (until_, 0.5), (until_ + 0.5, 0)), 0.4)  # fmt: skip
        clips += [Clip("a", at_ - 1.1, until_ + 0.5 - at_ + 1.1, at_ - 1.1 + shift, stem, echo=echo,
                       gain=((plan.start, 0),), follow=False) for stem in BACKING]  # fmt: skip
    clips += old(seam, until, ("drums", "bass"), shift=shift)
    # Where the keys clash, the old melody steps back once the new voice goes on over it.
    low = spec.get("quiet")
    lane: Lane = ((float(low), 1), (float(low) + 4, 0.35)) if low is not None else ((0.0, 1.0),)
    clips += old(seam, until, ("other",), lane, shift=shift)
    sung = voice_out(ctx, seam, voice | {"shift": shift})[0]
    if spec.get("wordplay"):
        stop = float(voice["stop"])
        sweep = Sweep("hpf", ((max(seam, stop - 0.75), 45.0), (stop, 780.0)))
        sung = replace(sung, sweeps=(sweep,))
    return clips + [sung] + reply(plan, ctx, spec)


def pickup(plan: RenderPlan, ctx: TransitionContext, first: float) -> list[Clip]:
    """The words of the new song's line that come before its downbeat (`first` < 0 beats)."""
    if first >= 0:
        return []
    begin = plan.land + first / ctx.in_.fold
    gain: Lane = ((begin, 0), (begin + beats(ctx, FADE_MS), 1))
    return [Clip("b", begin, plan.land - begin, first, "vocals", gain=gain)]


def answer(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> RenderPlan:
    """The new song's line replies over the old beat and, where it can, simply goes on from there. Its beat
    comes in by the engine's own move, made for how far apart the songs are: a bass swap that both beats run
    through, a climb, or an echo out."""
    then, voice, land, on_ = spec["then"], spec["voice"], plan.land, bool(spec.get("on"))
    # Keep the last word audible across the gap, fading within the first reply.
    if spec.get("wordplay"):
        stop = float(voice["stop"])
        tail = min(float(spec["stop"]), float(spec["enters"]) + 1.5) - stop
        voice = voice | {"tail": tail, "wet": 0.38, "feedback": 0.48}
        spec = spec | {"voice": voice}
    shift = float(spec["shift"])
    if spec["with"] == "bass_swap":
        begin, end = float(then["from"]), over(ctx, land)
        clips = front(plan, ctx, spec, end)
        # Count whole bars back from the incoming downbeat, even for fractional reply ends.
        tease = then["tease"]
        if spec.get("wordplay"):
            begin = land - 4 * int((land - begin) / 4)
            if begin >= land:
                tease = ()
        for stem in tease:
            clips.append(Clip(
                "b", begin, end - begin, float(then["src"]) + (begin - land) * ctx.in_.fold, stem,
                gain=fade(begin, land, 0.0, float(then["loud"])), low_db=((begin, KILL_DB),),
                sweeps=(Sweep("hpf", ((begin, 900.0), (land, 200.0))),),
            ))  # fmt: skip
        after = [replace(c, src=c.src + shift) if c.deck == "a" else c for c in handover(plan, ctx, then)]
        if on_:  # one clip for the voice, so that nothing is heard in it when its own beat takes over
            sung = next(c for c in after if c.deck == "b" and c.source == "vocals")
            line = next(c for c in clips if c.deck == "b" and c.source == "vocals")
            clips.remove(line)
            after[after.index(sung)] = replace(line, beats=sung.at + sung.beats - line.at)
        clips += after
    elif spec["with"] == "tempo_jump":
        # The engine's climb as it is. Only what it plays of the old song before that is the recipe's.
        clips = front(plan, ctx, spec, float(then["climb"]))
        clips += [replace(c, src=c.src + float(then["more"])) if c.deck == "a" else c for c in plan.clips
                  if c.deck == "b" or c.fn is not None]  # fmt: skip
    else:
        stop = ctx.exit_beat
        clips = front(plan, ctx, spec, stop)
        clips += [replace(c, src=c.src + shift) if c.deck == "a" else c for c in plan.clips
                  if c.deck == "b" or c.fn is not None or c.at >= stop - 1e-6]  # fmt: skip
    clips += pickup(plan, ctx, float(spec.get("pickup", 0)))
    if bed := spec.get("bed"):
        clips = [part for c in clips for part in _elsewhere(c, bed)]
    cues = [c for c in plan.cues if c.name != "echo" or c.at >= land - 1e-6]
    word = (_echo(voice),) if float(voice["wet"]) else ()
    ring = () if on_ else (FxCue("echo", float(spec["stop"]), RING, {"beats": 0.5, "feedback": 0.7}),)
    return replace(plan, clips=tuple(clips), cues=(*word, *ring, *cues))


def tease(plan: RenderPlan, ctx: TransitionContext, spec: Spec) -> RenderPlan:
    """Bars before the engine's transition, a taste of the next hook over the old beat: it opens up on a
    filter, plays, and leaves on a rising filter and an echo. Then the old song has its voice back."""
    begin, size, src = float(spec["at"]), float(spec["beats"]), float(spec["src"])
    until, lead, join = begin + size, float(spec["lead"]), plan.start
    back, enters, stop = (float(spec[k]) for k in ("back", "enters", "stop"))
    voice, under, tail, level = spec["voice"], float(spec["under"]), float(spec["tail"]), float(spec["gain"])
    cut = float(voice["stop"])
    clips = old(lead, cut, ("mix",)) + voice_out(ctx, lead, voice, dry=False)
    clips += old(cut, back, ("drums", "bass"))
    clips += old(cut, back, ("other",), ((begin, 1), (begin + 1, under), (until - 1, under), (until, 1)))
    clips += old(back, back + 2, BACKING)
    clips += old(back, back + 2, ("vocals",), ((back, 0), (back + beats(ctx, FADE_MS), 1)))
    clips += old(back + 2, join, ("mix",))
    up, down = enters + beats(ctx, FADE_MS), stop - beats(ctx, FADE_MS)
    clips.append(
        Clip(
            "b", enters, stop + tail - enters, src + (enters - begin) * ctx.in_.fold, "vocals",
            gain=((enters, 0), (up, level), (down, level), (stop, 0)),
            sweeps=(
                Sweep("lpf", ((begin, 700.0), (begin + size / 4, 9000.0))),
                Sweep("hpf", ((begin, 220.0), (until - 4, 220.0), (until, 1800.0))),
            ),
            echo=Echo(
                0.5, ((stop - 2, 0), (stop - 1.9, level), (down, level), (stop, 0)), ((stop, 0.6),),
                ((stop - 2, 0), (stop, 0.75), (stop + tail, 0)), 0.5,
            ),
        )
    )  # fmt: skip
    cues: tuple[FxCue, ...] = (
        _echo(voice),
        FxCue("filter", begin, size / 4, {"kind": "lpf", "from_hz": 700.0, "to_hz": 9000.0}),
        FxCue("filter", until - 4, 4, {"kind": "hpf", "from_hz": 220.0, "to_hz": 1800.0}),
        FxCue("echo", stop, tail, {"beats": 0.5, "feedback": 0.6}),
    )
    after = plan.clips
    if "blend" in spec:
        blend = spec["blend"]
        after = tuple(one_voice(plan.clips, ctx, float(blend["stop"]), float(blend["opens"])))
        clips += voice_out(ctx, float(blend["stop"]) - 2, blend, dry=False)
        cues = (*cues, _echo(blend))
    return replace(plan, clips=(*clips, *after), start=lead, cues=(*cues, *plan.cues))


def one_voice(clips: Sequence[Clip], ctx: TransitionContext, stop: float, opens: float) -> list[Clip]:
    """The engine's clips with the old voice up to `stop` and the new one from `opens`. Everything else of
    both songs stays as the engine has it."""
    made: list[Clip] = []
    for c in clips:
        if c.fn or c.source not in ("mix", "vocals"):
            made.append(c)
            continue
        end, fold = c.at + c.beats, ctx.in_.fold if c.deck == "b" else ctx.out.fold
        turn = min(end, max(c.at, opens if c.deck == "b" else stop))
        for lo, hi, sung in ((c.at, turn, c.deck == "a"), (turn, end, c.deck == "b")):
            if hi - lo < 1e-6:
                continue
            part = replace(c, at=lo, beats=hi - lo, src=c.src + (lo - c.at) * fold)
            if sung:
                made.append(part)
            elif c.source == "mix":
                made += [replace(part, source=stem) for stem in BACKING]
    return made


def _echo(voice: Spec) -> FxCue:
    return FxCue(
        "echo",
        float(voice["stop"]),
        float(voice["tail"]),
        {"beats": 0.5, "feedback": float(voice["feedback"])},
    )


def ease(plan: RenderPlan, spec: Spec) -> RenderPlan:
    """The new song comes up over some beats where its first bar is far louder than the old beat was."""
    lane: Lane = ((plan.land, 10 ** (float(spec["db"]) / 20)), (plan.land + float(spec["beats"]), 1))
    return replace(
        plan,
        clips=tuple(
            replace(c, gain=times(c.gain, lane))
            if c.deck == "b" and c.fn is None and c.at >= plan.land - 1e-6
            else c
            for c in plan.clips
        ),
    )


LAYERS: dict[str, Callable[[RenderPlan, TransitionContext, Spec], RenderPlan]] = {
    "quick_cuts": quick_cuts,
    "rewind": rewind,
    "acapella": acapella,
    "answer": answer,
    "tease": tease,
}


def on(plan: RenderPlan, ctx: TransitionContext, layer: Spec | None) -> RenderPlan:
    """The engine's plan with the stored moment on it."""
    if not layer:
        return plan
    if layer.get("shift_b"):
        plan = shifted(plan, 0, float(layer["shift_b"]))
    if kind := layer.get("kind"):
        plan = LAYERS[kind](plan, ctx, layer)
    return ease(plan, layer["ease"]) if layer.get("ease") else plan


def together(plan: RenderPlan, least: float = 0.15, step: float = 0.05) -> float:
    """Beats in which something of both songs is on, by the gain lanes. Echoes and swells don't count."""
    played = [c for c in plan.clips if type(c.fn).__name__ != "ReverseSwell"]
    count = 0
    for i in range(int((plan.tail_end - plan.start) / step)):
        x = plan.start + i * step
        count += len({c.deck for c in played if c.at <= x < c.at + c.beats and at(c.gain, x) > least}) == 2
    return round(count * step, 1)
