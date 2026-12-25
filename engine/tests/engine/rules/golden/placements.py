"""Where every part of the hand-made golden moves was put, read off their build scripts. Numbers only.

Beats of a song count from the same zero as in its script (ZERO below: an index into the analysed beats;
None is
the first downbeat). Times are seconds in the sample. Decks: a = the song being left, b = the one coming in,
c = a third song. Parts: m = the whole song, i = the song without its voice, v = voice, d = drums, b = bass,
o = melody, bo = both. Effects made from scratch (claps, risers, kicks) aren't listed: only their names
matter.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SONGS = {
    "motto": ("09ee5a92", 192), "lilbit": ("0f532cb5", 60), "fash": ("6c22d1b8", 156),
    "much": ("ddf447ab", 220), "hello": ("7674e886", 28), "ptl": ("64fd8ddd", 80),
    "dietry": ("191f80ad", 96), "lie": ("3935120d", 164), "vogue": ("d121ad2f", 224),
    "lows": ("01342b89", None), "nlu": ("652f376b", None), "yeah": ("bfaea457", None),
    "hot": ("33122f7f", None), "bodak": ("5f91394f", None), "boujee": ("7dbcaa94", None),
    "imf": ("4872820d", 1), "good": ("dc055e91", 16), "heart": ("9f3b84d2", 1), "mood": ("238b0ad5", 0),
    "going": ("a90c9b84", None), "freaked": ("c0b6a761", None),
    "drop": ("22ee9fa6", None), "gold": ("43a37adf", None), "still": ("a7cce2b1", None),
    "xgon": ("1075a0fd", None), "humble": ("f248d0d3", None), "mask": ("48509eaa", None),
    "power": ("c452453d", None), "strong": ("eb6b79b4", None),
}  # fmt: skip


@dataclass(frozen=True)
class Put:
    deck: str
    song: str
    part: str
    first: float | str  # source beat, or "@98+16": 16 beats after the beat nearest 98 s
    last: float  # source beat, or the number of beats when `first` is written with @
    at: float  # when `first` is heard
    bpm: float | tuple[float, ...]  # one tempo, or the time of every source beat from `first` on
    gain: float = 1.0
    fade: tuple[float, float] = (1.0, 1.0)  # gain at both ends, straight line between
    cut: bool = False  # chopped into beats instead of stretched
    chop: bool = False  # one word fired on purpose
    thin: bool = False  # its bass is filtered out
    ms: tuple[float, float] = (4, 4)  # fade in and out at its edges
    echo: bool = False  # the script throws its last word into an echo


@dataclass(frozen=True)
class Move:
    id: str
    sample: str
    move: str
    good: bool
    begin: float  # the first moment that isn't one song playing by itself
    land: float  # the new song, or its voice or beat, takes over
    end: float
    beat: float  # seconds, after the landing
    old: str
    new: str
    puts: tuple[Put, ...]
    bridge: str = ""  # what carries the tempo from one song to the other
    ramp: tuple[float, float] = (0.0, 0.0)  # tempo of the groove before and after, 0 = steady
    extras: tuple[str, ...] = ()
    notes: str = ""
    throw: tuple[float, float, float, float, int, float] | None = (
        None  # echo of the old voice, see measure.echo
    )


def climb(begin: float, low: float, high: float, beats: int = 16, held: int = 0) -> tuple[float, ...]:
    """The scripts' tempo climb: every beat a fixed factor shorter."""
    steps = [low * (high / low) ** (max(0, i - held) / (beats - 1 - held)) for i in range(beats)]
    return tuple(begin + np.r_[0, np.cumsum([60 / bpm for bpm in steps])])


def P(deck, song, part, first, last, at, bpm, gain=1.0, **more) -> Put:  # noqa: N802
    return Put(deck, song, part, first, last, at, bpm, gain, **more)


def basic() -> list[Move]:
    """Sample 2, made by the engine before there were build scripts. Both songs were found in the sample by
    correlation (0.98 and 1.00): the old one runs to a phrase start, the new one starts at its first
    sample."""
    cut = 21.392
    return [
        Move(
            "F1",
            "02 cut - Going Bad into FREAKED OUT.wav",
            "hard_cut",
            False,
            cut,
            cut,
            cut + 24,
            60 / 85,
            "going",
            "freaked",
            (
                P("a", "going", "m", "@51.38", 30.65, 0.0, 86),
                P("b", "freaked", "m", 0, 34, cut, 85),
            ),
        )
    ]


