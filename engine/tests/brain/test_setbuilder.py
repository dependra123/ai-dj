import pytest

from dj.brain import SetBuilder, import_playlist, match_playlist
from dj.brain.music import key_fit, tempo
from dj.brain.setbuilder import energy_target
from dj.contracts import RequestItem, SetState

BAR = 240 / 90


def state(current=None, **over):
    values = dict(
        current_id=current, position_s=0, elapsed_s=600, target_length_s=3600, recent_ids=[],
        queue_ids=[], requests=[], locked=False, seed=1,
    )
    return SetState(**(values | over))


def build(crate):
    crate.scan()
    return SetBuilder(crate.library)


def request(key, votes=1, name="Sam", hype=False, at="2026-01-01", status="queued"):
    return RequestItem(
        id=key + at, track_id=key, requested_by=name, votes=votes, hype=hype, status=status, created_at=at
    )


def test_tempo_and_key_maths():
    assert tempo(90, 90) == (0, 1)
    gap, rate = tempo(140, 72)  # half time
    assert rate == pytest.approx(140 / 144) and gap < 0.03
    assert key_fit("8A", "8A") == 1 > key_fit("8A", "9A") > key_fit("8A", "10A") > key_fit("8A", "2A")
    assert key_fit("12A", "1A") == key_fit("8A", "9A") and key_fit("8A", "8B") == 0.85


def test_energy_arc():
    targets = [energy_target(t, 3600)[0] for t in (0, 600, 1200, 2400, 3300, 3599)]
    assert targets[0] < targets[1] < targets[2] == targets[3] > targets[4] > targets[5]
    assert energy_target(10**5, None) == (0.8, "peak")


def test_opener(crate):
    crate.add("One", "A", bpm=90)
    plan = build(crate).next(state(elapsed_s=0))
    assert plan.from_id == plan.to_id and plan.bars == 0 and "opening" in plan.reason


def test_prefers_close_tempo_and_key_and_blends(crate):
    now = crate.add("Now", "A", bpm=90, camelot="8A")
    good = crate.add("Good", "B", bpm=92, camelot="9A")
    crate.add("Fast", "C", bpm=130, camelot="8A")
    crate.add("Clash", "D", bpm=90, camelot="2B")
    plan = build(crate).next(state(now))
    assert (plan.from_id, plan.to_id, plan.tier) == (now, good, "clean")
    assert plan.transition == "bass_swap" and plan.bars == 8
    assert plan.stretch_ratio == pytest.approx(90 / 92)
    assert "90->92 BPM" in plan.reason and "key 8A->9A" in plan.reason


def test_leaves_on_a_phrase_after_verse_and_hook(crate):
    now = crate.add("Now", "A", bpm=90)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(32 * BAR)  # intro 8 + verse 16 + hook 8
    assert "first verse and hook" in plan.reason
    later = build(crate).next(state(now, position_s=33 * BAR))
    assert later.out_at_s > 33 * BAR and later.out_at_s / (8 * BAR) % 1 == pytest.approx(0, abs=1e-6)


def test_banger_gets_a_second_verse(crate):
    now = crate.add("Now", "A", bpm=90)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now, requests=[request(now, hype=True, status="scheduled")]))
    assert plan.out_at_s == pytest.approx(56 * BAR)


def test_out_point_avoids_a_vocal_line(crate):
    now = crate.add("Now", "A", bpm=90, vocals=[(31 * BAR, 33 * BAR)])
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s != pytest.approx(32 * BAR)
    assert not 31 * BAR < plan.out_at_s < 33 * BAR


def test_says_when_no_phrase_is_vocal_free(crate):
    now = crate.add("Now", "A", bpm=90, vocals=[(0, 1000)])
    crate.add("Next", "B", bpm=90)
    assert "every phrase start has a vocal" in build(crate).next(state(now)).reason


@pytest.mark.parametrize(
    "incoming, transition",
    [
        (dict(bpm=120), "echo_out"),
        (dict(bpm=90, camelot="3B"), "drop_on_1"),
        (dict(bpm=90, vocals=[(-0.0, 60)]), "filter_fade"),
    ],
)
def test_transition_choice(crate, incoming, transition):
    now = crate.add("Now", "A", bpm=90)
    crate.add("Next", "B", **incoming)
    assert build(crate).next(state(now)).transition == transition


