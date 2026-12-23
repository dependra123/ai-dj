"""Lines, junk and safe cuts, on made-up words over a made-up voice."""

import numpy as np
import pytest

from dj.analysis import lyrics
from dj.analysis.lyrics import RATE, Lyrics, Note, Word, find_notes, make_lines, sort_out, voice_level

SR = 16_000


def voice(*spans, seconds=30.0, pitch=220.0, level=0.3):
    """A tone that is on during the given spans."""
    t = np.arange(round(seconds * SR)) / SR
    audio = np.zeros(len(t), np.float32)
    for start, end in spans:
        on = (t >= start) & (t < end)
        audio[on] = level * np.sin(2 * np.pi * pitch * t[on])
    return audio


def said(*words):
    return [Word(start=s, end=e, text=text, confidence=0.9) for s, e, text in words]


def lyrics_of(words, audio, seconds=30.0):
    level = voice_level(audio, SR)
    good, unknown = sort_out(words, level, seconds)
    return Lyrics(
        version=lyrics.LYRICS_VERSION, track_id="7" * 16, model="test", duration_s=seconds, words=good,
        unknown=unknown, lines=make_lines(good, unknown, level, seconds), notes=[], voice=level,
    )  # fmt: skip


def test_lines_break_at_pauses_and_carry_their_level():
    spans = [(1.0, 1.4), (1.5, 1.9), (2.0, 2.6), (4.0, 4.4), (4.5, 5.2)]
    found = lyrics_of(said(*[(s, e, f"w{i}") for i, (s, e) in enumerate(spans)]), voice(*spans))
    assert len(found.lines) == 2
    first, second = found.lines
    assert first.start == pytest.approx(1.0, abs=0.1) and first.end == pytest.approx(2.6, abs=0.1)
    assert first.last_word == pytest.approx(2.0, abs=0.01)
    assert second.start == pytest.approx(4.0, abs=0.1)
    assert all(line.level > 0.7 for line in found.lines)
    assert all(found.between_words(edge) for line in found.lines for edge in (line.start, line.end))


def test_a_long_run_of_words_is_split_between_words():
    spans = [(1 + i * 0.4, 1 + i * 0.4 + 0.37) for i in range(30)]  # 12 s without a breath
    found = lyrics_of(said(*[(s, e, f"w{i}") for i, (s, e) in enumerate(spans)]), voice((1, 13)))
    assert len(found.lines) >= 3
    assert max(line.end - line.start for line in found.lines) < 5.5
    for line in found.lines[:-1]:
        assert not any(s + 0.07 < line.end < e - 0.07 for s, e in spans)


def test_a_voice_may_only_be_cut_at_a_breath():
    """Between two words isn't enough: sample 8 chopped nine sentences like that."""
    found = lyrics_of(said((1, 2, "hello"), (2.05, 3, "there"), (3.1, 4, "my"), (4.2, 5, "friend")),
                      voice((1, 3), (3.1, 4), (4.2, 5)))  # fmt: skip
    assert not found.safe(1.5) and not found.safe(2.6)
    assert not found.safe(2.02) and found.between_words(2.02)  # the voice runs straight on
    assert not found.safe(3.05) and found.between_words(3.05)  # 100 ms is a consonant
    assert found.safe(4.1)  # 200 ms is a breath
    assert found.safe(8.0)  # nobody sings


def test_phrases_run_from_one_sentence_end_to_the_next():
    spans = [(1.0, 1.9), (2.0, 2.6), (3.4, 4.4)]
    found = lyrics_of(said(*[(s, e, f"w{i}") for i, (s, e) in enumerate(spans)]), voice(*spans))
    assert [(p.start, p.end) for p in found.phrases] == [
        (pytest.approx(1.0, abs=0.05), pytest.approx(2.6, abs=0.05)),
        (pytest.approx(3.4, abs=0.05), pytest.approx(4.4, abs=0.05)),
    ]
    assert found.phrases[0].last_word == pytest.approx(2.0, abs=0.01)
    assert all(found.safe(edge) for p in found.phrases for edge in (p.start, p.end))


def test_a_breath_inside_a_sentence_is_not_its_end():
    """Heard in the app: the voice left before the last word of its line, which came 0.3 s later."""
    spans = [(1.0, 1.4), (1.45, 1.9), (2.1, 2.6), (2.65, 3.0), (3.3, 3.9)]
    spans += [(5.0, 5.5), (5.55, 6.0), (6.05, 7.0)]
    found = lyrics_of(said(*[(s, e, f"w{i}") for i, (s, e) in enumerate(spans)]), voice(*spans))
    assert found.safe(3.1) and not found.finished(3.1)  # one word is still to come
    assert not found.finished(2.0)
    assert found.finished(3.95) and found.finished(4.5)
    assert found.phrases[0].end == pytest.approx(3.9, abs=0.05)
    assert found.phrases[0].last_word == pytest.approx(3.3, abs=0.05)  # and that is the one to echo