def club() -> list[Move]:
    """Samples 4, 5 and 6: build2.py, build3.py, build5.py."""
    q, h_ = 60 / 99, 60 / 134
    four = "04 club set - no horns.wav"
    five = "05 club set - whole lines.wav"
    six = "06 club set - new moves.wav"

    def b(x: float) -> float:
        return x * q

    up4 = climb(b(96), 99, 134)
    stop4 = up4[-1]
    drop4 = stop4 + 4 * h_

    def h4(x: float) -> float:
        return drop4 + x * h_

    slow = tuple(h4(72) + np.r_[0, np.cumsum([60 / (134 * (80 / 134) ** ((i + 0.5) / 8)) for i in range(8)])])
    alone = slow[-1]
    ptl4 = alone + 8 * 0.75
    chop = [(12, 12.5, 78), (12, 12.5, 78.5), (12, 12.25, 79), (12, 12.25, 79.25), (12.5, 13, 79.5)]
    moves = [
        Move(
            "P11",
            four,
            "acapella_over_beat",
            True,
            b(24),
            b(24),
            b(40),
            q,
            "motto",
            "lilbit",
            (
                P("a", "motto", "m", "@123.6", 15.5, b(8), 99),
                P("a", "motto", "v", "@118.9", 16, b(24), 99, 1.35),
                P("b", "lilbit", "i", "@39.8", 16, b(24), 99),
            ),
            extras=("echo",),
        ),
        Move(
            "P12",
            four,
            "title_echo",
            True,
            b(62),
            b(64),
            b(80),
            q,
            "lilbit",
            "fash",
            (
                P("a", "lilbit", "m", "@39.8", 14, b(48), 99),
                P("a", "lilbit", "v", "@39.8+14", 1, b(62), 99, 1.2, echo=True),
                P("b", "fash", "m", "@98", 14, b(64), 99),
                *(P("b", "fash", "m", f"@98+{x}", y - x, b(z), 99, 0.95, chop=True) for x, y, z in chop),
                P("b", "fash", "m", "@98+16", 16, b(80), 99),
            ),
            extras=("echo", "riser"),
        ),
        Move(
            "P13",
            four,
            "fake_drop",
            True,
            stop4 - 2,
            drop4,
            h4(16),
            h_,
            "fash",
            "much",
            (
                P("a", "fash", "m", "@98+16", 16, b(80), 99),
                P("b", "much", "v", "@98.5", 4, stop4, 134, 0.75),
                P("b", "much", "m", "@100.3", 32, drop4, 134),
            ),
            bridge="climb",
            ramp=(99, 134),
            extras=("instrument", "kick", "riser"),
        ),
        Move(
            "P14",
            four,
            "jersey_flip",
            True,
            h4(32),
            h4(32),
            h4(48),
            h_,
            "much",
            "much",
            (
                P("b", "much", "m", "@100.3", 32, drop4, 134),
                P("b", "much", "o", "@114.6", 16, h4(32), 134, 0.8),
                P("b", "much", "v", "@114.6", 16, h4(32), 134, 1.3),
            ),
            extras=("kick", "clap"),
        ),
        Move(
            "F2",
            four,
            "tempo_ramp_down",
            False,
            h4(72),
            ptl4,
            ptl4 + 12,
            0.75,
            "hello",
            "ptl",
            (
                P("a", "hello", "m", "@29.3", 8, h4(64), 134),
                P("a", "hello", "m", "@29.3+8", 8, h4(72), slow, 1.05),
                P("b", "ptl", "o", "@60.1", 8, alone, 80, 2.1),
                P("b", "ptl", "v", "@60.1+4", 3.5, alone + 3, 80, 1.2),
                P("b", "ptl", "m", "@60.1", 23, ptl4, 80),
            ),
            ramp=(134, 80),
            extras=("riser",),
        ),
    ]
    up = climb(b(104), 99, 134)
    stop = up[-1]
    drop = stop + 5.6 * h_

    def h(x: float) -> float:
        return drop + x * h_

    # The flute: half speed over Hello, then both climb from 67 to 77.5.
    flute = [h(80) + 2 * h_ * i for i in range(9)]
    for i in range(8):
        flute.append(flute[-1] + 60 / (67 * (77.5 / 67) ** ((i + 0.5) / 8)))
    double = [x for a, z in zip(flute, flute[1:], strict=False) for x in (a, (a + z) / 2)] + [flute[-1]]
    moves += [
        Move(
            "F3",
            five,
            "bare_change",
            False,
            b(56 + 14.8),
            b(72),
            b(88),
            q,
            "lilbit",
            "fash",
            (
                P("a", "lilbit", "m", 24, 39.9, b(56), 99),
                P("b", "fash", "m", "@98", 14, b(72), 99),
            ),
            extras=("echo", "riser"),
            throw=(38.8, 39.85, 0.75, 0.55, 4, 0.6),
        ),
        Move(
            "F4",
            five,
            "tone_play",
            False,
            stop - 2,
            drop,
            h(16),
            h_,
            "fash",
            "much",
            (
                P("a", "fash", "m", "@98+16", 16, b(88), 99),
                P("a", "fash", "d", 4, 20, b(104), up, 0.4, cut=True),
                P("b", "much", "v", -1.1, 3.8, drop - 5.1 * h_, 134, 0.8, ms=(12, 12)),
                P("b", "much", "m", "@100.3", 32, drop, 134),
            ),
            bridge="climb",
            ramp=(99, 134),
            extras=("instrument", "kick", "riser"),
        ),
        Move(
            "F5",
            five,
            "melody_join",
            False,
            h(80),
            h(80),
            flute[-1] + 12,
            60 / 77.5,
            "hello",
            "ptl",
            (
                P("a", "hello", "db", 20, 52, h(48), 134),
                P("a", "hello", "o", 20, 52, h(48), 134, 0.95),
                P("a", "hello", "v", 39.05, 52.4, h(67.05), 134, ms=(12, 12)),
                P("a", "hello", "d", 36, 52, h(80), tuple(double[:17]), 0.95),
                P("a", "hello", "d", 52, 64, double[16], tuple(double[16:29]), 0.95, cut=True),
                P("b", "ptl", "o", 0, 16, h(80), tuple(flute), 1.9),
                P("b", "ptl", "m", 0, 23, flute[-1], 77.5),
            ),
            bridge="half time, climb",
            ramp=(134, 155),
            extras=("echo", "riser"),
        ),
        Move(
            "P15a",
            six,
            "line_trade",
            True,
            b(43.2),
            b(48.55),
            b(54.6),
            q,
            "lilbit",
            "motto",
            (
                P("a", "lilbit", "i", 4, 20, b(24), 99),
                P("a", "lilbit", "i", 4, 18, b(40), 99),
                P("b", "motto", "v", 24.6, 27.3, b(40.6), 99, 1.35, ms=(12, 12)),
                P("a", "lilbit", "v", 15.2, 19.3, b(43.2), 99, 1.25, ms=(12, 12)),
                P("b", "motto", "v", 16.55, 19.45, b(48.55), 99, 1.35, ms=(12, 12)),
                P("a", "lilbit", "v", 19.3, 23.3, b(51.3), 99, 1.3, ms=(12, 12)),
            ),
            extras=("echo",),
        ),
        Move(
            "P15b",
            six,
            "title_echo",
            True,
            b(69.9),
            b(72),
            b(86),
            q,
            "lilbit",
            "fash",
            (
                P("a", "lilbit", "m", 24, 37.9, b(56), 99),
                P("a", "lilbit", "v", 37.9, 39.85, b(69.9), 99, 1.25, ms=(12, 12), echo=True),
                P("b", "fash", "m", "@98", 14, b(72), 99),
            ),
            extras=("echo", "claps", "riser"),
        ),
        Move(
            "P16",
            six,
            "dembow_flip",
            True,
            b(88),
            b(88),
            b(104),
            q,
            "fash",
            "fash",
            (
                P("b", "fash", "m", "@98", 14, b(72), 99),
                P("b", "fash", "v", "@98+16", 16, b(88), 99, 1.25, ms=(12, 12)),
                P("b", "fash", "bo", "@98+16", 16, b(88), 99),
            ),
            extras=("kick", "snare", "hats"),
        ),
        Move(
            "P17",
            six,
            "reverse_swell",
            True,
            h(46.5),
            h(48),
            h(64),
            h_,
            "much",
            "hello",
            (
                P("a", "much", "o", "@114.6", 16, h(32), 134, 0.8),
                P("a", "much", "v", "@114.6", 16, h(32), 134, 1.3, ms=(12, 12)),
                P("b", "hello", "db", 20, 52, h(48), 134),
                P("b", "hello", "o", 20, 52, h(48), 134, 0.9),
                P("a", "much", "v", 53.5, 69.7, h(49.5), 134, 1.3, ms=(12, 12), echo=True),
            ),
            extras=("swell", "kick", "riser"),
        ),
        Move(
            "P18",
            six,
            "vocal_handover",
            True,
            h(64),
            h(67.05),
            h(80),
            h_,
            "much",
            "hello",
            (
                P("b", "hello", "db", 20, 52, h(48), 134),
                P("b", "hello", "o", 20, 52, h(48), 134, 0.9),
                P("a", "much", "v", 53.5, 69.7, h(49.5), 134, 1.3, ms=(12, 12), echo=True),
                P("b", "hello", "v", 39.05, 52.4, h(67.05), 134, 1.05, ms=(12, 12)),
            ),
            extras=("echo",),
        ),
        Move(
            "P19",
            six,
            "house_flip",
            True,
            h(80),
            h(80),
            h(96),
            h_,
            "hello",
            "hello",
            (
                P("b", "hello", "db", 20, 52, h(48), 134),
                P("b", "hello", "o", 20, 52, h(48), 134, 0.9),
                P("b", "hello", "v", 39.05, 52.4, h(67.05), 134, 1.05, ms=(12, 12)),
                P("b", "hello", "bo", 52, 68, h(80), 134),
                P("b", "hello", "d", 52, 68, h(80), 134, 0.45),
                P("b", "hello", "v", 52.4, 65.9, h(80.4), 134, 1.1, ms=(12, 12)),
            ),
            extras=("kick", "clap", "hats"),
        ),
    ]
    late = 16 * h_
    flute = [x + late for x in flute]
    double = [x + late for x in double]
    moves.append(
        Move(
            "P15c",
            six,
            "melody_join",
            True,
            h(96),
            flute[-1],
            flute[-1] + 12,
            60 / 77.5,
            "hello",
            "ptl",
            (
                P("a", "hello", "bo", 52, 68, h(80), 134),
                P("a", "hello", "d", 52, 68, h(80), 134, 0.45),
                P("a", "hello", "v", 52.4, 65.9, h(80.4), 134, 1.1, ms=(12, 12)),
                P("a", "hello", "d", 52, 68, h(96), 134),
                P("a", "hello", "b", 52, 68, h(96), 134, fade=(1.0, 0.0)),
                P("a", "hello", "o", 52, 60, h(96), 134, 0.9, fade=(1.0, 0.0)),
                P("a", "hello", "v", 34.85, 49.9, h(96.85), 134, 1.05, ms=(12, 12)),
                P("a", "hello", "d", 36, 52, double[16], tuple(double[16:]), cut=True),
                P("b", "ptl", "o", 0, 16, h(96), tuple(flute), 2.0),
                P("b", "ptl", "m", 0, 16, flute[-1], 77.5),
            ),
            bridge="half time, climb",
            ramp=(134, 155),
            extras=("echo", "kick", "riser"),
            notes="the flute and the new song are one semitone up",
        )
    )
    return moves


