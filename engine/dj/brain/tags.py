"""`python -m dj tag-lyrics`: an LLM reads each song's cached words (never audio) into <cache>/<id>/tags.json.

Only numbered lines of words and their times go out, one song to a request. The model answers with line
numbers, so every time and every quoted text in tags.json comes from our own word timings, not from it.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from dj.analysis import lyrics
from dj.analysis.cache import read_model, track_lock, write_model
from dj.brain.gemini import Gemini
from dj.brain.library import Library
from dj.brain.llm import (
    PASS1_MODELS,
    BadAnswer,
    Client,
    LLMError,
    LLMStop,
    ModelStop,
    Reply,
    Settings,
    load_settings,
)
from dj.brain.text import fold
from dj.config import REPO_DIR, Config, load_config
from dj.contracts import Track

TAGS_VERSION = 3  # older files are tagged again
MIN_WORDS = 10
LINE_GAP_S = 0.30
MAX_LINE_S = 6.0
MAX_QUOTE_LINES = 2
MAX_QUOTE_S = 8.0
MIN_QUOTES = 5  # fewer and the model is asked once more
MAX_FAILURES = 3  # requests in a row: the server or the network is down
IN_FLIGHT = 3  # per Gemini model

SYSTEM = """You tag rap lyrics for a club DJ. You get one song as numbered lines (number, start-end in \
seconds, words) transcribed by a speech model, so some words are wrong: never quote a line that reads like \
nonsense. Answer with one JSON object and nothing else:
{"themes": ["..."], "mood": ["..."], "energy_words": ["..."],
 "quotable": [{"from": 3, "to": 4}], "question_lines": [{"from": 9, "to": 9}],
 "answer_lines": [{"from": 10, "to": 10}]}
from and to are line numbers, both included. Every entry is short: 1 or 2 lines, at most 8 seconds from the \
start of its first line to the end of its last, never a whole passage. themes: 2 to 6. mood: 1 to 4.
energy_words: single words from the lyrics that hit hard. quotable: 5 to 10 lines a DJ could drop on their
own. question_lines: ask or call out something another song could answer. answer_lines: would answer a
question or call. Use [] when there is nothing."""

SHORT = (
    f"\n\nGive at least {MIN_QUOTES} quotable entries, "
    f"each at most {MAX_QUOTE_LINES} lines and {MAX_QUOTE_S:.0f} seconds."
)


class Quote(BaseModel):
    start: float
    end: float
    text: str


class Tags(BaseModel):
    version: int
    track_id: str
    tagged_by: str
    themes: list[str]
    mood: list[str]
    energy_words: list[str]
    quotable: list[Quote]
    title_lines: list[Quote]
    question_lines: list[Quote]
    answer_lines: list[Quote]


@dataclass(frozen=True)
class Tagger:
    """One model, and how many requests it may have in flight."""

    model: str
    chat: Callable[[str, str], Reply]
    threads: int = 1


@dataclass(frozen=True)
class Summary:
    tagged: int
    skipped: int  # already tagged
    wordless: int  # no cached words
    failed: int
    left: int  # untagged songs with words, beyond --limit or after a stop
    tokens: int
    stopped: bool = False  # balance, key, limits or a dead server left songs untried
    resume: str = ""  # when a daily budget comes back, if that is what stopped it


def path_of(config: Config, track_id: str) -> Path:
    return config.track_cache(track_id) / "tags.json"


def load_tags(config: Config, track_id: str) -> Tags | None:
    found = read_model(path_of(config, track_id), Tags)
    return found if found and found.version == TAGS_VERSION else None


def name_of(track: Track) -> str:
    return f"{track.artist} - {track.title}" if track.artist else track.title


def lines_of(words: list[lyrics.Word]) -> list[Quote]:
    """Every word, grouped at pauses and sentence ends. Unlike Lyrics.lines, none are left out."""
    groups: list[list[lyrics.Word]] = []
    for word in sorted(words, key=lambda w: w.start):
        if groups:
            last = groups[-1][-1]
            gap = word.start - last.end
            sentence = gap >= 0.1 and last.text.rstrip()[-1:] in ".?!"
            if gap < LINE_GAP_S and not sentence and word.end - groups[-1][0].start <= MAX_LINE_S:
                groups[-1].append(word)
                continue
        groups.append([word])
    return [
        Quote(start=g[0].start, end=max(w.end for w in g), text=" ".join(w.text.strip() for w in g))
        for g in groups
    ]


def prompt(lines: list[Quote]) -> str:
    return "\n".join(f"{i} {x.start:.2f}-{x.end:.2f} {x.text}" for i, x in enumerate(lines, 1))


def _plain(text: str) -> str:
    return f" {' '.join(w for w in map(fold, text.split()) if w)} "


def title_lines(title: str, lines: list[Quote]) -> list[Quote]:
    """Where the song's title is said. Matched here: the model is not told the title."""
    short = _plain(re.split(r"[(\[]|\b(?:feat|ft)\b\.?", title, flags=re.I)[0])
    if len(short.strip()) < 3:
        return []
    return [x for x in lines if short in _plain(x.text)][:6]