def test_drop_on_4_for_a_pickup(crate):
    now = crate.add("Now", "A", bpm=90, vocals=[])
    new = crate.add("Next", "B")
    grid = crate.make_analysis(new, bpm=90, vocals=[(2 * BAR - 0.4, 20 * BAR)])
    crate.cache(new, grid.model_copy(update={"phrases": [2, 10, 18]}))
    plan = build(crate).next(state(now))
    assert plan.transition == "drop_on_4" and plan.in_at_s == pytest.approx(2 * BAR)


def test_copes_without_analysis(crate):
    now = crate.add("Now", "A")
    crate.add("Next", "B")
    plan = build(crate).next(state(now))
    assert plan.transition == "echo_out" and "not analysed" in plan.reason
    assert 0 < plan.out_at_s < 200


def test_no_repeat_within_two_hours_even_from_another_file(crate):
    now = crate.add("Now", "A", bpm=90)
    heard = crate.add("Heard", "B", bpm=90)
    crate.write_song(crate.folder / "rip2.wav", "Heard", "B", seed="other rip")
    fresh = crate.add("Fresh", "C", bpm=150)
    builder = build(crate)
    assert {builder.next(state(now, recent_ids=[heard], seed=s)).to_id for s in range(5)} == {fresh}


def test_small_library_reuses_the_oldest(crate):
    keys = [crate.add(name, name, bpm=90) for name in ("One", "Two", "Three", "Four")]
    plan = build(crate).next(state(keys[0], recent_ids=keys[1:]))
    assert plan.to_id == keys[3] and "reusing" in plan.reason


def test_reuse_goes_by_latest_play_and_keeps_rotating(crate):
    keys = [crate.add(str(i), str(i), bpm=90) for i in range(6)]
    builder = build(crate)
    current, recent = keys[0], []
    played = []
    for _ in range(30):
        following = builder.next(state(current, recent_ids=recent)).to_id
        recent.insert(0, current)  # repeats stay in the list, newest first
        current = following
        played.append(current)
    assert all(len(set(played[i : i + 4])) == 4 for i in range(6, 27))


def test_nothing_to_play(crate):
    only = crate.add("Only", "A")
    with pytest.raises(LookupError):
        build(crate).next(state(only))


def test_queue_then_requests_by_votes(crate):
    now = crate.add("Now", "A", bpm=90)
    best = crate.add("Best", "B", bpm=90)
    quiet = crate.add("Quiet", "C", bpm=150)
    loud = crate.add("Loud", "D", bpm=130)
    builder = build(crate)
    asks = [request(quiet, votes=1), request(loud, votes=3, name="Kim")]
    plan = builder.next(state(now, requests=asks))
    assert plan.to_id == loud and "requested by Kim (3 vote(s))" in plan.reason
    assert builder.next(state(now, requests=asks, queue_ids=[best])).to_id == best
    # Already played: the request waits.
    assert builder.next(state(now, requests=asks, recent_ids=[loud])).to_id == quiet
    done = [request(loud, status="scheduled")]
    assert builder.next(state(now, requests=done)).to_id == best


def test_playlist_membership_and_order(crate):
    now = crate.add("Now", "A", bpm=90)
    second = crate.add("Second", "B", bpm=90)
    third = crate.add("Third", "C", bpm=90)
    crate.add("Stranger", "D", bpm=90)
    builder = build(crate)

    class Client:
        def get_playlist(self, playlistId, limit=None):
            pairs = [("A", "Now"), ("B", "Second"), ("C", "Third")]
            return {"tracks": [{"title": t, "artists": [{"name": a}]} for a, t in pairs]}

    db = crate.library.db_path
    import_playlist("PLx1", db_path=db, client=Client())
    match_playlist("PLx1", db_path=db)
    for seed in range(5):
        plan = builder.next(state(now, seed=seed))
        assert plan.to_id == second and "playlist #2" in plan.reason
    assert builder.next(state(second, recent_ids=[now])).to_id == third