def switching() -> Move:
    """Sample 4 at 0:24, build2.py part 4: both whole songs take turns, faster and faster, mid-word or not."""
    q = 60 / 99
    puts, at = [P("a", "motto", "v", "@118.9", 16, 24 * q, 99, 1.35)], 0.0
    for i, size in enumerate([1] * 4 + [0.5] * 4 + [0.25] * 8):
        deck, song, first = ("b", "lilbit", "@39.8") if i % 2 == 0 else ("a", "motto", "@123.6")
        puts.append(P(deck, song, "m", f"{first}+{at:g}", size, (40 + at) * q, 99))
        at += size
    puts.append(P("b", "lilbit", "m", "@39.8", 14, 48 * q, 99))
    return Move(
        "F6", "04 club set - no horns.wav", "beat_juggle", False,
        40 * q, 48 * q, 62 * q, q, "motto", "lilbit",
        tuple(puts), extras=("spinback",),
    )  # fmt: skip


def chopped() -> Move:
    """Sample 8: wild8/build.py, all 17 voice parts. He rejected only its voice cuts, so only they count."""
    q1, q3, q4, q6 = 60 / 89.5, 60 / 110.5, 60 / 129, 60 / 131

    def b(x: float) -> float:
        return x * q1

    up = climb(b(112), 95, 110.5)
    top = up[-1]
    rise = climb(top + 24 * q3, 110.5, 129, 20, 4)
    drop = rise[-1]
    hello = drop + 60 * q4
    last = hello + 64 * q4
    longer = (*up, *(top + i * q3 for i in range(1, 11)))
    vogue = (*rise, *(drop + i * q4 for i in range(1, 6)))

    def on(clock: tuple[float, ...], beat: float) -> float:
        return float(np.interp(beat, np.arange(len(clock)), clock))

    return Move(
        "F7", "08 songs that fit.wav", "chopped_lines", False,
        b(16), b(16), last + 36 * q6, q1, "heart", "imf",
        (
            P("a", "heart", "m", 16, 32, 0.0, 89.5),
            P("b", "imf", "v", 16.0, 48.25, b(16), 89.5, 1.25, ms=(12, 12)),
            P("c", "mood", "v", 18.3, 31.35, b(50.3), 89.5, 1.05, ms=(12, 12)),
            P("c", "mood", "v", 34.2, 46.9, b(66.2), 89.5, 1.05, ms=(12, 12), echo=True),
            P("a", "heart", "v", 20.4, 24.15, b(84.4), 89.5, 1.3, ms=(12, 12), echo=True),
            P("a", "heart", "v", 29.4, 32.75, b(93.4), 89.5, 1.3, ms=(12, 12)),
            P("c", "mood", "v", 162.2, 177.1, b(98.2), 89.5, 1.2, ms=(12, 12), echo=True),
            P("c", "dietry", "v", 17.4, 41.2, on(longer, 1.4), longer[1:], 1.15, ms=(12, 12)),
            P("c", "dietry", "v", 43.05, 53.05, top + 11.05 * q3, 110.5, 1.1, ms=(12, 12), echo=True),
            P("c", "vogue", "v", 137.75, 158.2, on(vogue, 1.75), vogue[1:], 1.2, ms=(12, 12)),
            P("c", "vogue", "v", 158.2, 180.95, drop + 2.2 * q4, 129, 1.1, ms=(12, 12)),
            P("c", "much", "v", 94.0, 120.65, drop + 30 * q4, 129, 1.25, ms=(12, 12), echo=True),
            P("c", "hello", "v", 65.7, 89.4, hello + 1.7 * q4, 129, 1.1, ms=(12, 12), echo=True),
            P("c", "dietry", "v", 155.4, 168.35, hello + 27.4 * q4, 129, 1.3, ms=(12, 12)),
            P("c", "dietry", "v", 171.4, 185.05, hello + 43.4 * q4, 129, 1.3, ms=(12, 12), echo=True),
            P("c", "much", "v", 188.0, 200.8, last - 4 * q6, 131, 1.1, ms=(12, 12)),
            P("c", "much", "v", 200.8, 206.75, last + 8.8 * q6, 131, 1.1, ms=(12, 12)),
            P("c", "much", "v", 207.05, 228.65, last + 15.05 * q6, 131, 1.12, ms=(12, 12)),
        ),
    )  # fmt: skip


