"""`python -m dj pair-lyrics`: pass 2. The larger model gets every song's pass-1 tags and names the best
lyric pairings across songs, into pairings.json in the data folder. Nothing uses them yet.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from dj.analysis.cache import read_model, write_model
from dj.brain.gemini import Gemini
from dj.brain.library import Library
from dj.brain.llm import PAIR_MODEL, BadAnswer, LLMError, ModelStop, Settings, load_settings
from dj.brain.tags import Quote, Tags, llm_run, load_tags, name_of
from dj.config import REPO_DIR, Config, load_config
from dj.contracts import Track

PAIRINGS_VERSION = 1
BATCH_SHARE = 0.6  # of TPM
MAX_REQUESTS = 5
MAX_PER_BATCH = 40
KINDS = ("question_answer", "callback", "wordplay")

SYSTEM = f"""You find lyric connections between rap songs for a club DJ. You get one song per line as JSON: \
id, name, themes, mood, energy words, and lines as [start, end, what it is, words]. The words were \
transcribed by a speech model, so some are wrong. Pick the best pairings of a line in one song with a line \
in a different song, where the second follows the first: a question and its answer, a callback, or wordplay. \
Answer with one JSON object and nothing else:
{{"pairings": [{{"first": {{"song": "id", "start": 1.0, "end": 2.0}},
 "second": {{"song": "id", "start": 3.0, "end": 4.0}},
 "kind": "question_answer", "reason": "one line"}}]}}