def test_energy_follows_the_arc(crate):
    now = crate.add("Now", "A", bpm=90)
    soft = crate.add("Soft", "B", bpm=90, energy=0.1, lufs=-18)
    hard = crate.add("Hard", "C", bpm=90, energy=0.9, lufs=-6)
    builder = build(crate)
    assert builder.next(state(now, elapsed_s=0)).to_id == soft
    assert builder.next(state(now, elapsed_s=1800)).to_id == hard


def test_decision_is_logged(crate):
    now = crate.add("Now", "A", bpm=90)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    logged = crate.library.decisions()[0]
    assert (logged["kind"], logged["from_track"], logged["to_track"]) == ("set", now, plan.to_id)
    assert logged["reason_json"]["reason"] == plan.reason



@pytest.mark.parametrize("confidence", [0.3, 1])
@pytest.mark.parametrize("intro", [[], [(0, 20)]])
def test_late_blend_stays_on_grid(crate, confidence, intro):
    now = crate.add("Now", "A", vocals=[], confidence=confidence)
    crate.add("Next", "B", vocals=intro)
    builder = build(crate)
    plan = builder.next(state(now, position_s=130))
    assert plan.out_at_s == pytest.approx(56 * BAR)
    assert plan.out_at_s + plan.bars * BAR <= 63 * BAR
    assert plan.transition == "drop_on_1"


def test_shortens_blend_to_remaining_bars(crate):
    now = crate.add("Now", "A", vocals=[], confidence=1)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now, position_s=110))
    assert plan.out_at_s == pytest.approx(48 * BAR)
    assert (plan.transition, plan.bars) == ("bass_swap", 8)


@pytest.mark.parametrize("confidence", [0.3, 1])
def test_pickup_does_not_cut_previous_beat(crate, confidence):
    now = crate.add("Now", "A", vocals=[(30 * BAR, 32 * BAR - 0.1)], confidence=confidence)
    new = crate.add("Next", "B")
    grid = crate.make_analysis(new, vocals=[(2 * BAR - 0.4, 2 * BAR)])
    crate.cache(new, grid.model_copy(update={"phrases": [2, 10, 18]}))
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(32 * BAR)
    assert plan.transition == "drop_on_1"


@pytest.mark.parametrize("vocals, bars", [([], 8), ([(47, 49)], 8), ([(39, 41)], 8), ([(39, 49)], 8)])
def test_rough_vocals_guide_blend_end(crate, vocals, bars):
    now = crate.add("Now", "A", vocals=[(a * BAR, b * BAR) for a, b in vocals], confidence=0.49)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(32 * BAR)
    assert plan.bars == bars
    assert "guess" in plan.reason


def test_rough_vocals_guide_filter_fade(crate):
    now = crate.add("Now", "A", vocals=[(39 * BAR, 60 * BAR)], confidence=0.3)
    crate.add("Next", "B", vocals=[(0, 20)])
    plan = build(crate).next(state(now))
    assert plan.transition == "filter_fade" and "guess" in plan.reason and "may be mid-line" in plan.reason


def test_trusted_vocals_leave_on_a_clear_phrase_in_the_window(crate):
    now = crate.add("Now", "A", seconds=171, vocals=[(31 * BAR, 171)], confidence=1)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(24 * BAR)  # the hook end itself has a line over it


def test_trusted_vocals_beat_the_window(crate):
    now = crate.add("Now", "A", seconds=240)
    grid = crate.make_analysis(now, vocals=bars((0.5, 63.5)), confidence=1)
    crate.cache(now, grid.model_copy(update={
        "downbeats": [i * BAR for i in range(90)], "phrases": list(range(0, 90, 8)),
    }))
    crate.add("Next", "B", bpm=90)
    assert build(crate).next(state(now)).out_at_s == pytest.approx(64 * BAR)  # 2:50


@pytest.mark.parametrize("position", [0, 150])
def test_trusted_vocals_play_to_end(crate, position):
    now = crate.add("Now", "A", seconds=171, vocals=[(1, 171)], confidence=0.5)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now, position_s=position))
    assert plan.out_at_s == 171 and plan.bars == 0
    assert "end" in plan.reason


@pytest.mark.parametrize("start", [1, 2 * BAR - 0.1])
def test_first_clear_incoming_phrase(crate, start):
    key = crate.add("Next", "B")
    grid = crate.make_analysis(key, vocals=[(start, 5 * BAR)])
    crate.cache(key, grid.model_copy(update={"phrases": [2, 10, 18]}))
    assert build(crate).next(state()).in_at_s == pytest.approx(10 * BAR)


