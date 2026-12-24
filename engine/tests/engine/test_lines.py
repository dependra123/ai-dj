"""Where a line is over: never on a pickup word, and without minutes of waiting for a pause."""

import pytest
from click_songs import click_song

from dj.analysis.lyrics import RATE, Lyrics, Note, Span, Word
from dj.engine import lines

ANALYSIS = click_song(120, 120, first=0.0).analysis  # a bar is 2 s


def song(words, quiet=(), floor=0, seconds=120.0):
    """words: (text, start, end). The voice is on during words and at `floor` percent between them."""
    voice = [floor] * round(seconds * RATE)
    for _, start, end in words:
        voice[round(start * RATE) : round(end * RATE)] = [100] * (round(end * RATE) - round(start * RATE))
    said = [Word(text=t, start=s, end=e, confidence=1) for t, s, e in words]
    return Lyrics(
        version=1, track_id="a" * 16, model="test", duration_s=seconds, words=said, unknown=[], lines=[],
        notes=[], voice=voice,
    )  # fmt: skip


def verse(first, last, gap=0.0, text="word"):
    """A word every half second, without a rest unless `gap` is given."""
    return [(text, first + i / 2, first + (i + 1) / 2 - gap) for i in range(round((last - first) * 2))]


@pytest.mark.parametrize("word", ["Now,", "But", "'Cause", "and"])
def test_a_line_does_not_end_on_a_pickup_word(word):
    """Get Low was left on "Now,", with the next word 0.4 s behind it."""
    said = [*verse(0, 10), (word, 10.0, 10.3), *verse(10.7, 20.2)]
    plain = song(said)
    assert plain.finished(10.5)
    assert not lines.heard(plain, ANALYSIS).finished(10.5)
    other = song([*verse(0, 10), ("home.", 10.0, 10.3), *verse(10.7, 20.2)])
    assert lines.heard(other, ANALYSIS).finished(10.5)
    late = song([*verse(0, 10), (word, 10.0, 10.3), *verse(12, 20)])  # nothing follows, so it was the end
    assert lines.heard(late, ANALYSIS).finished(11)


def test_a_long_verse_ends_where_two_bars_are_full():
    """Mask Off: 136 breaths, and not one sentence end in 147 s."""
    said = []
    for bar in range(0, 40, 2):  # two bars of words, and a breath of 0.2 s at the end of them
        at = bar * 2.0
        said += [*verse(at, at + 3.5), ("rhyme,", at + 3.5, at + 3.8)]
    plain = song(said)

    def longest(words):
        return max(b - a for (_, a), (b, _) in zip([(0.0, 0.0), *words.ends], words.ends, strict=False))

    assert longest(plain) > 60 and longest(lines.heard(plain, ANALYSIS)) < 17
    for word in ("the", "rhyme"):  # it goes on, or nothing but the bar says that it's over
        other = song([(word if t == "rhyme," else t, s, e) for t, s, e in said])
        assert len(lines.heard(other, ANALYSIS).ends) == len(other.ends)


def test_a_voice_over_a_loop_ends_in_a_gap_between_words():
    """Gold Digger: a sung loop runs under the verse, so the voice is never silent."""
    said = [*verse(0, 29.5), ("home.", 29.5, 30.0), *verse(30.8, 60)]
    assert not song(said, floor=25).finished(30.4)
    better = lines.heard(song(said, floor=25), ANALYSIS)
    assert better.finished(30.4) and lines.weak_at(better, 30.4)
    assert not better.safe(30.4)  # no voice may come in there
    assert not lines.sure(song(said, floor=25), ANALYSIS).finished(30.4)
    assert not lines.heard(song(said, floor=60), ANALYSIS).finished(30.4)  # too loud to be a gap


@pytest.mark.parametrize(
    ("last", "follows", "rest"),
    [
        ("fuckin'", "problem", 0.14),  # F**kin' Problems, 89.8 s
        ("rollin'", "Switches", 0.14),  # and 64.7 s: a consonant and a capital
        ("say,", "Come", 0.5),  # Yeah!, 46.8 s
        ("mask", "on", 0.3),  # Mask Off, 89.8 s: on a bar line
        ("gang,", "gang", 0.6),
        ("Dr.", "Evil", 0.3),
    ],
)
def test_no_weak_end_in_the_middle_of_a_sentence(last, follows, rest):
    said = [*verse(0, 31.5), (last, 31.5, 32.0), (follows, 32 + rest, 32.8), *verse(33, 60)]
    for floor in (0, 25):  # as a breath, and as a dip
        words = lines.heard(song(said, floor=floor), ANALYSIS)
        assert words._weak == [] and words.breaths == song(said, floor=floor).breaths


def test_a_repeat_is_no_end():
    """KEHLANI: "You better, | you better start"."""
    for again, count in (("you", 0), ("then", 1)):
        tail = [(again, 32.6, 32.8), ("better", 32.8, 33.0), *verse(33, 60)]
        said = [*verse(0, 31), ("You", 31.0, 31.5), ("better,", 31.5, 32.0), *tail]
        assert len(lines.heard(song(said, floor=25), ANALYSIS)._weak) == count


def test_a_dip_is_long_and_not_inside_a_held_note():
    def ends(gap, notes=()):
        words = song([*verse(0, 31.5), ("home.", 31.5, 32.0), *verse(32 + gap, 60)], floor=25)
        words.notes.extend(notes)
        return lines.heard(words, ANALYSIS)._weak

    assert len(ends(0.16)) == 1 and ends(0.14) == []
    assert ends(0.3, [Note(start=31, end=32.5, midi=60, wobble=0, level=1)]) == []


def test_a_dip_with_missed_words_around_it_is_no_end():
    """Taste, 95.0 s: a voice the model couldn't read went on over the dip."""
    words = song([*verse(0, 31.5), ("home.", 31.5, 32.0), *verse(33.5, 60)], floor=25)
    assert lines.heard(words, ANALYSIS)._weak
    missed = words.model_copy(update={"unknown": [Span(start=31.8, end=33.0)]})
    missed.__dict__.pop("_heard")
    assert not lines.heard(missed, ANALYSIS)._weak


def test_a_nudged_grid_is_looked_at_again():
    said = [*verse(0, 31.5), ("home,", 31.5, 32.0), *verse(32.3, 60)]
    words = song(said)
    assert lines.heard(words, ANALYSIS)._weak
    nudged = ANALYSIS.model_copy(update={"downbeats": [t + 1.0 for t in ANALYSIS.downbeats]})
    assert not lines.heard(words, nudged)._weak


def test_a_short_wait_adds_nothing():
    said = [w for at in range(0, 100, 8) for w in verse(at, at + 7)]
    plain = song(said)
    assert lines.heard(plain, ANALYSIS).ends == plain.ends


def test_words_start_after_shouts():
    said = [("Hey", 1.0, 1.3), ("hey", 5.0, 5.3), *verse(20, 40)]
    assert lines.talks_after(song(said), 0.0) == pytest.approx(20, abs=0.1)
    assert lines.talks_after(song(said), 20.0) == 0
    assert lines.talks_after(None, 0.0) == 0