def chapters() -> list[Move]:
    """Sample 7: wild7/build.py."""
    seven = "07 new songs - three chapters.wav"
    q2, q3, q4 = 60 / 101, 60 / 110.5, 60 / 129
    die_hard = climb(72 * 60 / 86, 86, 101)[-1]
    five = die_hard + 68 * q2

    def u(x: float) -> float:
        return five + x * q3

    vt = climb(u(40), 110.5, 129, 20, 4)
    top = vt[-1]

    def v(x: float) -> float:
        return top + x * q4

    longer = (*vt, top + q4, top + 2 * q4)
    return [
        Move(
            "P20a",
            seven,
            "tempo_jump",
            True,
            u(40),
            top,
            v(16),
            q4,
            "dietry",
            "vogue",
            (
                P("a", "dietry", "i", 32, 52, u(24), 110.5),
                P("a", "lie", "v", 8.5, 25.35, u(24.5), 110.5, 1.35, ms=(12, 12)),
                P("a", "dietry", "d", 48, 52, u(40), 110.5, 0.8, fade=(1.0, 0.0)),
                P("b", "vogue", "bo", -24, -4, u(40), vt, 1.1),
                P(
                    "b",
                    "vogue",
                    "v",
                    -22.25,
                    -2.55,
                    longer[1] + 0.75 * (vt[2] - vt[1]),
                    longer[1:],
                    1.2,
                    ms=(12, 12),
                ),
                P("b", "vogue", "i", -4, 28, top, 129),
                P("b", "vogue", "v", -2.45, 28.65, v(1.55), 129, 1.1, ms=(12, 12)),
            ),
            bridge="climb",
            ramp=(110.5, 129),
            extras=("snares", "riser"),
        ),
        Move(
            "P20b",
            seven,
            "garage_flip",
            True,
            v(32),
            v(32),
            v(52),
            q4,
            "vogue",
            "dietry",
            (
                P("a", "vogue", "i", -4, 28, top, 129),
                P("a", "vogue", "v", -2.45, 28.65, v(1.55), 129, 1.1, ms=(12, 12)),
                P("a", "vogue", "bo", 28, 48, v(32), 129, 1.1),
                P("b", "dietry", "v", 59.1, 78.4, v(33.1), 129, 1.3, ms=(12, 12)),
            ),
            extras=("kick", "snare", "hats", "swell"),
        ),
        Move(
            "P20c",
            seven,
            "house_flip",
            True,
            v(51),
            v(52),
            v(68),
            q4,
            "dietry",
            "vogue",
            (
                P("b", "vogue", "bo", 28, 48, v(32), 129, 1.1),
                P("a", "dietry", "v", 59.1, 78.4, v(33.1), 129, 1.3, ms=(12, 12)),
                P("b", "vogue", "i", 108, 124, v(52), 129),
                P("b", "vogue", "v", 109.2, 124.45, v(53.2), 129, 1.12, ms=(12, 12)),
            ),
            extras=("echo", "kick", "hats", "sweep"),
        ),
    ]