def _words(value: Any, most: int) -> list[str]:
    if not isinstance(value, list):
        return []
    found = (" ".join(x.split())[:40] for x in value if isinstance(x, str))
    return list(dict.fromkeys(x for x in found if x))[:most]


def _quotes(value: Any, lines: list[Quote], most: int) -> list[Quote]:
    """Line numbers into times and text. Anything that isn't a real, short stretch of lines is dropped."""
    found: dict[float, Quote] = {}
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        first = item.get("from")
        last = item.get("to", first)
        if type(first) is not int or type(last) is not int or not 1 <= first <= last <= len(lines):
            continue
        part = lines[first - 1 : last]
        start, end = part[0].start, part[-1].end
        if len(part) > MAX_QUOTE_LINES or not 0 < end - start <= MAX_QUOTE_S:
            continue
        found.setdefault(start, Quote(start=start, end=end, text=" ".join(x.text for x in part)))
    return list(found.values())[:most]


def parse(text: str, track: Track, lines: list[Quote], model: str) -> Tags:
    """Check the model's answer. Impossible lines are dropped."""
    try:
        data = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError as error:
        raise BadAnswer("The answer was not JSON.") from error
    tags = Tags(
        version=TAGS_VERSION,
        track_id=track.id,
        tagged_by=model,
        themes=_words(data.get("themes"), 6),
        mood=_words(data.get("mood"), 4),
        energy_words=_words(data.get("energy_words"), 12),
        quotable=_quotes(data.get("quotable"), lines, 10),
        title_lines=title_lines(track.title, lines),
        question_lines=_quotes(data.get("question_lines"), lines, 8),
        answer_lines=_quotes(data.get("answer_lines"), lines, 8),
    )
    if not tags.themes:
        raise BadAnswer("The answer had no usable themes.")
    return tags