kind is one of {", ".join(KINDS)}. Copy ids, starts and ends exactly. At most {MAX_PER_BATCH}, best first; \
only pairings a crowd would catch. Use [] when there is none."""


class Side(BaseModel):
    track_id: str
    start: float
    end: float
    text: str


class Pairing(BaseModel):
    first: Side
    second: Side
    kind: str
    reason: str
    batch: str  # which request found it, so a re-run can keep it


class Pairings(BaseModel):
    version: int
    made_by: str
    batches: list[str]
    pairings: list[Pairing]


def path_of(config: Config) -> Path:
    return config.data_dir / "pairings.json"


def _lines(tags: Tags) -> dict[tuple[float, float], tuple[str, Quote]]:
    found: dict[tuple[float, float], tuple[str, Quote]] = {}
    for kind, quotes in (
        ("question", tags.question_lines),
        ("answer", tags.answer_lines),
        ("title", tags.title_lines),
        ("quotable", tags.quotable),
    ):
        for q in quotes:
            found.setdefault((round(q.start, 2), round(q.end, 2)), (kind, q))
    return found


def _song(track: Track, tags: Tags) -> str:
    lines = [[a, b, kind, q.text] for (a, b), (kind, q) in sorted(_lines(tags).items())]
    return json.dumps(
        {"id": track.id, "name": name_of(track), "themes": tags.themes, "mood": tags.mood,
         "energy_words": tags.energy_words, "lines": lines},
        ensure_ascii=False, separators=(",", ":"),
    )  # fmt: skip


def batches_of(blocks: list[str], most: int) -> list[list[int]]:
    """Positions of `blocks`, in order, in groups of at most `most` characters."""
    out: list[list[int]] = []
    size = 0
    for i, block in enumerate(blocks):
        if not out or size + len(block) + 1 > most:
            out.append([])
            size = 0
        out[-1].append(i)
        size += len(block) + 1
    return out


def _side(value: Any, songs: dict[str, Tags]) -> Side | None:
    """A real line of a real song, with our own times and words."""
    if not isinstance(value, dict):
        return None
    tags = songs.get(str(value.get("song")))
    start, end = value.get("start"), value.get("end")
    if tags is None or not isinstance(start, int | float) or not isinstance(end, int | float):
        return None
    for (a, b), (_, q) in _lines(tags).items():
        if abs(a - start) < 0.05 and abs(b - end) < 0.05:
            return Side(track_id=tags.track_id, start=q.start, end=q.end, text=q.text)
    return None


def parse(text: str, songs: dict[str, Tags], batch: str) -> list[Pairing]:
    """Unknown ids, made-up times and a song paired with itself are dropped."""
    try:
        listed = json.loads(text[text.index("{") : text.rindex("}") + 1])["pairings"]
        if not isinstance(listed, list):
            raise ValueError("not a list")
    except (ValueError, KeyError, TypeError) as error:
        raise BadAnswer("The answer was not a JSON list of pairings.") from error
    found: dict[tuple[str, float, str, float], Pairing] = {}
    for item in listed:
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            continue
        first, second = _side(item.get("first"), songs), _side(item.get("second"), songs)
        reason = " ".join(str(item.get("reason") or "").split())[:160]
        if first and second and reason and first.track_id != second.track_id:
            key = (first.track_id, first.start, second.track_id, second.start)
            found.setdefault(
                key, Pairing(first=first, second=second, kind=item["kind"], reason=reason, batch=batch)
            )
    if listed and not found:
        raise BadAnswer("None of the listed pairings uses real lines of two songs.")
    return list(found.values())[:MAX_PER_BATCH]


def pair_library(config: Config, client: Gemini, *, log: Path, show: Callable[[str], None] = print) -> bool:
    """Pair every tagged song. Saved after each request; a batch already done is not sent again."""
    songs: dict[str, Tags] = {}
    blocks: list[str] = []
    for track in Library(config.db_path).tracks():
        tags = load_tags(config, track.id)
        if tags:
            songs[track.id] = tags
            blocks.append(_song(track, tags))
    if len(songs) < 2:
        show("Pairing needs at least 2 tagged songs.")
        return True
    most = int(client.limiters[PAIR_MODEL].tokens / 0.8 * BATCH_SHARE) * 3 - len(SYSTEM)
    groups = batches_of(blocks, most)
    if len(groups) > MAX_REQUESTS:
        show(f"Too many songs for {MAX_REQUESTS} requests: only the first {MAX_REQUESTS} batches are paired.")
    ids = list(songs)
    work = []  # (key, text, track ids)
    for group in groups[:MAX_REQUESTS]:
        text = "\n".join(blocks[i] for i in group)
        work.append((hashlib.sha1(text.encode()).hexdigest()[:16], text, [ids[i] for i in group]))

    old = read_model(path_of(config), Pairings)
    keys = {key for key, _, _ in work}
    done: list[str] = []
    pairings: list[Pairing] = []
    if old and old.version == PAIRINGS_VERSION:
        pairings = [p for p in old.pairings if p.batch in keys]
        found_in = {p.batch for p in pairings}  # a batch with none is asked again
        done = [k for k in old.batches if k in found_in]

    def note(line: str) -> None:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as file:
            file.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")

    requests = empty = 0
    for key, text, members in work:
        if key in done:
            continue
        try:
            for attempt in (1, 2):
                if requests == MAX_REQUESTS:
                    raise LLMError(f"Used all {MAX_REQUESTS} requests for this run.")
                requests += 1
                try:
                    reply = client.chat(PAIR_MODEL, SYSTEM, text)
                    found = parse(reply.text, {i: songs[i] for i in members}, key)
                    break
                except BadAnswer:
                    if attempt == 2:
                        raise
        except LLMError as error:
            left = sum(len(m) for k, _, m in work if k not in done)
            note(f"stopped: {error}")
            show(f"Pairing stopped with {left} songs left: {error}")
            if not (isinstance(error, ModelStop) and error.resume):
                show("Run pair-lyrics again to finish.")
            return False
        if not found:
            empty += 1
            note(f"batch {key}: {len(members)} songs, no pairings, {reply.tokens} tokens")
            continue
        done.append(key)
        pairings += found
        write_model(
            path_of(config),
            Pairings(version=PAIRINGS_VERSION, made_by=PAIR_MODEL, batches=done, pairings=pairings),
        )
        note(f"batch {key}: {len(members)} songs, {len(found)} pairings, {reply.tokens} tokens")
    if empty:
        show(f"{empty} batches gave no pairings; run pair-lyrics again to ask again.")
    show(f"Pairings: {len(pairings)} across {len(songs)} songs, {requests} requests: {path_of(config)}")
    return True


def pair_command(*, settings: Settings | None = None) -> int:
    config = load_config()
    try:
        client = Gemini(settings or load_settings(backend="gemini"), config.data_dir, REPO_DIR / "logs")
        with llm_run(config) as logs:
            return 0 if pair_library(config, client, log=logs / "pair_lyrics.log") else 1
    except LLMError as error:
        print(error, file=sys.stderr)
        return 1