def wild() -> list[Move]:
    """Sample 16: hype2/b5.py. The mp3 starts where the script does."""
    file = "Sample 16 - go wild, fixed.mp3"
    q1, q2, q3 = 60 / 101, 60 / 106, 60 / 126

    def a(bar: float) -> float:
        return bar * 4 * q1

    up = climb(a(19), 101, 106)
    y = up[-1]
    clock = (*up, *(y + (i + 1) * q2 for i in range(9)))

    def yb(bar: float) -> float:
        return y + (bar - 48) * 4 * q2

    j = yb(60)
    hot = j + 16 * q2
    gear = hot + 16 * q2
    ct = climb(gear, 106, 126)
    k = ct[-1]

    def o(beat: float) -> float:
        return k + (beat - 32) * q3

    swaps = [0, 4, 8, 10, 12, 13, 14, 14.5, 15, 15.5, 16]
    beds = [
        P(
            "b" if i % 2 else "a",
            "hot" if i % 2 else "yeah",
            "i",
            (116 if i % 2 else 224) + x,
            (116 if i % 2 else 224) + z,
            j + x * q2,
            106,
        )
        for i, (x, z) in enumerate(zip(swaps, swaps[1:], strict=False))
    ]
    meet = o(72)
    return [
        Move("P1", file, "acapella_over_beat", True, a(3), a(3), a(11), q1, "nlu", "lows", (
            P("a", "nlu", "m", 0, 12, 0, 101), P("a", "nlu", "i", 12, 32, a(3), 101),
            P("a", "nlu", "i", 32, 44, a(8), 101),
            P("b", "lows", "v", 31.6, 64.9, a(3) - 0.4 * q1, 101, 1.25, ms=(30, 90)),
            P("b", "lows", "d", 48, 64, a(7), 101, 0.7, thin=True),
        ), extras=("echo", "claps")),
        Move("P2", file, "voice_bridge", True, a(19), y, yb(50), q2, "nlu", "yeah", (
            P("a", "nlu", "m", 124, 140, a(15), 101),
            P("a", "nlu", "d", 124, 140, a(19), up, cut=True), P("a", "nlu", "b", 124, 132, a(19), up, 0.9),
            P("b", "yeah", "o", 192, 208, a(19), up, 1.7),
            P("b", "yeah", "d", 192, 208, a(19), up, 0.7, thin=True),
            P("c", "lows", "v", 64.9, 76.95, clock[9] + 0.9 * (clock[10] - clock[9]), clock[9:],
              1.3, ms=(19, 83)),
            P("b", "yeah", "i", 192, 200, y, 106), P("b", "yeah", "m", 200, 240, yb(50), 106),
            P("b", "yeah", "v", 197.4, 200, yb(50) - 2.6 * q2, 106, ms=(20, 4)),
        ), bridge="climb", ramp=(101, 106), extras=("echo", "claps", "hats")),
        Move("P3", file, "beat_juggle", True, j, hot, hot + 16 * q2, q2, "yeah", "hot", (
            P("a", "yeah", "m", 200, 240, yb(50), 106), *beds,
            P("a", "yeah", "v", 240, 242.95, j, 106, 0.5, ms=(0, 62)),
            P("b", "hot", "v", 116.33, 132, j + 0.33 * q2, 106, 1.15, ms=(19, 4)),
            P("b", "hot", "m", 132, 147.9, hot, 106, ms=(4, 29)),
        ), extras=("hats",)),
        Move("P4", file, "gear_shift", True, gear, k, o(48), q3, "hot", "bodak", (
            P("a", "hot", "m", 132, 147.9, hot, 106),
            P("a", "hot", "d", 148, 164, gear, ct, cut=True), P("a", "hot", "o", 148, 164, gear, ct, 2.4),
            P("a", "hot", "b", 148, 160, gear, ct, 0.8),
            *(P("a", "hot", "v", 117.68, 118.38, ct[i], 106, 1.8, chop=True, ms=(8, 8))
              for i in (0, 2, 4, 6, 8, 9, 10, 11)),
            P("b", "bodak", "v", 28.6, 32, k - 3.4 * q3, 126, 1.1, ms=(20, 4)),
            P("b", "bodak", "m", 32, 48, k, 126),
        ), bridge="climb", ramp=(106, 126), extras=("kick", "claps", "hats", "riser")),
        Move("P5", file, "spoken_tag", True, o(64), meet, meet + 16 * q3, q3, "bodak", "boujee", (
            P("a", "bodak", "bo", 48, 64, o(48), 126, 1.5), P("a", "bodak", "d", 48, 64, o(48), 126),
            P("a", "bodak", "d", 48, 56, o(64), 126, 0.8, fade=(1.1, 0.8), thin=True),
            P("b", "boujee", "m", 24, 32, o(64), 126, 1.5), P("b", "boujee", "m", 32, 64, meet, 126),
        ), extras=("kick", "claps", "echo")),
        Move("P6", file, "house_flip", True, meet + 32 * q3, meet + 32 * q3, meet + 64 * q3, q3,
             "boujee", "boujee", (
            P("b", "boujee", "m", 32, 64, meet, 126),
            P("b", "boujee", "bo", 64, 96, meet + 32 * q3, 126, 1.5),
            P("b", "boujee", "d", 64, 96, meet + 32 * q3, 126),
            P("b", "boujee", "v", 64, 95.71, meet + 32 * q3, 126, 1.75, ms=(4, 83)),
        ), extras=("kick", "clap", "hats")),
    ]  # fmt: skip