def test_warns_when_no_clear_incoming_phrase(crate):
    key = crate.add("Next", "B")
    grid = crate.make_analysis(key, vocals=[(1, 60 * BAR)])
    crate.cache(key, grid.model_copy(update={"phrases": [2, 10, 18]}))
    assert "no clear incoming phrase" in build(crate).next(state()).reason


@pytest.mark.parametrize("copy_title", ["Current", "Recent"])
def test_reuse_ages_songs_across_copies(crate, copy_title):
    now, recent, old = [crate.add(title, "A") for title in ("Current", "Recent", "Old")]
    crate.write_song(crate.folder / "copy.wav", copy_title, "A")
    plan = build(crate).next(state(now, recent_ids=[recent, old]))
    assert plan.to_id == old


def test_other_copy_is_allowed_when_it_is_the_only_choice(crate):
    now = crate.add("Only", "A")
    crate.write_song(crate.folder / "copy.wav", "Only", "A")
    assert build(crate).next(state(now)).to_id != now


def test_ranking_retains_only_a_small_lru(crate, monkeypatch):
    import weakref
    from pathlib import Path

    keys = [crate.add(str(i), "A", seconds=1, bpm=80 + i) for i in range(32)]
    builder = build(crate)
    reads = []
    original = Path.read_bytes

    def record(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", record)
    refs = [weakref.ref(crate.library.analysis(key)) for key in keys]
    assert 1 < sum(ref() is not None for ref in refs) <= 16
    assert crate.library.analysis(keys[-1]) is refs[-1]()
    reads.clear()
    plan = builder.next(state(keys[0]))
    assert len(reads) <= 2  # full grids only for the two decks
    assert "BPM" in plan.reason


def regrid(crate, key, phrases=None, **analysis):
    """Replace a track's analysis, optionally with its own phrase starts (in bars)."""
    grid = crate.make_analysis(key, **analysis)
    crate.cache(key, grid.model_copy(update={"phrases": phrases}) if phrases else grid)


def bars(*spans):
    return [(a * BAR, b * BAR) for a, b in spans]


@pytest.mark.parametrize("phrases", [list(range(1, 64, 8)), list(range(2, 64, 8))])
def test_never_enters_late(crate, phrases):
    # Only a phrase near the very end is clear of vocals.
    key = crate.add("Next", "B")
    regrid(crate, key, phrases, vocals=bars((0, 55)))
    plan = build(crate).next(state())
    assert plan.in_at_s == pytest.approx(phrases[0] * BAR)
    assert "no clear incoming phrase" in plan.reason


def test_entry_looks_no_further_than_a_quarter_of_the_song(crate):
    key = crate.add("Next", "B")
    grid = crate.make_analysis(key, vocals=bars((0, 9.5)))
    short = {"downbeats": grid.downbeats[:32], "phrases": [1, 9, 17, 25], "sections": []}
    crate.cache(key, grid.model_copy(update=short))  # 85 s long, so bar 17 (45 s) is too late
    plan = build(crate).next(state())
    assert plan.in_at_s == pytest.approx(BAR) and "no clear incoming phrase" in plan.reason


@pytest.mark.parametrize("confidence", [0.3, 1])
def test_play_length_counts_from_the_mix_in(crate, confidence):
    now = crate.add("Now", "A")
    grid = crate.make_analysis(now, vocals=bars((0.5, 2)), confidence=confidence)  # comes in at bar 9
    crate.cache(now, grid.model_copy(update={"phrases": list(range(1, 64, 8)), "sections": []}))
    crate.add("Next", "B", bpm=90)
    start = 9 * BAR
    for position in (start, start + 20):
        plan = build(crate).next(state(now, position_s=position))
        assert 60 <= plan.out_at_s - start <= 120


@pytest.mark.parametrize("vocals", [
    bars((0, 1000)),  # a vocal over every phrase start
    bars((0.5, 79)),  # the first clear phrase is past three minutes
])
def test_rough_vocals_hold_the_window(crate, vocals):
    now = crate.add("Now", "A", seconds=240)
    grid = crate.make_analysis(now, vocals=vocals)
    crate.cache(now, grid.model_copy(update={
        "downbeats": [i * BAR for i in range(90)], "phrases": list(range(0, 90, 8)),
    }))
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert 45 <= plan.out_at_s <= 150
    assert plan.out_at_s / (8 * BAR) % 1 == pytest.approx(0, abs=1e-6)
    assert "guess" in plan.reason


def test_rough_vocals_take_the_widest_gap(crate):
    # Every phrase start has a vocal; the breath just before bar 40 is by far the longest.
    now = crate.add("Now", "A", vocals=bars((0, 23.9), (23.98, 39.1), (39.9, 100)))
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(40 * BAR)
    assert "widest gap" in plan.reason


def test_fade_does_not_wait_past_the_window(crate):
    # The only clear ending for a filter fade is after 2:30.
    now = crate.add("Now", "A", seconds=240)
    grid = crate.make_analysis(now, vocals=bars((33, 63.5), (73, 75)))
    crate.cache(now, grid.model_copy(update={
        "downbeats": [i * BAR for i in range(90)], "phrases": list(range(0, 90, 8)),
    }))
    crate.add("Next", "B", vocals=[(0, 20)])
    plan = build(crate).next(state(now))
    assert plan.out_at_s <= 150


@pytest.mark.parametrize("vocals, position, says", [
    (bars((39, 49)), 0, "vocal"),  # plenty of song left, a line runs over both blend ends
    ([], 130, "bars left"),
])
def test_says_why_there_is_no_blend(crate, vocals, position, says):
    now = crate.add("Now", "A", vocals=vocals, confidence=0.9)
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now, position_s=position))
    assert (plan.transition, plan.bars) == ("drop_on_1", 0)
    why = plan.reason.rsplit("drop on the 1: ", 1)[1]
    assert says in why and "before the end" not in why


