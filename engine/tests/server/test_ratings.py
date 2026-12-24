"""Thumbs and favourites over the control API: the window, the answers, and nothing for phones."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from dj.brain import ratings
from dj.contracts import EngineEvent, MixRecipe, TransitionEvent
from dj.server import create_app
from dj.server.lan import create_lan_app
from dj.server.ratings import register

GOOD = {"Authorization": "Bearer t"}


@pytest.fixture
def served(engine):
    app = create_app(engine, "t")
    desk = getattr(app.state, "ratings", None) or register(app, engine, app.state.mutations.track)
    return TestClient(app, headers=GOOD), desk


def mix_of(track_factory, old: int = 1, new: int = 2, out_s: float = 61.0) -> ratings.LiveMix:
    """A mix that was played from a recipe, so rating it renders nothing."""
    a, b = track_factory(old), track_factory(new)
    settings = {
        "mix": {
            "out_s": out_s, "out_bpm": 100.0, "in_s": 19.5, "in_bpm": 95.0, "leaves_s": out_s,
            "stems_from": [], "stems_to": [],
        },
        "move": {}, "clips": [],
    }  # fmt: skip
    recipe = MixRecipe(
        id=f"{old}-{new}-{out_s}", from_id=a.id, to_id=b.id, transition="echo_out", tier="clean",
        out_at_s=out_s, in_at_s=19.5, lands_at_s=40, bars=1, stretch_ratio=1, seed=1, settings=settings,
        clips=[], versions={}, checks=[], score=0.5, reason="", audio_hash="0" * 32,
        created_at="2026-12-23T00:00:00+00:00",
    )  # fmt: skip
    return ratings.LiveMix("echo_out", None, False, "", 19.5, a, b, "0" * 32, recipe)


def start(engine, mix, phase="start"):
    engine.emit(
        EngineEvent(
            root=TransitionEvent(
                type="transition",
                phase=phase,
                name=mix.transition,
                tier="clean",
                from_id=mix.old.id,
                to_id=mix.new.id,
                bars=1,
                starts_at_ms=0,
            )  # fmt: skip
        )
    )


def thumb(client, rating, mix=None):
    mix = mix or client.get("/ratings").json()["mix"]
    return client.post("/ratings", json={"mix": mix, "rating": rating})


def test_rating_lasts_from_the_start_of_a_mix_to_the_start_of_the_next(engine, served, track_factory):
    client, desk = served
    assert client.get("/ratings").json()["mix"] is None
    first, second = mix_of(track_factory), mix_of(track_factory, 2, 3)
    engine.on_mix(first)
    assert client.get("/ratings").json()["mix"] is None  # handed over, not started
    start(engine, first)
    engine.on_mix(second)  # the next one is lined up: the first can still be rated
    start(engine, first, "end")
    state = client.get("/ratings").json()
    assert (state["from_title"], state["to_title"], state["rating"]) == ("Song 1", "Song 2", None)
    token = state["mix"]
    assert thumb(client, "up").json()["saved"] is True
    start(engine, second)
    late = thumb(client, "down", token)
    assert late.status_code == 409
    assert client.get("/ratings").json()["rating"] is None
    assert not ratings.Thumbs.load(desk.config().db_path).blocks(first.recipe)


def test_up_down_and_undo(engine, served, track_factory):
    client, desk = served
    mix = mix_of(track_factory)
    engine.on_mix(mix)
    start(engine, mix)
    path = desk.config().db_path

    up = thumb(client, "up").json()
    assert (up["rating"], up["saved"], up["message"]) == ("up", True, "Saved to favourites.")
    assert thumb(client, "up").json() == up  # a second tap changes nothing
    [favourite] = client.get("/favourites").json()
    assert favourite["recipe"]["id"] == mix.recipe.id

    down = thumb(client, "down").json()
    assert (down["rating"], down["saved"]) == ("down", False)
    assert ratings.Thumbs.load(path).blocks(mix.recipe)
    assert client.get("/favourites").json() == []  # the thumb that saved it was taken back

    undone = thumb(client, "undo").json()
    assert (undone["rating"], undone["message"]) == (None, "Rating removed.")
    assert ratings.Thumbs.load(path).ratings() == []


@pytest.mark.parametrize("then", ["down", "undo"])
def test_a_renamed_favourite_survives_a_change_of_mind(engine, served, track_factory, then):
    client, _ = served
    mix = mix_of(track_factory)
    engine.on_mix(mix)
    start(engine, mix)
    thumb(client, "up")
    key = client.get("/favourites").json()[0]["id"]
    client.post(f"/favourites/{key}/rename", json={"name": "Closer"})
    state = thumb(client, then).json()
    assert state["message"].endswith("Your renamed favourite is kept.")
    assert [f["name"] for f in client.get("/favourites").json()] == ["Closer"]
    assert thumb(client, "up").json()["message"] == "Already in favourites."
    assert len(client.get("/favourites").json()) == 1


def test_a_change_of_mind_that_fails_keeps_the_old_thumb(engine, served, track_factory, monkeypatch):
    client, desk = served
    mix = mix_of(track_factory)
    engine.on_mix(mix)
    start(engine, mix)
    thumb(client, "down")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ratings, "_save", fail)
    assert thumb(client, "up").status_code == 500
    assert ratings.Thumbs.load(desk.config().db_path).blocks(mix.recipe)
    assert client.get("/ratings").json()["rating"] == "down"


def test_the_answer_to_a_thumb_stays_with_its_own_mix(engine, served, track_factory, monkeypatch):
    client, _ = served
    first, second = mix_of(track_factory), mix_of(track_factory, 2, 3)
    engine.on_mix(first)
    start(engine, first)
    token = client.get("/ratings").json()["mix"]
    change = ratings.change_thumb

    def slow(*args):
        engine.on_mix(second)
        start(engine, second)  # the next mix starts during the save
        return change(*args)

    monkeypatch.setattr(ratings, "change_thumb", slow)
    answer = thumb(client, "down", token).json()
    assert (answer["mix"], answer["from_title"]) == (token, "Song 1")
    assert answer["message"] == "This mix won't play again."
    now = client.get("/ratings").json()
    assert (now["from_title"], now["message"], now["rating"]) == ("Song 2", "", None)


def test_undo_keeps_a_favourite_that_was_there_before(engine, served, track_factory):
    client, _ = served
    for again in (False, True):
        mix = mix_of(track_factory)
        engine.on_mix(mix)
        start(engine, mix)
        state = thumb(client, "up").json()
        assert state["message"] == ("Already in favourites." if again else "Saved to favourites.")
    thumb(client, "undo")
    assert len(client.get("/favourites").json()) == 1


def test_a_mix_that_cannot_be_rebuilt_is_liked_but_not_called_saved(engine, served, track_factory,
                                                                     monkeypatch):  # fmt: skip
    client, desk = served
    mix = replace(mix_of(track_factory), recipe=None)
    spot = ratings.recipe_spot(mix_of(track_factory).recipe)
    monkeypatch.setattr(ratings.LiveMix, "spot", lambda self: spot)
    monkeypatch.setattr(ratings, "rebuild", lambda config, live: None)
    engine.on_mix(mix)
    start(engine, mix)
    state = thumb(client, "up").json()
    assert (state["rating"], state["saved"]) == ("up", False)
    assert "can't be saved" in state["message"]
    assert client.get("/favourites").json() == []
    assert [r.up for r in ratings.Thumbs.load(desk.config().db_path).ratings()] == [True]


def test_a_mix_nobody_handed_over_cannot_be_rated(engine, served, track_factory):
    client, _ = served
    mix = mix_of(track_factory)
    start(engine, mix)
    state = client.get("/ratings").json()
    assert (state["mix"], state["message"]) == (None, "This mix can't be rated.")
    assert thumb(client, "down", "x").status_code == 409


def test_rename_delete_and_their_errors(engine, served, track_factory):
    client, _ = served
    mix = mix_of(track_factory)
    engine.on_mix(mix)
    start(engine, mix)
    thumb(client, "up")
    key = client.get("/favourites").json()[0]["id"]
    assert client.post(f"/favourites/{key}/rename", json={"name": "Closer"}).status_code == 200
    assert client.get("/favourites").json()[0]["name"] == "Closer"
    assert client.post(f"/favourites/{key}/rename", json={"name": " "}).status_code == 422
    assert client.post("/favourites/nope/rename", json={"name": "x"}).status_code == 404
    refused = client.get(f"/favourites/{key}/audio")  # these songs have no files
    assert refused.status_code == 409
    assert "missing" in refused.json()["detail"]
    assert client.post(f"/favourites/{key}/delete").status_code == 200
    assert client.post(f"/favourites/{key}/delete").status_code == 404
    assert client.get(f"/favourites/{key}/audio").status_code == 404


def test_every_route_needs_the_token_and_phones_get_none(engine, served):
    client, _ = served
    stranger = TestClient(client.app)
    routes = [("get", "/ratings"), ("post", "/ratings"), ("get", "/favourites"),
              ("post", "/favourites/x/rename"), ("post", "/favourites/x/delete"),
              ("get", "/favourites/x/audio")]  # fmt: skip
    for method, path in routes:
        assert stranger.request(method, path, json={}).status_code == 401
    phone = create_lan_app(engine, client.app.state.desk, lambda: None, mutations=client.app.state.mutations)
    open_to_phones = TestClient(phone)
    paths = open_to_phones.app.openapi()["paths"]
    assert paths and not any("rating" in path or "favourite" in path for path in paths)
    assert open_to_phones.get("/favourites", headers=GOOD).status_code == 404
