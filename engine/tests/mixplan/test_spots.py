"""Where mixplan looks for a way in: at the same line ends the live planner uses."""

from dataclasses import replace

from dj.analysis.lyrics import RATE, Lyrics
from dj.engine import lines, planner, points
from dj.mixplan import spots


def test_the_new_song_comes_in_on_measured_line_ends(world, monkeypatch):
    """Weak ends are only for leaving. A plain breath in the middle of a sentence is no way in either."""
    asked = []
    real = lines.voice_map

    def voice_map(tid, analysis, entering=False):
        asked.append((tid, entering))
        return real(tid, analysis, entering)

    monkeypatch.setattr(spots.lines, "voice_map", voice_map)
    new = world.new.song
    found = spots.entries(new)
    assert asked == [(new.id, True)]
    words = real(new.id, new.analysis, entering=True)
    late = [t for t in found if t != found[0]]
    assert late and all(words.finished(t) for t in late)

    starts = points.phrase_starts(new.analysis)
    voice = [100] * round(new.duration_s * RATE)
    for t in starts[1:3]:
        voice[round((t - 0.1) * RATE) : round((t + 0.1) * RATE)] = [0] * round(0.2 * RATE)
    breathy = Lyrics(
        version=1, track_id=new.id, model="t", duration_s=new.duration_s, words=[], unknown=[], lines=[],
        notes=[], voice=voice,
    )  # fmt: skip
    ends = [(starts[1] - 0.1, starts[1] + 0.1)]
    breathy.__dict__["breaths"] = [(t - 0.1, t + 0.1) for t in starts[1:3]]
    breathy.__dict__["ends"] = ends
    monkeypatch.setattr(spots.lines, "voice_map", lambda *_, **__: breathy)
    assert starts[2] not in spots.entries(new)
    ends.append((starts[2] - 0.1, starts[2] + 0.1))
    assert starts[2] in spots.entries(new)


def test_no_clean_mix_is_planned_that_the_live_engine_would_refuse(world, monkeypatch, tmp_path):
    """It turns down whatever lands more than 100 s and two bars after the song came in."""
    old, new = world.old.song, world.new.song
    monkeypatch.setattr(points, "MAX_PLAY_S", 80.0)  # these songs are short; the mix itself needs a few bars
    bar_s = 240 / old.analysis.bpm
    limit = spots.came_in(old) + 80 + 2 * bar_s
    assert spots.latest(old) == limit
    assert all(t <= limit for t in spots.exits(old))
    stems = (frozenset(world.old.stems), frozenset(world.new.stems))
    late = []
    real = spots._ask

    def ask(*args):
        found = real(*args)
        if not isinstance(found, str) and late:  # as if this move held the voice for longer
            return replace(found, ctx=replace(found.ctx, exit_beat=found.ctx.exit_beat + late[0]))
        return found

    monkeypatch.setattr(spots, "_ask", ask)
    found = [x for x in spots.spots("last_line", old, new, stems, tmp_path) if not isinstance(x, str)]
    assert found and all(planner.lands_at(x.choice) <= limit for x in found)
    late.append(400.0)
    found = list(spots.spots("last_line", old, new, stems, tmp_path))
    assert found and all(isinstance(x, str) for x in found) and "lands after the song's time is up" in found