def tag_library(
    config: Config,
    taggers: list[Tagger],
    *,
    limit: int | None = None,
    log: Path,
    show: Callable[[str], None] = print,
) -> Summary:
    """Tag untagged songs, at most `limit` of them, sharing them between the taggers as each gets free.

    A tagger that hits its limit hands its song back for the others. Every song is saved as it is tagged.
    """
    todo: list[tuple[Track, list[Quote]]] = []
    skipped = wordless = 0
    for track in Library(config.db_path).tracks():
        if load_tags(config, track.id):
            skipped += 1
            continue
        words = lyrics.load(track.id)
        if words is None or len(words.words) < MIN_WORDS:
            wordless += 1
        else:
            todo.append((track, lines_of(words.words)))

    wanted = todo if limit is None else todo[: max(0, limit)]
    queue = deque(wanted)
    changed = threading.Condition()  # guards everything below, the log and the screen
    tagged = failed = tokens = in_flight = 0
    stop_all = False
    resume = ""
    gone: set[str] = set()  # models that are done for this run
    in_a_row = {t.model: 0 for t in taggers}
    started: set[str] = set()  # models that have had a song

    def note(track: Track, line: str) -> None:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as file:
            now = datetime.now().isoformat(timespec="seconds")
            file.write(f"{now} {track.id} {name_of(track)}: {line}\n")

    def tag_one(tagger: Tagger, track: Track, lines: list[Quote]) -> None:
        nonlocal tagged, tokens
        best: Tags | None = None
        asked, spent = prompt(lines), 0
        for attempt in (1, 2):
            try:
                reply = tagger.chat(SYSTEM, asked)
                spent += reply.tokens
                with changed:
                    tokens += reply.tokens
                found = parse(reply.text, track, lines, tagger.model)
            except LLMError as error:
                if best:  # the second ask was only for more quotes
                    break
                if attempt == 2 or not isinstance(error, BadAnswer):
                    raise
                continue
            if best is None or len(found.quotable) > len(best.quotable):
                best = found
            if len(best.quotable) >= MIN_QUOTES:
                break
            asked = prompt(lines) + SHORT
        assert best
        tags = best
        write_model(path_of(config, track.id), tags)
        line = (
            f"model={tagger.model}; themes={', '.join(tags.themes)}; mood={', '.join(tags.mood)}; "
            f"quotable={len(tags.quotable)}; tokens={spent}"
        )
        with changed:
            tagged += 1
            in_a_row[tagger.model] = 0
            note(track, line)
            if len(wanted) <= 5:  # a trial run: the user reads these before paying for the rest
                first = tags.quotable[0].text if tags.quotable else "(none)"
                show(f"{name_of(track)}: {line}\n  first quote: {first}\n  {path_of(config, track.id)}")

    def kept_back(model: str) -> bool:
        """The last songs wait for the models that have had none, so that each one gets work."""
        waiting = {t.model for t in taggers} - started - gone
        return model in started and len(queue) <= len(waiting)

    def work(tagger: Tagger) -> None:
        nonlocal failed, in_flight, resume, stop_all
        model = tagger.model
        while True:
            with changed:
                # A song in flight elsewhere may yet be handed back.
                while not stop_all and model not in gone:
                    if not (kept_back(model) if queue else in_flight):
                        break
                    changed.wait()
                if stop_all or model in gone or not queue:
                    return
                track, lines = queue.popleft()
                in_flight += 1
                started.add(model)
                changed.notify_all()
            hand_back = False
            try:
                tag_one(tagger, track, lines)
            except LLMStop as error:
                hand_back = True
                with changed:
                    note(track, f"stopped ({model}): {error}")
                    one = isinstance(error, ModelStop)
                    if (model not in gone) if one else not stop_all:
                        show(f"{model}: {error}")
                    if isinstance(error, ModelStop):
                        resume = resume or error.resume
                        gone.add(model)
                    else:
                        stop_all = True
            except Exception as error:  # a worker must not die holding a song
                said = str(error) if isinstance(error, LLMError) else type(error).__name__
                with changed:
                    failed += 1
                    note(track, f"failed ({model}): {said}")
                    if not isinstance(error, BadAnswer):
                        in_a_row[model] += 1
                        if in_a_row[model] == MAX_FAILURES:
                            gone.add(model)
                            show(f"{model}: stopped after {MAX_FAILURES} failures in a row: {said}")
            finally:
                with changed:
                    if hand_back:
                        queue.appendleft((track, lines))
                    in_flight -= 1
                    changed.notify_all()

    threads = [
        threading.Thread(target=work, args=(t,), daemon=True) for t in taggers for _ in range(t.threads)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive():  # in slices, so Ctrl+C gets through
            thread.join(0.2)
    return Summary(
        tagged,
        skipped,
        wordless,
        failed,
        len(todo) - tagged,
        tokens,
        stop_all or bool(queue),
        resume if queue else "",
    )


@contextmanager
def llm_run(config: Config) -> Iterator[Path]:
    """One LLM command at a time, with a library to read. Yields the logs folder."""
    logs = REPO_DIR / "logs"
    if not config.db_path.is_file():
        raise LLMStop(f"No library database at {config.db_path}: scan a library first.")
    try:
        with track_lock(config.data_dir / "llm_lock", timeout=0):  # the count is shared
            yield logs
    except TimeoutError:
        raise LLMStop("Another tag-lyrics or pair-lyrics run is going.") from None


def tag_command(limit: int | None = None, *, settings: Settings | None = None) -> int:
    from dj.brain.pairings import pair_library  # pairings builds on this module

    config = load_config()
    try:
        settings = settings or load_settings()
        kimi = settings.backend == "kimi"
        client = None if kimi else Gemini(settings, config.data_dir, REPO_DIR / "logs")
        old = Client(settings, REPO_DIR / "logs" / "llm_usage.log") if kimi else None
        with llm_run(config) as logs:
            if client:
                taggers = [Tagger(m, partial(client.chat, m), IN_FLIGHT) for m in PASS1_MODELS]
            else:
                assert old
                model = old.model(settings.tag_llm)
                taggers = [Tagger(model, partial(old.chat, model))]
            print(f"Models: {', '.join(t.model for t in taggers)}")
            done = tag_library(config, taggers, limit=limit, log=logs / "tag_lyrics.log")
            print(
                f"Tagged {done.tagged}, failed {done.failed}, already tagged {done.skipped}, no words "
                f"{done.wordless}, still to do {done.left}. Tokens: {done.tokens} this run. "
                f"Details: {logs / 'tag_lyrics.log'}"
            )
            paired = True
            if done.stopped:
                when = f" It can resume after {done.resume}." if done.resume else ""
                print(f"Stopped with {done.left} songs left; finished songs are saved.{when}")
            elif limit is None and client:
                paired = pair_library(config, client, log=logs / "pair_lyrics.log")
            elif limit is None:
                print("Pairing needs Gemini: run pair-lyrics.")
    except LLMError as error:
        print(error, file=sys.stderr)
        return 1
    return 0 if paired and not done.failed and not done.stopped else 1
