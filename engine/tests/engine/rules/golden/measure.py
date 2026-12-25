"""Measure the golden moves again from the audio. Local only: needs golden_src/ and the analysed library.

    python measure.py <golden_src> <out.json>

Voices and pitch are read with the engine's own rules code, so a hand-made mix and an app mix are judged
alike.
Writes numbers and labels, never audio or words.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import soundfile as sf
from placements import SONGS, Move, Put, every

from dj import analysis
from dj.analysis import lyrics
from dj.analysis.stems import CHROMA_RATE, pitch_classes, pitch_rank
from dj.config import load_config
from dj.engine import lines, points
from dj.engine.tracks import StemStore
from dj.engine.transitions.wild import cuts, rules
from dj.engine.transitions.wild.keys import clash

STEP = rules.STEP
BEAT = ("m", "i", "d", "b", "bo", "db")  # parts that keep time
TUNE = ("m", "i", "o", "bo")
SUNG = ("m", "v")


class Library:
    def __init__(self, ids: dict[str, str]) -> None:
        self.ids, self.held = ids, {}

    def song(self, name: str) -> SimpleNamespace:
        if name not in self.held:
            tid = self.ids[SONGS[name][0]]
            found = analysis.load_cached(tid)
            words = lyrics.load(tid)
            assert found and words, name
            beats = np.array(found.beats)
            zero = SONGS[name][1]
            zero = int(np.argmin(abs(beats - found.downbeats[0]))) if zero is None else zero
            self.held[name] = SimpleNamespace(tid=tid, a=found, beats=beats, zero=zero, words=words)
        return self.held[name]


def clock(put: Put) -> tuple[np.ndarray, np.ndarray]:
    """(mix time, source beats after put.first's own clock start) of a part with a moving tempo."""
    at = np.array(put.bpm)
    at = np.r_[at, at[-1] + (at[-1] - at[-2]) * np.arange(1, 9)]
    return at, np.arange(len(at))


def pieces(library: Library, move: Move) -> list[cuts.Piece]:
    """The voices of a move for cuts.find(). Beats are counted on the clock of the groove that plays then."""
    steady = [
        clock(p) for p in move.puts if isinstance(p.bpm, tuple) and p.part in ("d", "m", "i", "bo", "o")
    ]

    def beat(time: float) -> float:
        for at, count in steady:
            if at[0] - 1e-6 <= time <= at[-9] + 1e-6:
                return float(np.interp(time, at, count))
        return (time - move.land) / move.beat

    made = []
    for put in move.puts:
        if put.part not in SUNG:
            continue
        song = library.song(put.song)
        first, last = span(song, put)
        if isinstance(put.bpm, tuple):
            at, count = clock(put)
            zero = float(np.interp(put.at, at, count))
            end = float(np.interp(zero + last - first, count, at))
        else:
            at, count = np.array([put.at, put.at + 600 / put.bpm]), np.array([0.0, 10.0])
            zero, end = 0.0, put.at + (last - first) * 60 / put.bpm

        def source(
            time, song=song, first=first, at=at, count=count, zero=zero, bpm=put.bpm, start=put.at
        ):
            passed = (
                np.interp(time, at, count) - zero if isinstance(bpm, tuple) else (time - start) * bpm / 60
            )
            return float(seconds(song, first + passed))

        ringing = put.echo or bool(move.throw and put.deck == "a" and put.song == move.old)
        fades = (put.ms[0] / 1000, put.ms[1] / 1000)
        made.append(cuts.Piece(put.song, put.at, end, source, beat, *fades, put.chop, ringing))
    return made


def voice_cuts(library: Library, move: Move, path: Path) -> tuple[dict, list[cuts.Cut]]:
    """The seven checks' values for one move, and every cut behind them."""
    words = {p.song: library.song(p.song).words for p in move.puts}
    found = [c for c in cuts.find(pieces(library, move), words, move.end)
             if move.begin - 0.05 <= c.time <= move.end - 0.05]  # fmt: skip
    spikes = []
    for cut in found:
        audio, rate = read(path, max(0.0, cut.time - 0.25), cut.time + 0.25)
        spikes.append(cuts.spike_db(audio, round(min(cut.time, 0.25) * rate), rate))
    values = asdict(cuts.worst(found))
    values["spike_db"] = max((x for x in spikes if x is not None), default=None)
    return values, found


def sample_path(move: Move, source: Path) -> Path:
    return source / ("mix_wild" if move.sample == "mix_wild.wav" else "samples") / move.sample


def seconds(song: SimpleNamespace, beat: np.ndarray | float) -> np.ndarray:
    return np.interp(song.zero + np.asarray(beat, float), np.arange(len(song.beats)), song.beats)


def span(song: SimpleNamespace, put: Put) -> tuple[float, float]:
    """First and last source beat."""
    if isinstance(put.first, str):
        at, plus = re.fullmatch(r"@([\d.]+)(?:\+([\d.]+))?", put.first).groups()
        first = int(np.argmin(abs(song.beats - float(at)))) - song.zero + float(plus or 0)
        return first, first + put.last
    return put.first, put.last


def places(song: SimpleNamespace, put: Put, times: np.ndarray) -> np.ndarray:
    """Source time heard at every mix time, nan where the part is silent."""
    first, last = span(song, put)
    if isinstance(put.bpm, tuple):
        clock = np.array(put.bpm)
        clock = np.r_[clock, clock[-1] + (clock[-1] - clock[-2]) * np.arange(1, 9)]
        beat = (
            first
            + np.interp(times, clock, np.arange(len(clock)))
            - np.interp(put.at, clock, np.arange(len(clock)))
        )
        until = np.interp(
            np.interp(put.at, clock, np.arange(len(clock))) + last - first, np.arange(len(clock)), clock
        )
    else:
        beat = first + (times - put.at) * put.bpm / 60
        until = put.at + (last - first) * 60 / put.bpm
    return np.where((times >= put.at - 1e-6) & (times < until), seconds(song, beat), np.nan)


def gains(put: Put, on: np.ndarray) -> np.ndarray:
    level = np.zeros(len(on))
    at = np.flatnonzero(on)
    if len(at):
        level[at] = put.gain * np.linspace(*put.fade, len(at))
    return level


def speed(song: SimpleNamespace, put: Put) -> float:
    """How far the part is stretched, 0.1 = 10% faster or slower than the record."""
    if put.cut or put.chop:
        return 0.0
    first, last = span(song, put)
    if isinstance(put.bpm, tuple):
        steps = np.diff(np.array(put.bpm))
        n = min(len(steps), int(last - first))
        own = np.diff(seconds(song, first + np.arange(n + 1)))
        rate = own / steps[:n]
        rate = np.convolve(
            rate, np.ones(min(4, n)) / min(4, n), "valid"
        )  # a bar of beats, not analysis jitter
    else:
        rate = np.array([(seconds(song, last) - seconds(song, first)) / ((last - first) * 60 / put.bpm)])
    return float(np.max(np.abs(rate - 1)))


def voice(
    library: Library, move: Move, deck_song: str, times: np.ndarray
) -> tuple[rules._Singing, list, str]:
    song = library.song(deck_song)
    parts = [p for p in move.puts if p.song == deck_song and p.part in SUNG]
    deck = (
        "a" if deck_song == move.old and move.old != move.new and all(p.deck == "a" for p in parts) else "b"
    )
    words = (lines.sure if deck == "b" else lines.heard)(song.words, song.a)
    level = np.zeros(len(times))
    where: list[list[tuple[float, bool]]] = [[] for _ in times]
    for put in parts:
        at = places(song, put, times)
        gain = gains(put, ~np.isnan(at))
        for i in np.flatnonzero(gain > rules.ON):
            where[i].append((float(at[i]), put.part == "v"))
            level[i] = max(level[i], gain[i] * words.level(at[i] - 0.02, at[i] + 0.02))
    sung = rules._Singing(where, level)
    plan = SimpleNamespace(tempo=((0.0, 60.0),), start=float(times[0]))
    return sung, rules._edges(sung, words, plan, deck, 60 / song.a.bpm), deck


STEMS = {
    "m": ("drums", "bass", "other", "vocals"),
    "i": ("drums", "bass", "other"),
    "bo": ("bass", "other"),
    "db": ("drums", "bass"),
    "d": ("drums",),
    "b": ("bass",),
    "o": ("other",),
    "v": ("vocals",),
}


def layer(
    library: Library, store, move: Move, puts: list[Put], times: np.ndarray, only: tuple[str, ...] = ()
) -> np.ndarray:
    """These parts by themselves at the scripts' gains, rebuilt from the stems. Good for levels, not for
    listening:
    speed changes shift the pitch."""
    out = np.zeros((len(times), 2), np.float32)
    for put in puts:
        song = library.song(put.song)
        at = places(song, put, times)
        on = np.flatnonzero(~np.isnan(at))
        if not len(on):
            continue
        gain = np.float32(10 ** (song.a.gain_db_to_target / 20)) * gains(put, ~np.isnan(at))[on, None]
        for name in STEMS[put.part]:
            if only and name not in only:
                continue
            audio = store(song.tid, name)
            i = np.clip(np.round(at[on] * rules.SR).astype(int), 0, len(audio) - 1)
            out[on] += (audio[i] * gain).astype(np.float32)
    return out


def leaving(library: Library, move: Move, times: np.ndarray) -> tuple[float | None, float]:
    """(beats between the first and the last of the old song's voice, bass and melody to leave, None while
    something of either song plays across the landing; when the last one stops)."""
    last: dict[str, float] = {}
    fresh = np.inf
    for put in move.puts:
        song = library.song(put.song)
        at = places(song, put, times)
        level = gains(put, ~np.isnan(at))
        heard = np.flatnonzero(level > rules.ON)
        if not len(heard):
            continue
        if put.deck != "a" or move.old == move.new:
            fresh = min(fresh, times[heard[0]])
            continue
        for name in STEMS[put.part]:
            last[name] = max(last.get(name, -np.inf), times[heard[-1]])
    old = {k: v for k, v in last.items() if k != "drums"}
    stop = max(last.values(), default=-np.inf)
    if move.old == move.new or fresh < move.land - move.beat / 2 or stop > move.land + 0.12 or len(old) < 3:
        return None, stop
    return round((max(old.values()) - min(old.values())) / move.beat, 2), stop


def runs_s(flags: np.ndarray, step: float) -> float:
    return max(((b - a) * step for a, b in rules._runs(flags, 1)), default=0.0)


def echo(library: Library, store, move: Move, fine: np.ndarray) -> np.ndarray:
    """The scripts' echo throw: (first beat, last beat, delay in beats, gain, repeats, feedback) of the old
    voice."""
    from scipy.signal import butter, sosfilt

    out = np.zeros((len(fine), 2), np.float32)
    if move.throw is None:
        return out
    a, b, step, gain, repeats, back = move.throw
    whole = next(p for p in move.puts if p.deck == "a" and p.part in SUNG)
    at = whole.at + (a - whole.first) * 60 / whole.bpm
    word = layer(library, store, move, [Put("a", move.old, "v", a, b, at, whole.bpm)], fine)
    high = butter(2, 300, "highpass", fs=rules.SR, output="sos")
    for i in range(1, repeats + 1):
        word = sosfilt(high, word, axis=0).astype(np.float32) * back
        late = round(i * step * move.beat * rules.SR)
        out[late:] += word[:-late] * gain
    return out


def read(path: Path, first: float, last: float) -> tuple[np.ndarray, int]:
    from scipy.signal import resample_poly

    rate = sf.info(path).samplerate
    audio, _ = sf.read(
        path, start=round(first * rate), stop=round(last * rate), dtype="float32", always_2d=True
    )
    if rate != rules.SR:
        audio = resample_poly(audio, rules.SR, rate, axis=0).astype(np.float32)
    return audio, rules.SR


def loud(audio: np.ndarray, rate: int) -> float:
    import pyloudnorm

    return float(pyloudnorm.Meter(rate, block_size=0.4).integrated_loudness(audio))


def measure(move: Move, library: Library, source: Path, store) -> dict:
    from scipy.signal import butter, resample_poly, sosfilt

    path = sample_path(move, source)
    lead = min(move.begin, 8 * move.beat)
    first, last = move.begin - lead, move.end
    audio, rate = read(path, first, last)
    times = np.arange(first, last, STEP)
    made: dict = {
        "id": move.id,
        "sample": move.sample,
        "move": move.move,
        "good": move.good,
        "begin_s": round(move.begin, 2),
        "land_s": round(move.land, 2),
    }

    def cut(a: float, b: float) -> np.ndarray:
        return audio[max(0, round((a - first) * rate)) : round((b - first) * rate)]

    # ---- sound
    peak = max(
        np.abs(resample_poly(audio[i : i + rate * 10], 4, 1, axis=0)).max()
        for i in range(0, len(audio), rate * 10)
    )
    made["true_peak_db"] = round(20 * float(np.log10(peak)), 2)
    made["peak_db"] = round(20 * float(np.log10(np.abs(audio).max())), 2)
    bar = 4 * move.beat
    made["loudest_lufs"] = round(rules.loudest_lufs(rules.loudness(audio)), 1)
    made["energy_db"] = (
        round(
            loud(cut(move.land, move.land + 2 * bar), rate) - loud(cut(move.begin - lead, move.begin), rate),
            1,
        )
        if lead > 1
        else None
    )
    made["drop_db"] = round(
        loud(cut(move.land, move.land + bar), rate) - loud(cut(move.land - bar, move.land), rate), 1
    )
    beat = move.beat * rate
    until = cut(first, move.land)
    if len(until) > 7 * 4 * beat:  # the live gate's own measures of the energy around a landing
        made["sag_db"] = round(points.sag(until, len(until), beat), 1)
    else:
        early = max(0.0, move.land - 7 * bar)
        x, _ = read(path, early, move.land)
        made["sag_db"] = round(points.sag(x, len(x), beat), 1) if move.land - early > 5 * bar else None
    before, opens = cut(move.land - 2 * bar, move.land), cut(move.land, move.land + 4 * bar)
    if len(before) < 1.5 * bar * rate:
        before, _ = read(path, max(0.0, move.land - 2 * bar), move.land)
    made["sink_db"] = round(float(10 * np.log10(points.power(before) / points.opening(opens, beat))), 1)
    high = sosfilt(butter(4, 300, "highpass", fs=rate, output="sos"), audio, axis=0)
    low = sosfilt(butter(4, 150, "lowpass", fs=rate, output="sos"), audio, axis=0)
    inside = slice(round((max(move.begin, move.land - 32 * move.beat) - first) / STEP), None)
    for name, x in (("", audio), ("_high", high), ("_low", low)):
        level = rules._db(x)
        usual = float(np.percentile(level, 70))
        made[f"dead{name}_s"] = round(runs_s(level[inside] < usual - 30, STEP), 2)
        made[f"hole{name}_s"] = round(runs_s(level[inside] < usual - 12, STEP), 2)
    # ---- landing
    new = library.song(move.new)
    landing = [p for p in move.puts if p.song == move.new and p.deck != "a"]
    heard = [(p, places(new, p, np.array([move.land + 1e-4]))[0]) for p in landing]
    at = next((float(t) for p, t in heard if not np.isnan(t) and p.part != "v"), None)
    if at is None:  # only the voice is new: the beat under it is the grid
        under = library.song(move.old)
        at = next(
            float(t)
            for p in move.puts
            if p.song == move.old and p.part in BEAT
            if not np.isnan(t := places(under, p, np.array([move.land + 1e-4]))[0])
        )
    else:
        under = new
    bars = np.array(under.a.downbeats)
    nearest = int(np.argmin(abs(bars - at)))
    made["land_beats_off"] = round(abs(float(bars[nearest]) - at) * under.a.bpm / 60, 2)
    made["bars_off_phrase"] = min((abs(nearest - p) for p in under.a.phrases), default=None)
    # ---- voices
    sung = {}
    mid_line = 0
    for name in dict.fromkeys(p.song for p in move.puts if p.part in SUNG):
        one, edges, _ = voice(library, move, name, times)
        sung[name] = one
        mid_line += sum(move.begin - 0.05 <= e.beat <= move.end - 0.05 for e in edges)
    made["mid_line"] = int(mid_line)
    made["cuts"], _ = voice_cuts(library, move, path)
    names = list(sung)
    overlap, clashing = np.zeros(len(times), bool), 0
    for i, x in enumerate(names):
        for y in names[i + 1 :]:
            both = (sung[x].level > 0.3) & (sung[y].level > 0.3)
            overlap |= both
            if both.any():
                clashing = max(clashing, clash(library.song(x).a.key.camelot, library.song(y).a.key.camelot))
    made["two_voices_s"] = round(
        max(
            (rules.both_s(sung[x].level, sung[y].level) for i, x in enumerate(names) for y in names[i + 1 :]),
            default=0.0,
        ),
        2,
    )
    made["two_voices_clash"] = clashing if made["two_voices_s"] else 0
    voiced = np.array([one.level > 0.3 for one in sung.values()])
    total = voiced[:, times >= move.begin].any(axis=0).sum()
    made["one_voice"] = round(1 - float(overlap[times >= move.begin].sum()) / max(1, total), 3)
    # The bottom and every voice gone together.
    low_db = rules._db(low)
    size = min(len(low_db), len(times))
    bare = (low_db[:size] < np.percentile(low_db, 70) - 12) & ~voiced[:, :size].any(axis=0)
    made["no_bass_no_voice_s"] = round(
        runs_s(np.convolve(bare, np.ones(25) / 25, "same")[inside] > 0.8, STEP), 2
    )
    apart, _ = leaving(library, move, times)
    made["leaves_beats_apart"] = apart
    # ---- both songs' bass, as rules.bass_overlap sees it
    fine = np.arange(first, last, 1 / rate)
    deep = [p for p in move.puts if not p.thin]
    olds_ = layer(library, store, move, [p for p in deep if p.deck == "a"], fine, ("drums", "bass"))
    news_ = layer(library, store, move, [p for p in deep if p.deck != "a"], fine, ("drums", "bass"))
    made["two_basslines_s"] = round(rules.bass_overlap_s(olds_, news_), 2) if move.old != move.new else 0.0
    # ---- what is left of the old song right after the landing, for a change with nothing else across it
    made["carry_db"] = None
    if apart is not None and apart < 1:
        tail = echo(library, store, move, fine)
        sample = rules._db(cut(move.land, move.land + 8 * move.beat))
        built = layer(library, store, move, [p for p in move.puts if p.deck != "a"], fine)
        a = round((move.land - first) * rate)
        scale = np.median(sample) - np.median(rules._db(built[a : a + round(8 * move.beat * rate)]))
        ring = (
            rules._db(tail)[a // rules.HOP + 12 : a // rules.HOP + round(move.beat / STEP)].max(initial=-140)
            + scale
        )
        made["carry_db"] = max(-99.0, round(float(ring - np.percentile(rules._db(audio), 75)), 1))
    # ---- key of a voice against the other song's melody
    worst = (0, 0, 0.0)
    for name, one in sung.items():
        for other in dict.fromkeys(p.song for p in move.puts if p.part in TUNE):
            if other == name:
                continue
            bed = np.full(len(times), np.nan)
            for p in move.puts:
                if p.song == other and p.part in TUNE:
                    t = places(library.song(other), p, times)
                    bed = np.where(np.isnan(t) | (gains(p, ~np.isnan(t)) < 0.3), bed, t)
            over = [i for i in np.flatnonzero(one.level > 0.3) if one.places[i] and not np.isnan(bed[i])]
            if len(over) * STEP < 2:
                continue
            total_ = []
            for tid, kind, at_ in (
                (library.song(name).tid, "voice", [one.places[i][0][0] for i in over]),
                (library.song(other).tid, "backing", [bed[i] for i in over]),
            ):
                notes = np.asarray(pitch_classes(tid)[kind], dtype=float)
                total_.append(
                    notes[np.clip(np.round(np.array(at_) * CHROMA_RATE).astype(int), 0, len(notes) - 1)].sum(
                        axis=0
                    )
                )
            found = (
                clash(library.song(name).a.key.camelot, library.song(other).a.key.camelot),
                pitch_rank(*total_),
                round(len(over) * STEP, 1),
            )
            worst = max(worst, found, key=lambda f: (f[0] > 1 or f[1] > 2, f[2]))
    made["voice_key_clash"], made["voice_pitch_rank"], made["voice_over_s"] = worst
    old = library.song(move.old)
    made["key_clash"] = clash(old.a.key.camelot, new.a.key.camelot)
    # ---- tempo
    a, b = old.a.bpm, new.a.bpm
    made["song_bpm_ratio"] = round(b / a, 3)
    made["groove_ratio"] = round(move.ramp[1] / move.ramp[0], 3) if move.ramp[0] else 1.0
    made["bridge"] = move.bridge
    olds = np.zeros(len(times), bool)
    news = np.zeros(len(times), bool)
    for p in move.puts:
        on = ~np.isnan(places(library.song(p.song), p, times)) & (
            gains(p, ~np.isnan(places(library.song(p.song), p, times))) > rules.ON
        )
        if p.deck == "a":
            olds |= on
        else:
            news |= on
    made["shared_beats"] = round(float((olds & news).sum()) * STEP / move.beat, 1)
    gone = np.flatnonzero(olds)
    come = np.flatnonzero(news)
    made["old_left_before_new_s"] = (
        round(max(0.0, (come[0] - gone[-1]) * STEP), 2) if len(gone) and len(come) else 0.0
    )
    made["carries"] = sorted(
        {
            *(["old song"] if len(gone) and times[gone[-1]] > move.land + 0.12 else []),
            *(["new song"] if len(come) and times[come[0]] < move.land - move.beat / 2 else []),
            *move.extras,
        }
    )
    whole, drums = 0.0, 0.0
    for p in move.puts:
        t = places(library.song(p.song), p, times)
        if (~np.isnan(t) & (times >= move.begin)).any():
            far = speed(library.song(p.song), p)
            whole = max(whole, far)
            drums = max(drums, far if p.part in ("m", "i", "d", "db") else 0.0)
    made["stretch"], made["drum_stretch"] = round(whole, 3), round(drums, 3)
    made["window_beats"] = round((move.land - move.begin) / move.beat, 1)
    made["clashing_beats"] = made["shared_beats"] if made["key_clash"] > 1 else 0
    return made


LOGGED_PEAK = {
    "Sample 16 - go wild, fixed.mp3": -1.2
}  # docs/MIX-LOG.md. Only the mp3 is left, and mp3 overshoots
VOICE_ONLY = ("P15a", "P18")  # a voice takes over in mid-bar while the beat plays on: no landing to measure


def entry(raw: dict) -> dict:
    """What the rules look at, and the rest for reading."""
    fits = raw["voice_key_clash"] <= 1 and raw["voice_pitch_rank"] <= 2
    seen = {
        "peak_db": LOGGED_PEAK.get(raw["sample"], raw["peak_db"]), "loudest_lufs": raw["loudest_lufs"],
        "land_beats_off": None if raw["id"] in VOICE_ONLY else raw["land_beats_off"],
        "dead_s": max(raw["dead_s"], raw["dead_high_s"]), "stretch": raw["stretch"],
        "groove": raw["groove_ratio"],
        # In time through the change: both songs together, or a kick of the move's own.
        "bridged": bool(raw["shared_beats"] or "kick" in raw["carries"]), "carry_db": raw["carry_db"],
        "leaves_apart": raw["leaves_beats_apart"], "bare_s": raw["no_bass_no_voice_s"],
        **raw["cuts"], "mid_line": raw["mid_line"],
        "voices_s": raw["two_voices_s"], "one_voice": raw["one_voice"],
        "basslines_s": raw["two_basslines_s"], "off_key_s": 0.0 if fits else raw["voice_over_s"],
        "window_beats": raw["window_beats"], "energy_db": raw["energy_db"],
    }  # fmt: skip
    also = ("true_peak_db", "sag_db", "sink_db", "drop_db", "bars_off_phrase", "voice_key_clash",
            "voice_pitch_rank",
            "drum_stretch", "shared_beats", "carries")  # fmt: skip
    head = {key: raw[key] for key in ("id", "sample", "land_s", "move", "good")}
    return {**head, "facts": seen, "also": {key: raw[key] for key in also}}


def run(source: Path, ids: dict[str, str]) -> list[dict]:
    marks = dict(json.loads((source / "mix_wild/marks.json").read_text())["marks"])
    library = Library(ids)
    store = StemStore(load_config())
    return [
        only_cuts(move, library, source) if move.id == "F7" else entry(measure(move, library, source, store))
        for move in every(marks)
    ]


def only_cuts(move: Move, library: Library, source: Path) -> dict:
    """Sample 8: he rejected its chopped sentences and nothing else, so nothing else is judged."""
    path = sample_path(move, source)
    values, found = voice_cuts(library, move, path)
    times = np.arange(0, move.end, STEP)
    values["mid_line"] = sum(
        len(voice(library, move, name, times)[1]) for name in {p.song for p in move.puts}
    )
    head = {
        "id": move.id,
        "sample": move.sample,
        "land_s": round(move.land, 2),
        "move": move.move,
        "good": False,
    }
    stops = [
        {"at_s": round(c.time, 2), "kind": c.kind, "checks": [r for r, _, _ in cuts.faults([c])],
         "hang_s": c.hang_s, "over_db": c.over_db, "level_db": c.level_db, "inside_s": c.inside_s}
        for c in found
    ]  # fmt: skip
    return {**head, "facts": values, "also": {}, "cuts": stops}


if __name__ == "__main__":
    from dj.brain.library import Library as Songs

    known = {t.id[:8]: t.id for t in Songs(load_config().db_path).tracks()}
    result = run(Path(sys.argv[1]), known)
    Path(sys.argv[2]).write_text(json.dumps(result, indent=1), encoding="utf-8")
