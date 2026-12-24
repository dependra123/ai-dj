from dj.brain import cli
from dj.brain.simulate import format_set, simulate


def party(crate, count=45):
    for i in range(count):
        key = crate.add(
            f"Song {i}", f"Artist {i}", bpm=84 + i % 9 * 2, camelot=f"{7 + i % 3}A",
            energy=0.2 + i % 7 * 0.1, lufs=-13 + i % 6,
        )
        crate.stems(key)
    crate.scan()


def test_an_hour_of_set(crate):
    party(crate)
    steps = simulate(crate.library, 3600, seed=3, chaos=3)
    assert steps[-1].at_s >= 3500
    assert len({s.track_id for s in steps}) == len(steps)  # nothing twice within two hours
    assert all(s.plan.reason for s in steps)
    wild = [i for i, s in enumerate(steps) if s.wild and s.wild.go]
    assert 0.35 < len(wild) / len(steps) < 0.65  # chaos 3 is about every second mix
    calm = [i for i, s in enumerate(simulate(crate.library, 7200, seed=3, chaos=2)) if s.wild and s.wild.go]
    assert calm and all(b - a > 4 for a, b in zip(calm, calm[1:], strict=False))
    moves = [steps[i].wild.move for i in wild]
    assert all(a != b for a, b in zip(moves, moves[1:], strict=False))
    assert steps[1].title in format_set(steps)


def test_cli_scan_and_simulate(crate, capsys):
    party(crate, 4)
    assert cli.main(["scan", str(crate.folder)]) == 0
    assert cli.main(["simulate", "--minutes", "3"]) == 0
    assert "Artist" in capsys.readouterr().out
    assert cli.main(["scan", str(crate.folder / "nope")]) == 1