@pytest.mark.parametrize(("word", "over"), [("line.", True), ("line", False), ("", False)])
def test_a_short_gap_ends_a_sentence_only_when_the_words_say_so(word, over):
    spans = [(1.0, 1.4), (1.45, 1.9), (2.14, 2.5), (2.55, 3.0), (3.05, 3.5), (3.55, 4.0)]
    texts = ["the", word, "then", "it", "goes", "on"]
    found = lyrics_of(said(*[(*x, t) for x, t in zip(spans, texts, strict=True)]), voice(*spans))
    assert found.safe(2.0) and found.finished(2.0) == over


def test_words_nobody_sings_are_junk():
    """Rule 9: the reader claimed words in a bar where the vocal is nearly silent."""
    found = lyrics_of(said((1, 1.5, "real"), (1.6, 2.2, "words"), (6, 6.5, "ghost"), (6.6, 7, "line")),
                      voice((1, 2.2)))  # fmt: skip
    assert [w.text for w in found.words] == ["real", "words"]
    assert all(line.end < 3 for line in found.lines)


def test_a_stuck_reader_means_unknown():
    """It looped a few words endlessly on one song. No line, and no cutting where the voice is on."""
    loop = [(2 + i * 0.4, 2.35 + i * 0.4, "abc"[i % 2]) for i in range(16)]
    found = lyrics_of(said((0.2, 0.8, "fine"), *loop), voice((0.2, 0.8), (2, 8.4)))
    assert [w.text for w in found.words] == ["fine"]
    assert found.unknown and found.unknown[0].start <= 2.1
    assert not found.safe(2.38)  # would be a gap if we believed the words
    assert not any(line.start > 1.5 for line in found.lines)


def test_a_hook_said_three_times_is_not_a_loop():
    words = [(1 + i * 0.6, 1.5 + i * 0.6, "everyday") for i in range(3)]
    assert len(lyrics_of(said(*words), voice((1, 2.8))).words) == 3


def test_zero_length_words_are_dropped():
    found = lyrics_of(said((1, 1, "x"), (1.0, 2.6, "yes")), voice((1, 2.6)))
    assert [w.text for w in found.words] == ["yes"]


def test_a_voice_without_words_is_unknown():
    found = lyrics_of(said((1, 1.6, "yes")), voice((1, 1.6), (5, 8)))
    assert any(
        s.start == pytest.approx(5, abs=0.1) and s.end == pytest.approx(8, abs=0.1) for s in found.unknown
    )
    assert not found.safe(6.5)


def test_notes_are_long_and_steady():
    rate = 22_050
    t = np.arange(rate * 4) / rate
    slide = 220 * 2 ** (np.clip(t - 2, 0, 2) * 1.5)  # steady for 2 s, then a glide
    audio = (0.3 * np.sin(2 * np.pi * np.cumsum(slide) / rate)).astype(np.float32)
    notes = find_notes(audio, rate, voice_level(audio, rate))
    assert isinstance(notes[0], Note)
    assert notes[0].midi == pytest.approx(57, abs=0.2) and notes[0].end - notes[0].start > 1.5
    assert all(n.start < 2.2 for n in notes)


def test_safe_cut_reads_the_cache(tmp_path, monkeypatch):
    from dj.analysis import cache, load_cached  # noqa: F401
    from dj.contracts import Analysis, MusicalKey, Section

    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path))
    tid = "7" * 16
    assert not lyrics.safe_cut(tid, 0)  # nothing known: no
    beats = [0.5 * i for i in range(56)]
    analysis = Analysis(
        track_id=tid, version=2, bpm=120, bpm_confidence=1, beats=beats, downbeats=beats[::4], phrases=[0, 8],
        sections=[Section(start=0, end=30, label="unknown")], energy_per_bar=[0.5] * 14, vocal_spans=[],
        vocal_free=[], vocal_confidence=1, key=MusicalKey(camelot="8A", name="A minor", confidence=1),
        loudness_lufs=-14, gain_db_to_target=0,
    )  # fmt: skip
    cache.write_model(cache.folder(tid) / "analysis.json", analysis)
    assert not lyrics.safe_cut(tid, 0)
    cache.write_model(lyrics.path_of(tid), lyrics_of(said((1, 2, "hello")), voice((1, 2), (6, 9))))
    assert not lyrics.safe_cut(tid, 3)  # 1.5 s
    assert lyrics.safe_cut(tid, 8)  # 4 s


def test_voice_level_is_relative_to_the_singer():
    quiet, loud = (voice_level(voice((1, 9), level=x), SR) for x in (0.03, 0.4))
    assert np.abs(np.array(quiet) - np.array(loud)).max() <= 2
    assert quiet[5 * RATE] == pytest.approx(100, abs=5)
    assert voice_level(np.zeros(SR * 3, np.float32), SR) == [0] * (3 * RATE)