def test_a_redone_analysis_is_ranked_again(crate):
    key = crate.add("One", "A", bpm=90)
    crate.scan()
    assert crate.library.ranking(key).bpm == 90
    regrid(crate, key, bpm=120)
    assert crate.library.ranking(key).bpm == 120


@pytest.mark.parametrize("incoming, transition", [([], "bass_swap"), ([(6 * BAR, 60)], "filter_fade")])
def test_rough_map_blends_when_a_cut_would_be_mid_line_too(crate, incoming, transition):
    vocals = bars((0, 100))
    now = crate.add("Now", "A", vocals=vocals)
    crate.add("Next", "B", vocals=incoming)
    plan = build(crate).next(state(now))
    assert (plan.transition, plan.bars) == (transition, 8)
    assert "may be mid-line" in plan.reason


def test_trusted_map_never_blends_over_a_line(crate):
    now = crate.add("Now", "A", vocals=bars((0, 100)), confidence=0.9)
    crate.add("Next", "B", vocals=[])
    plan = build(crate).next(state(now))
    assert plan.bars == 0 and "mid-line" not in plan.reason


def test_request_wins_when_everything_has_played(crate):
    keys = [crate.add(name, name, bpm=90) for name in ("One", "Two", "Three", "Four")]
    builder = build(crate)
    asked = [request(keys[0], votes=9), request(keys[1])]
    plan = builder.next(state(keys[0], recent_ids=keys[1:], requests=asked))
    assert plan.to_id == keys[1] and "requested by" in plan.reason  # not the song that is playing
    # With something fresh left, a recently played request still waits.
    plan = builder.next(state(keys[0], recent_ids=[keys[1]], requests=asked))
    assert plan.to_id in keys[2:]


def test_late_exit_gives_the_real_reason(crate):
    now = crate.add("Now", "A", seconds=240)
    grid = crate.make_analysis(now, vocals=bars((0, 63.5)), confidence=0.9)
    crate.cache(now, grid.model_copy(update={
        "downbeats": [i * BAR for i in range(90)], "phrases": list(range(0, 90, 8)),
    }))
    crate.add("Next", "B", bpm=90)
    plan = build(crate).next(state(now))
    assert plan.out_at_s == pytest.approx(64 * BAR)
    assert "first clear phrase after 2:30" in plan.reason
