"""What the voice does in a song: words, whole lines, held notes, and where it is safe to cut.

faster-whisper reads the vocal stem. It can be wrong (docs/MIX-FEEDBACK.md rule 9), so every word is checked
against how loud the voice really is there. Repeated, zero-length and silent words become "unknown" stretches:
nobody may cut the vocal inside one, unless the voice is measurably quiet at that spot.

Reading a finished result needs no model and no audio, so transitions can plan with it.
"""

from __future__ import annotations

import os
import re
from bisect import bisect_right
from functools import cached_property, lru_cache
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from dj.analysis.voices import generation, pin
from dj.files import os_path

LYRICS_VERSION = 1
MODEL = "medium.en"  # the one the approved samples were timed with
RATE = 50  # voice level readings per second
QUIET = 0.12  # share of the normal voice level under which nobody is singing: 20 dB under its loud words
REAL = 0.4  # a line quieter than this share isn't worth playing on its own
SLACK_S = 0.07  # word edges are only this accurate
BREATH_S = 0.15  # the voice has to be gone this long before it may be switched on or off there
CLOSURE_S = 0.08  # silence each side of a cut that can't just be a hard consonant
LINE_GAP_S = 0.30
PAUSE_S = 0.60  # nobody holds a line open this long
SENTENCE_GAP_S = 0.10
LONG_LINE_S = 4.5  # rappers don't always breathe: longer lines are split at their best inner gap
SHORT_LINE_S = 0.9
LOOP_TIMES = 5  # the same words this often in a row is the model stuck, not a hook
NOTE_MIN_S = 0.5
NOTE_WOBBLE = 0.35  # semitones, standard deviation


class Word(BaseModel):
    start: float
    end: float
    text: str
    confidence: float


class Span(BaseModel):
    start: float
    end: float


class Line(BaseModel):
    """A phrase as the words suggest it. Its edges can fall between two words: use `phrases` for cutting."""

    start: float
    end: float
    last_word: float  # where its final word starts
    level: float  # loudness against the song's normal voice; 1 = normal
    words: int


class Note(BaseModel):
    """A held, steady sung note."""

    start: float
    end: float
    midi: float
    wobble: float
    level: float


class Transcript(BaseModel):
    """Exactly what the model said. Kept so better rules for lines and junk don't need another slow run."""

    model: str
    words: list[Word]


