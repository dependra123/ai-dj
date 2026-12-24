"""pair-lyrics with a fake LLM: only real lines are kept, and a finished batch is not sent again."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from dj.analysis.cache import read_model, write_model
from dj.brain import gemini, llm, pairings, tags
from dj.brain.db import connect
from dj.config import Config, load_config

A, B = "a" * 16, "b" * 16


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "none"))
    config = load_config()
    with connect(config.db_path) as db:
        for tid in (A, B):
            db.execute(
                "INSERT INTO tracks VALUES(?,?,?,'Me','',100,0,NULL,0,NULL,44100,'now',1)",
                (tid, str(tmp_path / f"{tid}.mp3"), tid[0]),
            )
    for tid in (A, B):
        line = tags.Quote(start=1.234, end=2.5, text=f"line of {tid[0]}")
        saved = tags.Tags(
            version=tags.TAGS_VERSION, track_id=tid, tagged_by="m", themes=["x"], mood=[], energy_words=[],
            quotable=[line], title_lines=[], question_lines=[], answer_lines=[],
        )  # fmt: skip
        write_model(tags.path_of(config, tid), saved)
    return config


class Fake:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.asked: list[str] = []
        self.limiters = {llm.PAIR_MODEL: SimpleNamespace(tokens=200_000)}

    def chat(self, model: str, system: str, user: str) -> llm.Reply:
        assert model == llm.PAIR_MODEL
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return llm.Reply(reply, 100)


def pair(first: str, second: str, start: float = 1.23) -> dict[str, object]:
    return {
        "first": {"song": first, "start": start, "end": 2.5},
        "second": {"song": second, "start": 1.23, "end": 2.5},
        "kind": "callback",
        "reason": "same line",
    }


def run(config: Config, fake: Fake, tmp_path: Path) -> bool:
    log = tmp_path / "pair.log"
    return pairings.pair_library(config, cast(gemini.Gemini, fake), log=log, show=lambda _: None)


def test_keeps_only_real_pairings_and_skips_done_work(config: Config, tmp_path: Path) -> None:
    listed = [pair(A, B), pair(A, A), pair(A, "c" * 16), pair(B, A, start=9.0)]
    fake = Fake("junk", json.dumps({"pairings": listed}))
    assert run(config, fake, tmp_path)
    assert len(fake.asked) == 2 and "line of a" in fake.asked[0] and "line of b" in fake.asked[0]
    saved = read_model(pairings.path_of(config), pairings.Pairings)
    assert saved and saved.made_by == llm.PAIR_MODEL and len(saved.pairings) == 1
    found = saved.pairings[0]
    assert (found.first.track_id, found.first.start, found.second.track_id) == (A, 1.234, B)
    assert run(config, Fake(), tmp_path)  # nothing sent
    assert read_model(pairings.path_of(config), pairings.Pairings) == saved


def test_a_stop_saves_nothing_false(config: Config, tmp_path: Path) -> None:
    assert not run(config, Fake(llm.ModelStop("budget used up")), tmp_path)
    assert not pairings.path_of(config).exists()


def test_no_real_pairing_is_a_bad_answer(config: Config, tmp_path: Path) -> None:
    made_up = json.dumps({"pairings": [pair(A, "c" * 16)]})
    fake = Fake(made_up, made_up)
    assert not run(config, fake, tmp_path)
    assert len(fake.asked) == 2 and not pairings.path_of(config).exists()


def test_an_empty_batch_is_asked_again(config: Config, tmp_path: Path) -> None:
    none = json.dumps({"pairings": []})
    assert run(config, Fake(none), tmp_path)
    assert not pairings.path_of(config).exists()
    fake = Fake(json.dumps({"pairings": [pair(A, B)]}))
    assert run(config, fake, tmp_path) and len(fake.asked) == 1


def test_batches() -> None:
    assert pairings.batches_of(["aaaa", "bbbb", "cccc"], 10) == [[0, 1], [2]]