def long_wild(marks: dict[str, float]) -> list[Move]:
    """Sample 17: mix_wild/build.py, section times from marks.json."""
    file = "mix_wild.wav"
    q, fast, slow, last = 60 / 93.4, 0.4, 0.6, 60 / 104

    c3, c4 = marks["Snoop vs Kanye"], marks["Gold Digger"]

    def say(deck, song, first, last_, at, gain=1.3, chop=False):
        return P(
            deck, song, "v", first, last_, c3 + at * q, 93.4, gain, chop=chop, ms=(12, 12 if chop else 35)
        )

    edges = [0, 8, 16, 20, 24, 28, 32, 34, 36, 38, 40, 42, 44, 44.5, 45, 45.5, 46, 48]
    beds = [
        P(
            "b" if i % 2 else "a",
            "gold" if i % 2 else "drop",
            "d",
            136 + x if i % 2 else 36 + x % 24,
            (136 + x if i % 2 else 36 + x % 24) + z - x,
            c3 + x * q,
            93.4,
        )
        for i, (x, z) in enumerate(zip(edges, edges[1:], strict=False))
    ]
    c7, c8 = marks["three against four"], marks["HUMBLE."]
    c9, c10 = marks["POWER vs HUMBLE."], marks["POWER"]
    p10, c11 = marks["78 becomes 104"], marks["Stronger"]
    return [
        Move("P7", file, "call_and_response", True, c3 - 0.82 * q, c4, c4 + 16 * q, q, "drop", "gold", (
            P("c", "still", "o", 96, 144, c3, 93.4, 0.9, fade=(1.0, 0.2)), *beds,
            say("a", "drop", 35.18, 41.95, -0.82, 1.35), say("b", "gold", 135.5, 143.52, 7.5, 1.15),
            say("a", "drop", 45.98, 49.95, 15.98, 1.35), say("b", "gold", 139.82, 143.52, 19.82, 1.15),
            say("a", "drop", 53.98, 57.95, 23.98, 1.35), say("b", "gold", 143.78, 147.52, 27.78, 1.15),
            say("a", "drop", 45.98, 47.85, 31.98, 1.35), say("b", "gold", 138.33, 139.52, 34.33, 1.2),
            say("a", "drop", 53.98, 55.8, 35.98, 1.35), say("b", "gold", 138.33, 139.52, 38.33, 1.2),
            *(say("a", "drop", 45.98, 46.58, x, 1.35, True) for x in (39.98, 40.98)),
            say("b", "gold", 138.33, 139.52, 42.33, 1.2),
            *(say("a", "drop", 53.98, 54.5, x, 1.3, True)
              for x in (43.98, 44.98, 45.98, 46.48, 46.98, 47.48)),
            P("b", "gold", "m", 12.46, 20, c3 + 48.46 * q, 93.4, 1.5),
            P("a", "drop", "d", 36, 44, c3 + 48 * q, 93.4, 0.6, thin=True),
            P("b", "gold", "m", 20, 39.5, c4, 93.4, 1.1),
        ), extras=("hats", "claps", "kick", "riser")),
        Move("P8", file, "tempo_pivot", True, c7, c8, c8 + 32 * fast, fast, "xgon", "humble", (
            P("a", "xgon", "m", 63.97, 127.34, c7 - 64.03 * slow, 100),
            P("a", "xgon", "d", 128, 136, c7, 100),
            P("a", "xgon", "d", 136, 144, c7 + 8 * slow, 100, fade=(1.0, 0.55), thin=True),
            P("a", "xgon", "bo", 128, 136, c7, 100, 1.1, fade=(1.0, 0.1)),
            P("b", "humble", "i", 0, 8, c7, 150, 1.8), P("b", "humble", "i", 0, 16, c7 + 8 * fast, 150, 1.8),
            P("b", "humble", "v", 1.5, 16, c7 + 9.5 * fast, 150, 1.7),
            P("b", "humble", "m", 16, 72.8, c8, 150),
        ), bridge="pivot 4:3", ramp=(100, 75), extras=("kick", "claps", "hats")),
        Move("P9", file, "argument", True, c9, c10, c10 + 32 * fast, fast, "humble", "power", (
            P("a", "humble", "i", 144, 160, c9, 150), P("a", "humble", "i", 176, 192, c9 + 16 * fast, 150),
            P("a", "humble", "i", 336, 352, c9 + 32 * fast, 150),
            P("a", "humble", "d", 96, 104, c9 + 48 * fast, 150, 0.8, thin=True),
            P("b", "power", "v", 63.99, 71.82, c9, 150, 1.25, ms=(12, 35)),
            P("a", "humble", "v", 146.0, 148.68, c9 + 10 * fast, 150, 1.35, ms=(12, 35)),
            P("b", "power", "v", 71.95, 79.95, c9 + 15.95 * fast, 150, 1.25, ms=(12, 35)),
            P("a", "humble", "v", 149.9, 152.85, c9 + 25.9 * fast, 150, 1.35, ms=(12, 35)),
            P("b", "power", "v", 80.03, 87.93, c9 + 32.03 * fast, 150, 1.25, ms=(12, 35)),
            P("a", "humble", "v", 177.85, 184.88, c9 + 41.85 * fast, 150, 1.35, ms=(12, 35)),
            P("b", "power", "m", 88, 96, c9 + 48 * fast, 150, 1.2), P("b", "power", "m", 96, 136, c10, 154),
        ), extras=("claps", "riser", "echo")),
        Move("P10", file, "tempo_pivot", True, p10, c11, c11 + 16 * last, last, "power", "strong", (
            P("a", "power", "m", 136, 144, p10 - 8 * 60 / 156, 156),
            P("a", "power", "i", 192, 216, p10, 156, 1.1, fade=(1.0, 0.7)),
            P("a", "power", "v", 143.98, 145.1, p10, 156, ms=(3, 30)),
            P("b", "strong", "d", 56, 72, p10, 104, fade=(0.2, 0.9), thin=True),
            P("b", "strong", "v", 0, 8.03, p10 + 8 * last, 104, 1.35, ms=(12, 35)),
            P("b", "strong", "m", 120, 152, c11, 104),
        ), bridge="pivot 3:4", ramp=(78, 104), extras=("kick", "claps", "hats", "riser")),
    ]  # fmt: skip


def every(marks: dict[str, float]) -> list[Move]:
    return [*basic(), *club(), switching(), chopped(), *chapters(), *wild(), *long_wild(marks)]
