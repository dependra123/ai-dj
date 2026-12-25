"""Every limit the mix rules hold a transition to, and the sample that set it.

P = a move the listener approved, F = one he rejected; the ids are explained in docs/handoff/rules.md and
measured in
engine/tests/engine/rules/golden/golden.json. A limit is the loosest value an approved move needs. "Today's
value"
means no sample says anything about it, so it is what the engine used before.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---- Tier 1: never waived, whatever the move.
# sample peak after the limiter. Today's value: every approved mix was already limited under it
CEILING_DB = -1.0
LOUDEST_LUFS = -8.0  # loudest 3 s, after the limiter. P13 (sample 4, 1:07)
OVER_DB = 3.0  # peak over the two songs by themselves, before the limiter. Today's value (mixplan/checks.py)
OFF_BAR = 0.2  # beats from a bar line of the new song. Today's value; every approved landing measures 0.0
# a gap: 100 ms this far under the music. No approved move has one, F4 has 0.14 s
DEAD_DB, DEAD_S = -30.0, 0.0
STRETCH = 0.167  # P20b, P20c (sample 7, 2:28 and 2:37: a voice at 129 instead of 110.5 BPM). F2 reached 0.303
# a tempo change over this needs a bridge. Today's value (points.MAX_GAP): F2 jumped 0.40 without one
JUMP = 0.08
CARRY_DB = -34.0  # something has to sound across the change. Today's value; F1 had nothing at all
# P12 (sample 4, 0:39): its beat stops a beat before its voice, so an echo is enough. P15b: 2.0
APART_BEATS = 1.0
# F3's echo (sample 5, 0:45). When the whole old song stops at once, only more than this will do
ECHO_DB = -16.4
# no bass and no voice at the same time. P2 (sample 16, 0:49). F5 5.05 s, F2 2.84 s
BARE_DB, BARE_S = -12.0, 0.97

# ---- Tier 1, voice cuts (cuts.py). Set once from the approved moves, before the rejected ones were tried.
# 1. seconds inside a word. P20b's voice (sample 7, 2:28) starts this deep in a long held word; P17 0.67, P12
# and P15b 0.56, so no rejected cut (deepest 0.68) can be told from them by this alone
MID_WORD_S = 0.76
OVER_GAP_DB = 16.7  # 2. over the quiet between two words. P15a (sample 6, 0:29); next P18, 15.6
CHOP_OFF_GRID = 0.08  # 3. beats from a sixteenth, for chops only. P7 (sample 17, 1:25)
FRAGMENT_S = 0.07  # 4. shortest piece of a word. P7 (sample 17, 1:19); next P13 and P3, 0.10
FADE_S = 0.004  # 5. the scripts' own shortest fade, in most samples. mixdown fades every hard edge as long
SPIKE_DB = 2.7  # 5. sharpest edge at a cut against the 0.2 s around it. P16 (sample 6, 0:53); next P5, 1.4
HANGING_S = 0.87  # 6. a word cut short, then no voice. P9 (sample 17, 4:25); next P15a, 0.76

# ---- Tier 2: today's limits, which an approved kind of move may pass within its allowance.
TEMPO = 0.08  # how far the groove may move in a mix. Today's value (points.MAX_GAP)
OFF_KEY_S = 2.0  # voice over music it doesn't fit, before it counts. Today's value (rules._off_key)
VOICES_S, BASSLINES_S = 0.0, 0.05  # both at once. Today's values: any voice, two 50 ms windows of bass

# Any allowance at all needs these.
ONE_VOICE = 0.965  # share of the singing with one voice on. P3 (sample 16, 1:21)
HOLDS_DB = -2.0  # loudness after the landing against before the move. P18 (sample 6, 1:44)


@dataclass(frozen=True)
class Allowance:
    """What one kind of move may do that the soft rules forbid. Each number is the most an approved one
    did."""

    window: float  # beats from the start of the trick to its landing
    off_key_s: float = OFF_KEY_S
    slower: float = 1 - TEMPO  # groove tempo after the move / before it
    faster: float = 1 + TEMPO
    voices_s: float = VOICES_S
    basslines_s: float = BASSLINES_S


# Kinds of move the listener approved. A kind that isn't here gets no allowance.
# An energy allowance isn't here because none is needed: no approved move sinks more than 6.5 dB before its
# drop (P9;
# limit points.SAG_DB = 7.5) or opens more than 1.1 dB under the old song (P18; limit points.SOFT_DB = 10).
HYPE: dict[str, Allowance] = {
    # Its trick starts on the landing. P1 (sample 16, 0:07): the old song's last word runs into the new voice.
    # P11 had 8.6 s off key
    "acapella_over_beat": Allowance(window=0.0, off_key_s=18.0, voices_s=0.24),
    # P2 (sample 16, 0:49): 101 to 106 BPM is inside the normal range
    "voice_bridge": Allowance(window=16.4, off_key_s=6.0, voices_s=0.27),
    # P3 (sample 16, 1:21). Its voice fits the other beat, so nothing off key
    "beat_juggle": Allowance(window=16.0, voices_s=0.36),
    # P4 (sample 16, 1:39): 106 to 126 BPM
    "gear_shift": Allowance(window=17.5, faster=1.189),
    # P5 (sample 16, 2:03): only drums under the tag, so nothing off key
    "spoken_tag": Allowance(window=8.0),
    # P7 (sample 17, 0:59), from its first words, 0.8 beats ahead of the bar
    "call_and_response": Allowance(window=56.8, off_key_s=10.4, voices_s=0.05),
    # P8 (sample 17, 3:21): 100 to 75. P10 (5:03): 78 to 104, a voice off key for 4.4 s
    "tempo_pivot": Allowance(window=24.0, off_key_s=4.4, slower=0.75, faster=1.333),
    # P9 (sample 17, 4:22)
    "argument": Allowance(window=56.0, off_key_s=9.0, voices_s=0.36),
    # P13 (sample 4, 1:07): 99 to 134 BPM
    "fake_drop": Allowance(window=8.5, faster=1.354),
    # P15a (sample 6, 0:29)
    "line_trade": Allowance(window=5.3, off_key_s=2.9, voices_s=0.01),
    # P15c (sample 6, 1:57): half time, then 67 to 77.5
    "melody_join": Allowance(window=17.9, off_key_s=3.6, faster=1.157),
    # P20a (sample 7, 2:03): 110.5 to 129 BPM
    "tempo_jump": Allowance(window=22.0, off_key_s=4.0, faster=1.167, basslines_s=0.5),
    # P20c (sample 7, 2:37). P6 and P19 stayed in key
    "house_flip": Allowance(window=1.0, off_key_s=3.5),
    # P20b (sample 7, 2:28). Not in the app yet
    "garage_flip": Allowance(window=0.0, off_key_s=7.4),
}
# One pair may climb further than its kind of move: POWER into Stronger, 154 to 208 (half: 104). The user said
# yes to this on Dec 24, for this pair and this move only. The general limit stays P10's.
FASTER: dict[tuple[str, str, str], float] = {("tempo_pivot", "c452453d", "eb6b79b4"): 1.35}
# Approved inside every soft rule, so they need no allowance: title_echo (P12, P15b), jersey_flip (P14),
# dembow_flip
# (P16), reverse_swell (P17), vocal_handover (P18).
