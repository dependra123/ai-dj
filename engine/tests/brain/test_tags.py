"""tag-lyrics with a fake LLM: what is saved, what is dropped, and that nothing is done twice."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dj.analysis import lyrics
from dj.analysis.cache import write_model
from dj.brain import llm, pairings, tags
from dj.brain.db import connect
from dj.config import Config, load_config


def words(count: int = 18) -> list[lyrics.Word]:
    """Three words to a line, a second's pause between lines."""
    return [
        lyrics.Word(start=i // 3 * 2 + i % 3 * 0.3, end=i // 3 * 2 + i % 3 * 0.3 + 0.25, text=f"w{i}",
                    confidence=1)
        for i in range(count)
    ]  # fmt: skip


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DJ_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DJ_ENV_FILE", str(tmp_path / "none"))
    config = load_config()
    with connect(config.db_path) as db:
        for tid, title in (("a" * 16, "Alpha"), ("b" * 16, "Beta"), ("c" * 16, "Quiet")):
            db.execute(
                "INSERT INTO tracks VALUES(?,?,?,'Me','',100,0,NULL,0,NULL,44100,'now',1)",
                (tid, str(tmp_path / f"{title}.mp3"), title),
            )
    for tid in ("a" * 16, "b" * 16):
        found = lyrics.Lyrics(
            version=lyrics.LYRICS_VERSION, track_id=tid, model="test", duration_s=100, words=words(),
            unknown=[], lines=[], notes=[], voice=[],
        )  # fmt: skip
        write_model(lyrics.path_of(tid), found)
    return config


GOOD = json.dumps({
    "themes": ["money"], "mood": ["hard"], "energy_words": ["go", 5],
    "quotable": [{"from": 1, "to": 2}, {"from": 0, "to": 1}, {"from": 4, "to": 9}, {"from": "2"}, 7,
                 {"from": 3, "to": 5}, {"from": 2}, {"from": 3}, {"from": 4}, {"from": 5}],
    "question_lines": [{"from": 3}], "answer_lines": None,
})  # fmt: skip


class Fake:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.asked: list[str] = []

    def chat(self, system: str, user: str) -> llm.Reply:
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return llm.Reply(reply, 500)


def run(
    config: Config, tmp_path: Path, *fakes: Fake, limit: int | None = None, said: list[str] | None = None
) -> tags.Summary:
    taggers = [tags.Tagger(f"fake{i}", fake.chat) for i, fake in enumerate(fakes, 1)]
    log = tmp_path / "tag.log"
    show = (lambda _: None) if said is None else said.append
    return tags.tag_library(config, taggers, limit=limit, log=log, show=show)


def test_saves_checked_tags_and_resumes(config: Config, tmp_path: Path) -> None:
    fake = Fake("```json\n" + GOOD + "\n```")
    done = run(config, tmp_path, fake, limit=1)
    assert done == tags.Summary(tagged=1, skipped=0, wordless=1, failed=0, left=1, tokens=500)
    saved = tags.load_tags(config, "a" * 16)
    assert saved and saved.tagged_by == "fake1" and saved.energy_words == ["go"]
    assert saved.quotable[0] == tags.Quote(start=0, end=2.85, text="w0 w1 w2 w3 w4 w5")
    assert [x.start for x in saved.quotable] == [0, 2, 4, 6, 8]  # the 3-line one is dropped
    assert [(x.start, x.text) for x in saved.question_lines] == [(4, "w6 w7 w8")]
    # only the lines and their times go out: no title, no library
    assert fake.asked[0].startswith("1 0.00-0.85 w0 w1 w2\n") and "Alpha" not in fake.asked[0]

    done = run(config, tmp_path, Fake(GOOD))
    assert done == tags.Summary(tagged=1, skipped=1, wordless=1, failed=0, left=0, tokens=500)
    assert run(config, tmp_path, Fake()).skipped == 2
    assert len((tmp_path / "tag.log").read_text().splitlines()) == 2


def test_bad_answer_is_tried_twice_then_skipped(config: Config, tmp_path: Path) -> None:
    fake = Fake("not json", "{}", "nope", GOOD)
    done = run(config, tmp_path, fake)
    assert (done.tagged, done.failed, done.left, done.stopped) == (1, 1, 1, False)
    assert done.tokens == 2000 and not fake.replies
    assert tags.load_tags(config, "a" * 16) is None and tags.load_tags(config, "b" * 16)
    assert "failed (fake1): The answer had no usable themes" in (tmp_path / "tag.log").read_text()


def test_a_model_at_its_limit_hands_its_songs_over(config: Config, tmp_path: Path) -> None:
    for _ in range(5):  # whichever worker goes first
        limited = Fake(llm.ModelStop("budget used up", "tomorrow"))
        done = run(config, tmp_path, limited, Fake(GOOD, GOOD))
        assert (done.tagged, done.failed, done.left, done.stopped) == (2, 0, 0, False)
        for tid in ("a" * 16, "b" * 16):
            tags.path_of(config, tid).unlink()


