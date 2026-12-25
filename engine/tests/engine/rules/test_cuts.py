"""Where a voice may be cut: one made-up singer, one broken cut at a time."""

import numpy as np
import pytest

from dj.analysis.lyrics import RATE, Lyrics
from dj.engine.transitions.wild import cuts, limits
from dj.engine.transitions.wild.cuts import Piece

BEAT = 0.5


@pytest.fixture(scope="module")
def words():
    """A 0.6 s word every 0.8 s, silent in between. The word at 8.0 is held for 2 s."""
    spans = [(i * 0.8, i * 0.8 + 0.6) for i in range(10)] + [(8.0, 10.0)]
    voice = np.zeros(round(12 * RATE), int)
    for a, b in spans:
        voice[round(a * RATE) : round(b * RATE)] = 100
    known = [{"start": a, "end": b, "text": "la"} for a, b in spans]
    return Lyrics.model_construct(
        voice=voice.tolist(), words=[type("W", (), w)() for w in known], unknown=[], lines=[], breaths=[]
    )


def piece(src, seconds, at=0.0, song="a", **more):
    return Piece(song, at, at + seconds, lambda t: src + t - at, lambda t: t / BEAT, **more)


def broken(words, *pieces, until=np.inf):
    found = cuts.find(pieces, dict.fromkeys(("a", "b"), words), until)
    return {rule for rule, _, _ in cuts.faults(found)}


def test_whole_words_pass(words):
    assert broken(words, piece(0.7, 2.4)) == set()


def test_mid_word(words):
    after = piece(0.0, 2.3, 0.95, "b")
    assert "mid-word" in broken(words, piece(8.95, 1.6), after)
    assert "mid-word" not in broken(words, piece(8.6, 1.9), after)  # as deep as P17, which he approved


def test_mid_syllable(words):
    follow = piece(0.7, 2.4, 1.2, "b")
    assert broken(words, piece(0.7, 1.2), follow) == {"mid-syllable"}
    assert broken(words, piece(0.7, 1.2, echo=True), follow) == set()  # its echo finishes the word


def test_only_a_declared_chop_that_repeats_may_cut_a_word(words):
    def fired(chop, times=(0.0, 0.5, 1.0)):
        return [piece(8.7, 0.25, at, chop=chop) for at in times]

    assert "mid-syllable" not in broken(words, *fired(True), until=1.3)
    assert "mid-syllable" in broken(words, piece(1.3, 0.2, chop=True), until=0.3)  # fired once: no chop
    assert "off the grid" in broken(words, *fired(True, (0.0, 0.5, 1.06)), until=1.4)
    assert "off the grid" not in broken(words, *fired(False, (0.0, 0.5, 1.06)), until=1.4)


def test_fragment(words):
    assert limits.FRAGMENT_S == 0.07
    found = cuts.Worst(fragment_s=0.05)
    assert [rule for rule, _ in cuts.awkward(found)] == ["fragment"]


def test_hard_edge(words):
    assert "hard edge" in broken(words, piece(0.7, 2.4, fade_out=0.001))
    rate = 48000
    tone = np.repeat(0.3 * np.sin(2 * np.pi * 200 * np.arange(rate) / rate)[:, None], 2, axis=1)
    clicked = tone.copy()
    clicked[rate // 2 + 60 :] = 0
    assert cuts.spike_db(tone, rate // 2, rate) <= 0
    assert cuts.spike_db(clicked, rate // 2, rate) > limits.SPIKE_DB


def test_left_hanging(words):
    cut = piece(0.7, 1.2, echo=True)  # an echo doesn't fill the hole: sample 8 had one on most of these
    assert broken(words, cut, piece(0.8, 2.3, 1.9, "b")) == set()
    assert broken(words, cut, piece(0.8, 2.3, 2.2, "b")) == {"left hanging"}
    assert broken(words, piece(0.7, 0.8), piece(0.8, 2.3, 5.0, "b")) == set()  # the word was over


def test_the_stem_wins_over_the_word_times(words):
    longer = [type("W", (), {"start": w.start, "end": w.end + 0.15, "text": "la"})() for w in words.words]
    late = Lyrics.model_construct(**{**words.__dict__, "words": longer})
    assert broken(late, piece(0.7, 0.8), piece(0.8, 2.3, 0.8, "b")) == set()


def test_a_voice_handed_on_is_no_cut(words):
    one, two = piece(0.7, 0.95), Piece("a", 0.95, 3.1, lambda t: 0.7 + t, lambda t: t / BEAT)
    assert broken(words, one, two) == set()


def test_a_file_that_starts_singing_has_nothing_before_it(words):
    assert all(c.kind == "stop" for c in cuts.find([piece(0.0, 0.7)], {"a": words}))