class Lyrics(BaseModel):
    version: int
    track_id: str
    model: str
    duration_s: float
    words: list[Word]
    unknown: list[Span]  # a voice is there but we don't know what it says
    lines: list[Line]
    notes: list[Note]
    voice: list[int]  # level at RATE per second, percent of normal, 0..255

    def level(self, start: float, end: float) -> float:
        """RMS voice level between two times, 1 = the song's normal."""
        first = max(0, int(start * RATE))
        part = self.voice[first : max(first + 1, round(end * RATE))]
        return float(np.sqrt(np.mean(np.square(part, dtype=np.float64)))) / 100 if part else 0.0

    def quiet(self, at: float, around: float = CLOSURE_S) -> bool:
        first, last = int((at - around) * RATE), int(np.ceil((at + around) * RATE))
        return max(self.voice[max(0, first) : max(0, last)], default=0) < QUIET * 100

    @cached_property
    def breaths(self) -> list[tuple[float, float]]:
        """Every stretch of BREATH_S or more without a voice, measured on the vocal stem."""
        gone = np.asarray(self.voice) < QUIET * 100
        edges = np.flatnonzero(np.diff(np.r_[0, gone.astype(int), 0]))
        runs = [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
        made = [(a / RATE, b / RATE) for a, b in runs if (b - a) / RATE >= BREATH_S]
        return [*made, (len(self.voice) / RATE, float("inf"))]

    def safe(self, at: float, slack: float = 0.03) -> bool:
        """May the voice start or stop here? Only at a breath. A gap between two words isn't enough: that
        chops the sentence, which the listener heard straight away."""
        i = bisect_right(self.breaths, (at + slack, float("inf"))) - 1
        return at < 0 or (i >= 0 and at - slack <= self.breaths[i][1])

    @cached_property
    def ends(self) -> list[tuple[float, float]]:
        """The breaths that finish a sentence. A rapper also breathes in the middle of one."""
        if not self.words:
            return self.breaths
        starts = [(w.start + w.end) / 2 for w in self.words]
        found: list[tuple[float, float]] = []
        inside: list[float] = []  # breaths within the line so far
        for i, (begin, until) in enumerate(self.breaths[:-1]):
            gap = until - begin
            first = bisect_right(starts, until - 0.05)
            following = bisect_right(starts, self.breaths[i + 1][0]) - first
            before = self.words[first - 1].text.rstrip()[-1:] if first else "."
            opens = first < len(self.words) and self.words[first].text.lstrip()[:1].isupper()
            opens = opens and self.words[first].text.strip().split("'")[0] != "I"
            usual = max(inside[-3:], default=BREATH_S)
            if gap >= PAUSE_S:
                done = True
            elif 1 <= following <= 2:
                done = False  # a word or two after a short gap still belong to this line
            else:
                clear = gap >= max(0.3, 1.5 * usual)
                # A comma after a short gap is a list or a half line, so it proves nothing.
                done = clear or before in (".", "?", "!") or (gap >= 0.2 and opens)
            if done:
                found.append((begin, until))
                inside = []
            else:
                inside.append(gap)
        return [*found, self.breaths[-1]]

    def finished(self, at: float, slack: float = 0.03) -> bool:
        """May the voice stop here for good? The sentence has to be over, a breath isn't enough."""
        i = bisect_right(self.ends, (at + slack, float("inf"))) - 1
        return at < 0 or (i >= 0 and at - slack <= self.ends[i][1])

    def between_words(self, at: float) -> bool:
        """In silence or in a gap between two known words. Enough only for chopping a hook word on purpose."""
        if self.quiet(at):
            return True
        if any(s.start - SLACK_S < at < s.end + SLACK_S for s in self.unknown):
            return False
        i = bisect_right([w.start for w in self.words], at) - 1
        return not any(w.start + SLACK_S < at < w.end - SLACK_S for w in self.words[max(0, i - 2) : i + 2])

    @cached_property
    def phrases(self) -> list[Line]:
        """What is sung from the end of one sentence to the next: the only pieces to use on their own."""
        found = []
        for (_, begin), (end, _) in zip(self.ends, self.ends[1:], strict=False):
            missed = max((s.end for s in self.unknown if s.start < end - SLACK_S), default=-1.0) - SLACK_S
            if missed > begin:  # keep the end of the sentence, from the first breath after what was missed
                begin = next((until for _, until in self.breaths if until >= missed), end)
            words = [w for w in self.words if begin - 0.1 <= w.start < end - 0.02]
            if not words:
                continue
            # The echo goes on the last word that can be heard, not on one swallowed or misheard after it.
            heard = [w for w in words if min(self.level(w.start, x) for x in (w.end, w.start + 0.15)) >= REAL]
            if not heard:
                continue
            last = min(max(begin, heard[-1].start), end)
            level = self.level(begin, end)
            found.append(Line(start=begin, end=end, last_word=last, level=level, words=len(words)))
        return found

    def lines_between(self, start: float, end: float, level: float = REAL) -> list[Line]:
        """Whole lines inside a stretch that a voice can really be heard in."""
        return [x for x in self.lines if x.start >= start and x.end <= end and x.level >= level]

    def line_at(self, at: float) -> Line | None:
        """The line being sung at this time."""
        return next((x for x in self.lines if x.start + SLACK_S < at < x.end - SLACK_S), None)


def voice_map(tid: str) -> Lyrics | None:
    with pin(tid):
        return _voice_map(tid)


def _voice_map(tid: str) -> Lyrics | None:
    """Use stem measurements even when transcription failed or hasn't run yet."""
    from dj.analysis.stems import LEVEL_RATE, stem_levels

    known = load(tid)
    if known is not None:
        return known
    levels = stem_levels(tid).get("vocals")
    if not levels:
        return None
    # The coarser meter averages consonants away. Require quiet neighbours too.
    samples = np.asarray(levels)
    padded = np.pad(samples, 1, mode="edge")
    loud = np.maximum.reduce([padded[i:i + len(samples)] for i in range(3)])
    index = np.arange(len(samples) * RATE // LEVEL_RATE) * LEVEL_RATE // RATE
    voice = np.minimum(255, 2 * loud[index]).tolist()
    return Lyrics(version=LYRICS_VERSION, track_id=tid, model="levels", duration_s=len(voice) / RATE,
                  words=[], unknown=[], lines=[], notes=[], voice=voice)


def voice_level(vocals: np.ndarray, rate: int) -> list[int]:
    """Percent of the normal voice level, RATE times a second, from mono audio."""
    hop = rate // RATE
    frames = np.zeros(-(-len(vocals) // hop) * hop, dtype=np.float64)
    frames[: len(vocals)] = vocals
    level = np.sqrt(np.square(frames.reshape(-1, hop)).mean(axis=1))
    heard = level[level > 10 ** (-50 / 20)]
    if len(heard) < RATE:
        return [0] * len(level)
    # The loud half, so long quiet parts don't drag down what counts as normal.
    normal = np.sqrt(np.square(heard[heard >= np.median(heard)]).mean())
    return [int(v) for v in np.clip(np.round(level / normal * 100), 0, 255)]


def _key(word: Word) -> str:
    return re.sub(r"\W", "", word.text.lower())


def _looping(words: list[Word]) -> list[bool]:
    """Words that belong to 1 to 6 words said LOOP_TIMES or more in a row."""
    keys = [_key(w) for w in words]
    stuck = [False] * len(keys)
    for size in range(1, 7):
        run = 0
        for i in range(size, len(keys) + 1):
            if i < len(keys) and keys[i] == keys[i - size]:
                run += 1
                continue
            if run >= size * (LOOP_TIMES - 1):
                stuck[i - run - size : i] = [True] * (run + size)
            run = 0
    return stuck


def sort_out(words: list[Word], voice: list[int], duration_s: float) -> tuple[list[Word], list[Span]]:
    """Split what the model said into words to trust and stretches we know nothing about."""
    heard = Lyrics(
        version=0, track_id="", model="", duration_s=duration_s, words=[], unknown=[], lines=[], notes=[],
        voice=voice,
    )  # fmt: skip
    words = sorted(words, key=lambda w: w.start)
    good: list[Word] = []
    bad: list[Span] = []
    for word, stuck in zip(words, _looping(words), strict=True):
        length = word.end - word.start
        if stuck or length < 0.02 or length > 4 or heard.level(word.start, word.end) < QUIET:
            bad.append(Span(start=word.start, end=max(word.end, word.start + 0.02)))
        else:
            good.append(word)
    # A voice with no words near it is a missed line. Short bits are breaths, reverb and ad-libs.
    loud = np.asarray(voice) >= 100 * REAL
    for word in good:
        loud[max(0, int((word.start - 0.25) * RATE)) : int((word.end + 0.25) * RATE)] = False
    edges = np.flatnonzero(np.diff(np.r_[0, loud.astype(int), 0]))
    runs = [(a / RATE, b / RATE) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    joined: list[Span] = []
    for start, end in runs:
        if joined and start - joined[-1].end < LINE_GAP_S:
            joined[-1].end = end
        else:
            joined.append(Span(start=start, end=end))
    unknown: list[Span] = []
    for span in sorted(bad + [s for s in joined if s.end - s.start >= 0.3], key=lambda s: s.start):
        if unknown and span.start <= unknown[-1].end + LINE_GAP_S:
            unknown[-1].end = max(unknown[-1].end, span.end)
        else:
            unknown.append(span.model_copy())
    return good, unknown


def _break_up(group: list[Word], voice: list[int]) -> list[list[Word]]:
    """Split a run of words with no real pause where a line most likely ends."""
    if group[-1].end - group[0].start <= LONG_LINE_S:
        return [group]
    best: tuple[float, int] | None = None
    for i in range(1, len(group)):
        a, b = group[i - 1], group[i]
        if a.end - group[0].start < SHORT_LINE_S or group[-1].end - b.start < SHORT_LINE_S:
            continue
        at = (a.end + b.start) / 2
        low = min(voice[max(0, int((at - 0.06) * RATE)) : int((at + 0.06) * RATE) + 1], default=100) / 100
        score = 2 * min(b.start - a.end, 0.3) + 0.3 * (1 - min(low, 1))
        score += 0.3 if a.text.rstrip()[-1:] in ".?!," else 0.0
        score += 0.15 if b.text[:1].isupper() and _key(b) not in ("i", "im", "ill", "ive", "id") else 0.0
        if best is None or score > best[0]:
            best = score, i
    if best is None:
        return [group]
    return _break_up(group[: best[1]], voice) + _break_up(group[best[1] :], voice)


def make_lines(words: list[Word], unknown: list[Span], voice: list[int], duration_s: float) -> list[Line]:
    """Words into lines, split at pauses and ends of sentences, edges moved to the quietest spot."""
    groups: list[list[Word]] = []
    for word in words:
        if groups:
            last = groups[-1][-1]
            gap = word.start - last.end
            split = gap >= LINE_GAP_S or (gap >= SENTENCE_GAP_S and last.text.rstrip()[-1:] in ".?!,")
            if not split and not any(s.start < word.start and s.end > last.end for s in unknown):
                groups[-1].append(word)
                continue
        groups.append([word])
    groups = [part for group in groups for part in _break_up(group, voice)]

    level = np.asarray(voice, dtype=np.float64)

    def quietest(start: float, end: float, late: bool) -> float:
        first, last = max(0, round(start * RATE)), min(len(level), round(end * RATE) + 1)
        if last <= first:
            return start
        part = level[first:last]
        low = np.flatnonzero(part <= max(part.min(), 100 * QUIET / 2))
        return float(first + (low[-1] if late else low[0]) + 0.5) / RATE

    heard = Lyrics(
        version=0, track_id="", model="", duration_s=duration_s, words=words, unknown=unknown, lines=[],
        notes=[], voice=voice,
    )  # fmt: skip
    lines: list[Line] = []
    for i, group in enumerate(groups):
        before = groups[i - 1][-1].end if i else 0.0
        after = groups[i + 1][0].start if i + 1 < len(groups) else duration_s
        first, last = group[0], group[-1]
        start = quietest(max(before - 0.02, first.start - 0.25), first.start + 0.04, late=True)
        end = quietest(last.end - 0.04, min(after + 0.02, last.end + 0.35), late=False)
        if any(s.start < end - SLACK_S and s.end > start + SLACK_S for s in unknown):
            continue
        # Words can overlap, or run on from the line before with no gap at all.
        if end - start < 0.25 or not (heard.between_words(start) and heard.between_words(end)):
            continue
        lines.append(
            Line(
                start=round(start, 3), end=round(end, 3), last_word=round(max(start, last.start), 3),
                level=round(heard.level(start, end), 3), words=len(group),
            )
        )  # fmt: skip
    return lines


def find_notes(vocals: np.ndarray, rate: int, voice: list[int]) -> list[Note]:
    """Held notes: half a second or more with hardly any pitch movement."""
    import librosa

    hop = rate // RATE
    pitch, _, _ = librosa.pyin(vocals, fmin=80, fmax=900, sr=rate, frame_length=2048, hop_length=hop)
    midi = librosa.hz_to_midi(pitch)
    found: list[Note] = []
    shortest = round(NOTE_MIN_S * RATE)
    at = 0
    while at + shortest <= len(midi):
        part = midi[at : at + shortest]
        if np.isnan(part).any() or part.std() > NOTE_WOBBLE:
            at += 1
            continue
        end = at + shortest
        while end < len(midi) and abs(midi[end] - np.median(midi[at:end])) < 0.7:
            end += 1
        held = midi[at:end]
        loud = np.asarray(voice[at:end], dtype=np.float64) / 100
        if len(loud) and loud.min() >= QUIET and loud.mean() >= REAL:
            found.append(
                Note(
                    start=at / RATE, end=end / RATE, midi=round(float(np.median(held)), 2),
                    wobble=round(float(held.std()), 3), level=round(float(loud.mean()), 3),
                )
            )  # fmt: skip
        at = end
    return found


def path_of(tid: str) -> Path:
    return generation(tid) / "lyrics.json"


def raw_path(tid: str) -> Path:
    return path_of(tid).with_name("transcript.json")


def load(tid: str) -> Lyrics | None:
    """The cached result, or None if this song hasn't been read (or was by an older version)."""
    path = path_of(tid)
    try:
        return _load(str(path), os.stat(os_path(path)).st_mtime_ns, tid)
    except OSError:
        return None


@lru_cache(maxsize=64)
def _load(path: str, stamp: int, tid: str) -> Lyrics | None:
    from dj.analysis.cache import read_model

    found = read_model(Path(path), Lyrics)
    return found if found and found.version == LYRICS_VERSION and found.track_id == tid else None


@lru_cache(maxsize=1)
def _whisper(threads: int) -> object:
    from faster_whisper import WhisperModel

    return WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=threads)


def transcribe(tid: str, *, threads: int = 6, force: bool = False) -> Lyrics:
    """Read the vocal stem of a song that has been split, or return the cached result. Takes minutes."""
    from dj.analysis.stems import song_lock

    if not force and (cached := load(tid)):
        return cached
    with song_lock(tid, "lyrics"), pin(tid):
        if not force and (cached := load(tid)):  # another pass read it while this one waited
            return cached
        return _transcribe(tid, threads, force)


def _transcribe(tid: str, threads: int, force: bool) -> Lyrics:
    import librosa
    import soundfile as sf

    from dj.analysis.cache import read_model, write_model

    vocal_path = generation(tid) / "stems" / "vocals.flac"
    audio, rate = sf.read(os_path(vocal_path), dtype="float32", always_2d=True)
    mono = audio.mean(axis=1)
    duration = len(mono) / rate
    voice = voice_level(mono, rate)
    kept = read_model(raw_path(tid), Transcript)
    raw = kept.words if kept and kept.model == MODEL and not force else None
    if raw is None and any(voice):
        model = _whisper(threads)
        segments, _ = model.transcribe(  # type: ignore[attr-defined]
            librosa.resample(mono, orig_sr=rate, target_sr=16_000), language="en", word_timestamps=True,
            beam_size=5, condition_on_previous_text=False,
        )  # fmt: skip
        raw = [
            Word(start=round(w.start, 3), end=round(w.end, 3), text=w.word.strip(),
                 confidence=round(w.probability, 3))
            for segment in segments for w in segment.words or []
        ]  # fmt: skip
        write_model(raw_path(tid), Transcript(model=MODEL, words=raw))
    words, unknown = sort_out(raw or [], voice, duration)
    found = Lyrics(
        version=LYRICS_VERSION, track_id=tid, model=MODEL, duration_s=round(duration, 3), words=words,
        unknown=unknown, lines=make_lines(words, unknown, voice, duration),
        notes=find_notes(librosa.resample(mono, orig_sr=rate, target_sr=22_050), 22_050, voice)
        if any(voice) else [],
        voice=voice,
    )  # fmt: skip
    write_model(path_of(tid), found)
    return found


def safe_cut(track_id: str, beat: float) -> bool:
    """May this song's voice start or stop on this beat (a beat number in its grid)?

    False when we don't know: no analysis, or the words have never been read.
    """
    from dj.analysis import load_cached
    from dj.engine.grid import Grid

    analysis, words = load_cached(track_id), load(track_id)
    if analysis is None or words is None:
        return False
    return words.finished(Grid.of(analysis).time_at(beat))