def test_stops_cleanly_when_no_model_can_go_on(config: Config, tmp_path: Path) -> None:
    said: list[str] = []
    done = run(config, tmp_path, Fake(llm.ModelStop("one out")), Fake(llm.ModelStop("two out")), said=said)
    assert (done.tagged, done.left, done.stopped) == (0, 2, True)
    done = run(config, tmp_path, Fake(llm.LLMStop("refused")), said=said)
    assert (done.left, done.stopped, said[-1]) == (2, True, "fake1: refused")


def answer_with(quotes: int) -> str:
    data = json.loads(GOOD)
    data["quotable"] = [{"from": i} for i in range(1, quotes + 1)]
    return json.dumps(data)


@pytest.mark.parametrize(
    ("replies", "kept"),
    [
        ([answer_with(4), answer_with(5)], 5),
        ([answer_with(4), answer_with(2)], 4),
        ([answer_with(0), answer_with(0)], 0),
        ([answer_with(3), "not json"], 3),
        ([answer_with(3), llm.ModelStop("budget used up")], 3),
        (["not json", answer_with(1)], 1),
    ],
)
def test_too_few_quotes_asks_once_more(
    config: Config, tmp_path: Path, replies: list[str | Exception], kept: int
) -> None:
    fake = Fake(*replies)
    done = run(config, tmp_path, fake, limit=1)
    saved = tags.load_tags(config, "a" * 16)
    assert (done.tagged, done.failed, done.stopped) == (1, 0, False)
    assert saved and len(saved.quotable) == kept and len(fake.asked) == 2


def test_long_quotes_are_dropped() -> None:
    lines = [tags.Quote(start=i * 5, end=i * 5 + 4, text="x") for i in range(3)]
    value = [{"from": 1}, {"from": 1, "to": 2}, {"from": 1, "to": 3}]
    assert tags._quotes(value, lines, 10) == lines[:1]  # 9 seconds, then 3 lines


def test_older_tags_are_done_again(config: Config, tmp_path: Path) -> None:
    run(config, tmp_path, Fake(GOOD, GOOD))
    old = tags.load_tags(config, "a" * 16)
    assert old
    write_model(tags.path_of(config, "a" * 16), old.model_copy(update={"version": 2}))
    done = run(config, tmp_path, Fake(GOOD))
    assert (done.tagged, done.skipped) == (1, 1)


def test_each_model_gets_work(config: Config, tmp_path: Path) -> None:
    for _ in range(20):
        first, second = Fake(GOOD, GOOD), Fake(GOOD, GOOD)
        taggers = [tags.Tagger("one", first.chat, 3), tags.Tagger("two", second.chat, 3)]
        done = tags.tag_library(config, taggers, log=tmp_path / "tag.log", show=lambda _: None)
        assert (done.tagged, len(first.asked), len(second.asked)) == (2, 1, 1)
        for tid in ("a" * 16, "b" * 16):
            tags.path_of(config, tid).unlink()


def test_title_lines_are_found_here() -> None:
    lines = [tags.Quote(start=0, end=1, text="Big money, now"), tags.Quote(start=2, end=3, text="small")]
    assert tags.title_lines("Big Money (feat. X)", lines) == lines[:1]
    assert tags.title_lines("Go", lines) == []


def test_no_key_is_one_line(config: Config, capsys: pytest.CaptureFixture[str]) -> None:
    assert tags.tag_command(3, settings=llm.Settings()) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err.startswith("No TAG_LLM_KEY") and said.err.count("\n") == 1


@pytest.mark.parametrize("limit", [1, None])
def test_a_full_run_starts_pairing(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int | None
) -> None:
    paired: list[bool] = []

    class FakeGemini:
        def __init__(self, *args: object) -> None:
            pass

        def chat(self, model: str, system: str, user: str) -> llm.Reply:
            return llm.Reply(GOOD, 1)

    monkeypatch.setattr(tags, "Gemini", FakeGemini)
    monkeypatch.setattr(tags, "REPO_DIR", tmp_path)
    monkeypatch.setattr(pairings, "pair_library", lambda *a, **k: paired.append(True) or True)
    assert tags.tag_command(limit, settings=llm.Settings()) == 0
    assert paired == ([True] if limit is None else [])


def test_lines_keep_every_word() -> None:
    long = [lyrics.Word(start=i * 0.5, end=i * 0.5 + 0.45, text="la", confidence=1) for i in range(30)]
    lines = tags.lines_of(long)
    assert sum(len(x.text.split()) for x in lines) == 30
    assert all(x.end - x.start <= tags.MAX_LINE_S for x in lines)
