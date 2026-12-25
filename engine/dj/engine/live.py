"""The live engine: a render thread, an events thread and a control thread around one ring buffer.

render   fills the ring 2 s ahead from the Mixer
events   60 Hz: telemetry, plus events whose frame is about to be heard. Only it calls subscribers
control  picks, loads and pre-renders the next transition long before it is due
"""

from __future__ import annotations

import heapq
import itertools
import logging
import queue
import random
import threading
import time
import weakref
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np

from dj import mixplan
from dj.analysis.voices import pin
from dj.brain import ratings
from dj.config import Config
from dj.contracts import (
    Analysis,
    AppState,
    BeatInfo,
    ChaosContext,
    DecisionEvent,
    DeckState,
    EngineEvent,
    ErrorEvent,
    FxEvent,
    MixRecipe,
    NextUpEvent,
    NowPlayingEvent,
    PlannedTransition,
    QueueEvent,
    QueueItem,
    TelemetryEvent,
    Track,
    TrackId,
    TransitionEvent,
    TransitionProgress,
    WildCandidate,
    WildDecision,
)
from dj.engine import lines, lyric_events, planner, points
from dj.engine.align import lock_drums
from dj.engine.dsp import SR
from dj.engine.grid import BAR
from dj.engine.mixdown import STRETCHED, Rendered, mixdown
from dj.engine.mixer import Blend, DeckView, Mixer, Solo, View, other
from dj.engine.output import (
    CALLBACKS,
    DEVICE_UNDERFLOWS,
    END,
    FOREVER,
    LOWEST,
    MISSING,
    PLAY,
    READ,
    UNDERRUNS,
    WRITE,
    NullOutput,
    Output,
    RingBuffer,
    WasapiOutput,
    pa_callback,
    raise_priority,
)
from dj.engine.telemetry import SIZE, Analyser
from dj.engine.tracks import (
    Art,
    ArtLookup,
    DefaultTracks,
    Song,
    StemStore,
    TrackLookup,
    cached_analysis,
    default_art,
    get_analysis,
    load_song,
    shifted,
)
from dj.engine.transitions import REGISTRY, RenderPlan, TransitionContext
from dj.engine.transitions.wild import rules

log = logging.getLogger("dj.engine")

Subscriber = Callable[[EngineEvent], None]
OutputKind = Literal["wasapi", "silent", "null"]

RENDER_BLOCK = 1024
BLOCKED_TRIES = 20
AHEAD_S = 2.0  # how far the ring is kept filled
PREFILL_S = 0.25  # needed before playback starts
TICK_S = 1 / 60
LEAD_S = 0.1  # timed events go out this much before their frame, so the app has them in time
PLAN_WAIT_S = 8.0  # how long the brain gets before the engine picks for itself
COUNT_S = 1.0  # between looks at the library size
FAILED_FOR_S = 60.0  # a song that wouldn't load is left alone this long
STREAK = 3  # this many failed loads in a row look like a lost drive, so the engine backs off
BACK_OFF_S = 5.0  # the first wait; it doubles up to BACK_OFF_MAX_S
BACK_OFF_MAX_S = 20.0
WILD_PREP_S = 12.0  # what a wild move gets from decision to timeline until one has been timed
# All that is left for a pair that raised twice while being lined up.
SAFE_MOVES = ("echo_out", "drop_on_1", "last_line")
WILD_TRIES = 3
PLANNED_PREP_S = 10.0  # a pre-planned mix gets at least this long from decision to timeline
SPOT_TRIES = 3  # rendered spots a clean move gets before the next one
HURRY_S = 3.0  # with this long to its exit, the least bad mix is taken and the search ends
BAR_TRIES = 6  # full bars inside a phrase tried before that
LAST_TRIES = 12  # spots tried for the last resort before the least bad one is used
STALL_S = 3.0  # a device that stops asking for audio for this long gets reopened


class Chaos(Protocol):
    """dj.brain.ChaosDial has this shape."""

    def decide(self, ctx: ChaosContext) -> WildDecision: ...


@dataclass(eq=False)
class _Item:
    track: Track
    source: Literal["auto", "request"] = "auto"
    votes: int = 0
    failed_at: float = 0.0  # last failed load, while the drive looks lost
    suspect: bool = False  # failed then, but other songs load again: the next failure is its own
    probe: bool = False  # loaded only to see whether the drive or the queued files are at fault


@dataclass(eq=False)
class _Next:
    """A transition that is rendered and waiting on the timeline."""

    blend: Blend
    item: _Item
    after: Solo
    planned: PlannedTransition
    forced: bool  # answers a Go crazy
    art: Art
    clean: _Next | None = None  # the mix a trick took the place of, for when the dial goes to 0


@dataclass(frozen=True)
class _Planned:
    """A pre-planned mix that could go on the timeline now. Nothing is rendered yet."""

    recipe: MixRecipe
    choice: planner.Choice
    weak: bool  # the old voice stops on a line end that is only likely


def _lands_s(on_air: Solo, waiting: _Next) -> float:
    """Where in the song on air the mix that is ready takes over."""
    return (on_air.source + waiting.blend.at + waiting.blend.made.land - on_air.at) / SR


def _entered_at(made: Rendered, ctx: TransitionContext) -> float:
    """Song time where the new song comes in for good, read from what was rendered.

    A move may drop in many bars after the cue. The end is known exactly, and up to there the song has run
    beat for beat with the plan since it came in.
    """
    whole = [c.at for c in made.plan.clips if c.deck == "b" and c.source == "mix" and not c.fn]
    beats = made.plan.tail_end - min(whole + [made.plan.land])
    return max(0.0, made.b_to / SR - beats * ctx.in_.fold * 60 / ctx.in_.bpm)


class Engine:
    def __init__(
        self,
        config: Config,
        *,
        tracks: TrackLookup | None = None,
        art: ArtLookup = default_art,
        chaos: Chaos | None = None,
        output: OutputKind = "wasapi",
        seed: int | None = None,
    ) -> None:
        self.config = config
        self._tracks_given = tracks
        self._art = art
        self._chaos = chaos
        self._kind: OutputKind = output
        self._random = random.Random(seed)
        self._epoch = time.perf_counter()

        self.ring = RingBuffer()
        self.mixer = Mixer()
        self._output: Output = Output(self.ring)
        self._output_error = ""
        self._skew: float | None = None  # smoothed (time heard - frame / SR)
        self._stems = StemStore(config)

        self.on_mix: Callable[[ratings.LiveMix], None] | None = None
        self._thumbs = ratings.Thumbs([], [])
        self._carried = 0
        self._subscribers: list[Subscriber] = []
        self._outbox: queue.SimpleQueue[Any] = queue.SimpleQueue()  # events with no exact time
        self._timed: list[tuple[int, int, object, Callable[[], Any]]] = []  # heap: frame, order, owner, make
        self._order = itertools.count()

        # Guards everything below and _timed. Never held while loading, rendering or calling out.
        self._state = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._queue: list[_Item] = []
        self._plan: PlannedTransition | None = None
        self._on_air: Solo | None = None
        self._on_air_since = 0.0
        self._entered_s = 0.0  # song time where the song on air came in
        self._next: _Next | None = None
        self._no_exit: Solo | None = None  # a song found to have no way out, so we don't keep trying
        self._dirty = False  # there may be a better next song than _next
        self._redo = False  # _next must be rendered again even if the song stays the same
        self._redoing = False  # a request already picked up by the control thread
        self.skips = 0  # presses that asked to leave a song, ever
        self._skip = False  # leave soon. Holds for every render until the next song takes over
        self._held = False  # the pause stopped a trick from being prepared
        self._relook = False  # look for a trick again, but leave the mix that is ready where it is
        self._force_wild = False  # the same, until a transition made for it takes over
        self._locked = False
        self._level = 0
        self._playing = False
        self._played: list[str] = []
        self._moves: list[str] = []
        self._since_wild = 0
        self._songs: dict[str, Song] = {}
        self._words: dict[str, lyric_events.SongWords | None] = {}  # for lyric_word events
        self._sung: weakref.WeakKeyDictionary[Blend, list[lyric_events.Piece]] = weakref.WeakKeyDictionary()
        self._overrides: dict[str, Analysis] = {}
        self._broken: set[tuple[str, str, str]] = set()  # (move, old song, new song) that wouldn't render
        self._unfit: set[str] = set()  # planned mixes that can't be played again as they were
        self._failed: dict[str, float] = {}  # song that wouldn't load: when it may be tried again
        self._streak = 0  # failed loads in a row
        self._load_after = 0.0
        self._probed = False  # the last failed load was a probe, so a queued song is next
        self._dropped: list[_Item] = []  # queued songs lost to a streak that may turn out to be a lost drive
        self._errors: dict[tuple[str, str], int] = {}  # (old song, new song): times lining them up raised
        self._library_count = 0
        self._count_due = 0.0
        self._count_error = ""
        self._sync_prep_s = 12.0  # measured as we go
        self._wild_prep_s = WILD_PREP_S
        self._calm: tuple[str, str] | None = None  # a pair whose wild move came too late: a clean one now

    # --- the public surface (CONTRACTS section 3) ---

    sample_rate = SR

    @property
    def output_latency_ms(self) -> float:
        return self._output.latency_s * 1000

    def engine_ms(self) -> float:
        """The clock behind every engine_ms, at_ms and starts_at_ms. Something stamped t is heard at
        t + output_latency_ms."""
        return (time.perf_counter() - self._epoch) * 1000

    @property
    def tracks(self) -> TrackLookup:
        if self._tracks_given is None:
            self._tracks_given = DefaultTracks(self.config)
        return self._tracks_given

    def start(self) -> None:
        if self._threads:
            return
        # Its own event per start: a thread that outlived stop() in a slow load must still see that stop.
        self._stop = stop = threading.Event()
        self._stems.active = True
        self._open_output(stop)
        for name, target in (("render", self._render), ("events", self._events), ("control", self._control)):
            thread = threading.Thread(target=target, args=(stop,), daemon=True, name=f"dj-{name}")
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self.ring.head[PLAY] = 0
        self._stop.set()
        self._wake.set()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(3)
        self._threads.clear()
        STRETCHED.clear()
        self._stems.active = False
        self._stems.keep()
        self._output.stop()
        self._output = Output(self.ring)

    def play(self) -> None:
        with self._state:
            self._playing = True
            self._load_after = 0.0
            if self._held:  # a trick was dropped or asked for during the pause
                self._held = False
                if self._level or self._force_wild:
                    if self._next is None:
                        self._dirty = self._redo = True
                    else:
                        self._relook = self._force_wild or self._next.blend.tier == "clean"
                elif self._on_air and self._next and self._next.blend.tier == "clean":
                    pair = self._on_air.song.id, self._next.item.track.id
                    self._relook = pair in self._thumbs.favourite_pairs()
        self._wake.set()

    def pause(self) -> None:
        with self._state:
            self._playing = False
            self.ring.head[PLAY] = 0  # the callback fades out over 5 ms and then holds its place

    def skip(self) -> None:
        """Leave at the next phrase start that doesn't cut a line."""
        with self._state:
            if not self._skip:
                self._skip = self._dirty = self._redo = True
                self.skips += 1
            self._load_after = 0.0  # somebody is asking, so try now
        self._wake.set()

    def lock(self, locked: bool) -> None:
        """Locked means stay on this song: it plays to its last phrase unless skipped."""
        with self._state:
            if locked != self._locked:
                self._locked, self._dirty, self._redo = locked, True, True
        self._wake.set()

    def queue(
        self,
        track_id: str,
        at: Literal["next", "end"],
        *,
        source: Literal["auto", "request"] = "auto",
        votes: int = 0,
    ) -> None:
        track = self.tracks.track(track_id)
        if track is None:
            raise LookupError(f"No track {track_id}")
        with self._state:
            self._failed.pop(track_id, None)
            self._load_after = 0.0
            item = _Item(track, source, votes)
            if at == "next":
                self._queue.insert(0, item)
                self._dirty = True
            elif source == "request":
                if any(i.track.id == track_id for i in self._queue):
                    return  # it is coming up already
                self._queue.append(item)
                self._rank_requests()
            else:  # the listener's own songs come before what phones ask for
                places = (n for n, i in enumerate(self._queue) if i.source == "request")
                first = next(places, len(self._queue))
                self._queue.insert(first, item)
                self._dirty = self._dirty or (first == 0 and len(self._queue) > 1)
            if at == "end":
                # A song the engine picked by itself gives way to one somebody asked for.
                self._dirty = self._dirty or (self._next is not None and self._next.item not in self._queue)
        self._send_queue()
        self._wake.set()

    def set_votes(self, track_id: str, votes: int) -> None:
        """New votes for a song a phone asked for."""
        with self._state:
            item = next((i for i in self._queue if i.track.id == track_id and i.source == "request"), None)
            if item is None:
                return
            item.votes = votes
            self._rank_requests()
        self._send_queue()
        self._wake.set()

    def _rank_requests(self) -> None:
        """Requests share the places they hold in the queue, most votes first. Call with _state held."""
        head = self._queue[0]
        ranked = iter(sorted((i for i in self._queue if i.source == "request"), key=lambda i: -i.votes))
        self._queue = [next(ranked) if i.source == "request" else i for i in self._queue]
        self._dirty = self._dirty or self._queue[0] is not head

    def asked_for(self) -> set[str]:
        """Queued songs, the one lined up and the one playing, with those set aside while a drive is lost."""
        with self._state:
            asked = {i.track.id for i in (*self._queue, *self._dropped)}
            asked |= {self._next.item.track.id} if self._next else set()
            return asked | ({self._on_air.song.id} if self._on_air else set())

    def unplayable(self) -> set[str]:
        """Songs that wouldn't load a moment ago."""
        return set(self._failing())

    def note(self, kind: str, reason: str) -> None:
        """Add a line to the app's log."""
        self._decide(kind, reason)

    def mixes_changed(self) -> None:
        """After mixplan.refresh(): what couldn't be replayed before may have been planned again."""
        self._unfit = set()

    def set_chaos(self, level: int) -> None:
        if not 0 <= level <= 3:
            raise ValueError("chaos goes from 0 to 3")
        with self._state:
            self._level = level
            trick = self._next
            if level == 0 and trick and trick.blend.tier != "clean" and not trick.forced:
                self._take_back(trick)
        self._wake.set()

    def _take_back(self, trick: _Next) -> None:
        """The dial went to 0 with a trick lined up: the clean mix it replaced goes back in, or a new one is
        made. Call with _state held."""
        clean = trick.clean
        after = None
        if clean and self._songs.get(clean.after.song.id) is clean.after.song:  # no new grid since
            after = self.mixer.install(clean.blend, trick.blend)
        if after is None and not self.mixer.withdraw(trick.blend):
            self._decide("chaos", f"Chaos is 0, but {trick.blend.name} has begun already.")
            return
        self._drop_events(trick)
        # A line-up that is under way was about the trick, so it has to look again.
        self._dirty = True
        if clean is None or after is None:
            self._next, self._redo = None, True
            self._decide("chaos", f"Chaos is 0: {trick.blend.name} is off, looking for a clean mix.")
            return
        self._next = replace(clean, item=trick.item, after=after)
        self._redo = self._redo or self._redoing
        self._decide("chaos", f"Chaos is 0: {clean.blend.name} plays instead of {trick.blend.name}.")
        self._schedule(self._next)

    def _drop_events(self, waiting: _Next) -> None:
        """Forget what a mix that won't play was going to send. Call with _state held."""
        self._timed = [entry for entry in self._timed if entry[2] is not waiting.blend]
        heapq.heapify(self._timed)

    def _too_wild(self, wild: bool, forced: bool) -> bool:
        """At 0 only Go crazy gets a trick, whoever chose it and whenever the dial was turned."""
        if wild and not forced and self._level == 0:
            self._decide("chaos", "Chaos is 0, so the clean mix stays.")
            return True
        return False

    def go_crazy(self) -> None:
        """Make the next transition a wild one."""
        with self._state:
            if self._wild_moves():
                self._force_wild = True
                if self._playing or self._next is None:
                    self._dirty = self._redo = True
                else:
                    self._held = True  # play() looks for a trick and leaves the mix that is ready alone
        self._post(FxEvent(type="fx", name="go_crazy", at_ms=self.engine_ms(), duration_ms=2000, params={}))
        if not self._wild_moves():
            self._decide("wild", "Go crazy: no wild moves are installed yet, so the next mix stays clean.")
        self._wake.set()

    def plan(self, transition: PlannedTransition) -> None:
        """The brain's choice for the next transition. Late or stale plans are logged and ignored."""
        with self._state:
            self._plan, self._dirty = transition, True
        self._wake.set()

    def nudge_grid(self, track_id: str, offset_s: float, downbeat_index: int) -> None:
        from dj import analysis as job_a

        if self.tracks.track(track_id) is None:
            raise LookupError(f"No track {track_id}")
        fix: Callable[[str, float, int], Analysis] | None = getattr(job_a, "set_grid_override", None)
        if fix is not None:
            fresh = fix(track_id, offset_s, downbeat_index)
        else:
            old = cached_analysis(self.config, track_id)
            if old is None:
                raise LookupError(f"Track {track_id} has not been analysed")
            fresh = shifted(old, offset_s, downbeat_index)
        with self._state:
            self._overrides[track_id] = fresh
            if track_id in self._songs:
                song = self._songs[track_id] = self._songs[track_id].with_analysis(fresh)
                self.mixer.replace_song(song)
                if self._on_air and self._on_air.song.id == track_id:
                    self._on_air = replace(self._on_air, song=song)
                if self._next and self._next.after.song.id == track_id:
                    self._next.after = replace(self._next.after, song=song)
                self._dirty = self._redo = True
        self._wake.set()

    def state(self) -> AppState:
        moment = time.perf_counter()
        now, frame = (moment - self._epoch) * 1000, self._frame_now(moment)
        segment = self.mixer.at(frame)
        view = segment.view(frame) if segment else None
        with self._state:
            return AppState(
                deck_a=self._deck_state(view, "a", now),
                deck_b=self._deck_state(view, "b", now),
                queue=self._queue_items(),
                chaos=self._level,
                locked=self._locked,
                playing=self._playing,
                library_count=self._library_count,
            )

    def subscribe(self, callback: Subscriber) -> Callable[[], None]:
        """Call back with every event, always from the events thread. Returns an unsubscribe function."""
        self._subscribers.append(callback)

        def leave() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return leave

    def stats(self) -> dict[str, float | str]:
        """Health numbers for the log and the 30-minute run."""
        head = self.ring.head
        return {
            "output": self._output.name,
            "underruns": int(head[UNDERRUNS]),
            "missing_frames": int(head[MISSING]),
            "device_underflows": int(head[DEVICE_UNDERFLOWS]),
            "callbacks": int(head[CALLBACKS]),
            "played_s": round(int(head[READ]) / SR, 2),
            "ahead_s": round(self.ring.ahead / SR, 3),
            "lowest_ahead_s": round(int(head[LOWEST]) / SR, 3),
        }

    # --- render thread ---

    def _render(self, stop: threading.Event) -> None:
        raise_priority()
        head = self.ring.head
        while not stop.is_set():
            if self.mixer.idle:
                head[END] = head[WRITE]
                time.sleep(0.005)
                continue
            if self.ring.ahead < AHEAD_S * SR:
                self.ring.write(self.mixer.render(RENDER_BLOCK))
            else:
                time.sleep(0.005)
            if self.ring.ahead < PREFILL_S * SR and head[END] != FOREVER:
                head[END] = head[WRITE]  # still filling up after a silence
                continue
            head[END] = FOREVER
            if self._playing and not head[PLAY]:
                with self._state:  # so a pause() in between isn't overruled
                    head[PLAY] = int(self._playing)

    # --- time ---

    def _update_skew(self) -> None:
        """Track the device clock without passing on the jitter of single callbacks."""
        frame, heard, moving = self.ring.anchor()
        if not moving or not heard:
            return
        skew = heard + self._output.clock_offset - frame / SR
        if self._skew is None or abs(skew - self._skew) > 0.03:
            self._skew = skew
        else:
            self._skew += 0.03 * (skew - self._skew)

    def _frame_now(self, moment: float | None = None) -> int:
        """The frame being handed to the device now (or at `moment`). It is heard output_latency_ms later."""
        moment = time.perf_counter() if moment is None else moment
        frame, _, moving = self.ring.anchor()
        if not moving or self._skew is None:
            return int(self.ring.head[READ])
        at = round((moment + self._output.latency_s - self._skew) * SR)
        return max(0, min(at, int(self.ring.head[WRITE])))

    def _ms_of(self, frame: int) -> float:
        """engine_ms at which `frame` is handed to the device."""
        if self._skew is None:
            return self.engine_ms()
        return max(0.0, (frame / SR + self._skew - self._output.latency_s - self._epoch) * 1000)

    # --- events thread ---

    def _events(self, stop: threading.Event) -> None:
        analyser = Analyser()
        window = np.zeros((SIZE, 2), dtype=np.float32)
        due = time.perf_counter()
        underruns = 0
        feed, words_failed = lyric_events.Feed(), False
        while not stop.is_set():
            due += TICK_S
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            elif wait < -0.25:
                due = time.perf_counter()  # the PC slept; don't replay the gap
            try:
                self._update_skew()
                self._flush(self._frame_now())
                self._publish(self._telemetry(analyser, window))
                if (count := int(self.ring.head[UNDERRUNS])) != underruns:
                    underruns = count
                    text = f"Audio ran dry ({count} times so far)."
                    log.error("%s %s", text, self.stats())
                    self._publish(ErrorEvent(type="error", code="underrun", message=text))
            except Exception:
                log.exception("Events thread")
            try:
                self._send_words(feed)
            except Exception as error:  # the type only, and once: a message could quote the words
                if not words_failed:
                    log.error("Lyric events: %s", type(error).__name__)
                    words_failed = True

    def _send_words(self, feed: lyric_events.Feed) -> None:
        moving = self._playing and self._skew is not None and self.ring.anchor()[2]
        events = feed.tick(
            self.mixer.segments, self._words.get, self._sung, self._frame_now(), moving, self._ms_of
        )  # fmt: skip
        for event in events:
            self._publish(event)

    def _flush(self, frame: int) -> None:
        while not self._outbox.empty():
            self._publish(self._outbox.get())
        ready = []
        with self._state:
            while self._timed and self._timed[0][0] <= frame + LEAD_S * SR:
                ready.append(heapq.heappop(self._timed)[3])
        for make in ready:
            try:
                event = make()
            except Exception:  # a bad fx cue must not take the song change behind it down
                log.exception("Making an event")
                continue
            if event is not None:
                self._publish(event)

    def _publish(self, event: Any) -> None:
        wrapped = EngineEvent.model_construct(root=event)
        for callback in tuple(self._subscribers):
            try:
                callback(wrapped)
            except Exception:
                log.exception("A subscriber failed on %s", event.type)

    def _post(self, event: Any) -> None:
        self._outbox.put(event)

    def _at(self, frame: int, owner: object, make: Callable[[], Any]) -> None:
        with self._state:
            heapq.heappush(self._timed, (frame, next(self._order), owner, make))

    def _telemetry(self, analyser: Analyser, window: np.ndarray) -> TelemetryEvent:
        # One instant for both the position and the stamp, or a pause in between would shift the beat.
        moment = time.perf_counter()
        now, frame = (moment - self._epoch) * 1000, self._frame_now(moment)
        playing = bool(self.ring.head[PLAY])
        if not (playing and self.ring.window(frame - SIZE // 2, SIZE, window)):
            window[:] = 0
        levels: dict[str, Any] = analyser.run(window)
        segment = self.mixer.at(frame)
        view = segment.view(frame) if segment else None
        beat = BeatInfo(index=0, phase=0, bar_phase=0, is_downbeat=False, is_phrase=False)
        bpm = energy = 0.0
        if view:
            deck = view.decks[view.main]
            grid = deck.song.grid
            number = max(0.0, grid.beat_at(deck.position_s))
            place = grid.bar_position(number)
            beat = BeatInfo(
                index=int(number),
                phase=number % 1,
                bar_phase=min(1.0, place / BAR),
                is_downbeat=place < 1,
                is_phrase=place < 1 and grid.bar_index(number) in deck.song.analysis.phrases,
            )
            bpm = deck.song.analysis.bpm * deck.rate
            bars = deck.song.analysis.energy_per_bar
            energy = bars[min(grid.bar_index(number), len(bars) - 1)] if bars else 0.0
        return TelemetryEvent(
            type="telemetry",
            engine_ms=now,
            audible_at_ms=now + self.output_latency_ms,
            beat=beat,
            bpm=round(bpm, 2),
            energy=min(1.0, max(0.0, energy)),
            crossfade=min(1.0, max(0.0, view.crossfade)) if view else 0.0,
            transition=TransitionProgress(name=view.move[0], tier=view.move[1], progress=view.move[2])
            if view and view.move
            else None,
            **levels,
        )

    def _deck_state(self, view: View | None, slot: Literal["a", "b"], now: float) -> DeckState:
        deck: DeckView | None = view.decks.get(slot) if view else None
        if deck is None:
            return DeckState(track_id=None, position_s=0, engine_ms=now, rate=1, gain=0, playing=False)
        return DeckState(
            track_id=TrackId(deck.song.id),
            position_s=deck.position_s,
            engine_ms=now,
            rate=deck.rate,
            gain=deck.gain,
            playing=self._playing and deck.gain > 0,
        )

    def _queue_items(self) -> list[QueueItem]:
        return [QueueItem(track=i.track, source=i.source, votes=i.votes) for i in self._queue]

    def _send_queue(self) -> None:
        with self._state:
            self._post(QueueEvent(type="queue", items=self._queue_items()))

    def _decide(self, kind: str, reason: str) -> None:
        log.info("%s: %s", kind, reason)
        self._post(DecisionEvent(type="decision", kind=kind, reason=reason))

    def _problem(self, code: str, message: str) -> None:
        log.error("%s: %s", code, message)
        self._post(ErrorEvent(type="error", code=code, message=message))

    # --- control thread ---

    def _control(self, stop: threading.Event) -> None:
        pa_callback.address  # noqa: B018  compiled before anything plays
        calls, moved_at = 0, time.perf_counter()
        while not stop.is_set():
            self._wake.wait(0.1)
            self._wake.clear()
            if stop.is_set():
                self._wake.set()  # may have been meant for the thread that replaced this one
                return
            self._count_library()
            try:
                now, count = time.perf_counter(), int(self.ring.head[CALLBACKS])
                if count != calls:
                    calls, moved_at = count, now
                elif now - moved_at > STALL_S:
                    self._open_output(stop)
                    moved_at = time.perf_counter()
                self.mixer.forget_before(self._frame_now() - 2 * SR)
                self._step(stop)
            except Exception as error:
                log.exception("Control thread")
                self._problem("engine", f"{type(error).__name__}: {error}")
                time.sleep(1)

    def _count_library(self) -> None:
        """Keep state().library_count fresh after a rescan or a folder change, about once a second."""
        begun = time.monotonic()
        if begun < self._count_due:
            return
        try:
            self._library_count, self._count_error = len(self.tracks.tracks()), ""
        except Exception as error:
            if str(error) != self._count_error:  # say it once, not every second
                self._count_error = str(error)
                self._problem("library_unreadable", str(error))
        done = time.monotonic()
        self._count_due = done + max(COUNT_S, 20 * (done - begun))  # a slow library is asked less often

    def _open_output(self, stop: threading.Event) -> None:
        """Open the playback device, or reopen it after it went quiet (unplugged, switched, asleep)."""
        if stop.is_set():
            return  # the output now belongs to the start after this one
        old = self._output
        failed = isinstance(old, WasapiOutput)
        try:
            old.stop()
        except Exception:
            log.exception("Closing the old output")
        if stop.is_set():
            return
        self._output, self._skew = Output(self.ring), None
        try:
            fresh = (
                NullOutput(self.ring)
                if self._kind == "null"
                else WasapiOutput(self.ring, silent=self._kind == "silent")
            )
            fresh.start()
            if stop.is_set():  # stopped while the device was opening
                fresh.stop()
                return
            self._output, self._output_error = fresh, ""
            log.info("Output: %s, %.0f ms latency", fresh.name, fresh.latency_s * 1000)
            if failed:
                self._decide("output", f"The sound device stopped, so playback moved to {fresh.name}.")
        except Exception as error:
            if str(error) != self._output_error:  # retried every few seconds, reported once
                self._output_error = str(error)
                self._problem("no_output", f"Can't open a playback device: {error}")

    def _step(self, stop: threading.Event) -> None:
        with self._state:
            if not self._playing and self._on_air is None:
                return
            on_air, waiting = self._on_air, self._next
            dirty, backing_off = self._dirty or self._relook, time.monotonic() < self._load_after
        if self.mixer.idle:
            if waiting is not None:
                return  # the events thread still owns the pending takeover
            if not backing_off:
                self._start_from_silence(stop)
            return
        if on_air is None:
            return
        now = self._frame_now()
        if waiting is not None:
            if now >= waiting.blend.at - 3 * SR:
                return  # already in the ring, or nearly
            if not dirty:
                return
        elif backing_off or (not dirty and (on_air is self._no_exit or not self._ready_to_pick())):
            return
        try:
            self._prepare(on_air, waiting, stop)
        except Exception:
            self._again(on_air)
            raise
        finally:
            with self._state:
                self._redoing = False

    def _ready_to_pick(self) -> bool:
        """Give the brain a moment before choosing without it."""
        with self._state:
            return bool(self._queue or self._plan) or time.monotonic() - self._on_air_since > PLAN_WAIT_S

    def _failing(self) -> dict[str, float]:
        """Songs that wouldn't load a moment ago, and when each may be tried again."""
        now = time.monotonic()
        with self._state:
            self._failed = {tid: until for tid, until in self._failed.items() if until > now}
            return dict(self._failed)

    def _choose(
        self, on_air: Solo | None, waiting: _Next | None
    ) -> tuple[_Item | None, PlannedTransition | None, str]:
        """Next song: the queue, then the brain's plan, then what was already waiting, then our own pick."""
        failing = self._failing()
        with self._state:
            plan = self._plan
            if plan and on_air and plan.from_id != on_air.song.id:
                self._decide("plan", f"Ignored a plan from {plan.from_id}: that song isn't playing any more.")
                self._plan = plan = None
            if plan and on_air and plan.to_id == on_air.song.id:
                self._decide("plan", f"Ignored a plan for {plan.to_id}: that song is already playing.")
                self._plan = plan = None
            lost_drive = bool(self._queue) and self._streak >= STREAK
            lost_drive = lost_drive and not self._probed and time.monotonic() >= self._load_after
        if lost_drive and (found := self._outside_the_queue(on_air, waiting, plan, failing)):
            return found
        with self._state:
            if self._queue:
                item = min(self._queue, key=lambda i: i.failed_at)  # the first, but for a lost drive
                if plan and plan.to_id == item.track.id:
                    return item, plan, plan.reason
                return item, None, "next in the queue"
        if plan and plan.to_id in failing:
            left = failing[plan.to_id] - time.monotonic()
            self._decide(
                "plan", f"Ignored a plan for {plan.to_id}: it wouldn't load. Free again in {left:.0f}s."
            )
        elif plan:
            track = self.tracks.track(plan.to_id)
            if track is not None:
                return _Item(track), plan, plan.reason
            self._decide("plan", f"Ignored a plan for {plan.to_id}: it isn't in the library.")
        if plan:
            with self._state:
                self._plan = None if self._plan is plan else self._plan
        if waiting is not None:
            return waiting.item, None, "already lined up"
        track, why = planner.pick_song(
            self.tracks,
            self.config,
            on_air.song if on_air else None,
            self._played,
            set() if self._streak >= STREAK else set(failing),
            self._random,
        )
        return (_Item(track) if track else None), None, why

    def _outside_the_queue(
        self, on_air: Solo | None, waiting: _Next | None, plan: PlannedTransition | None,
        failing: dict[str, float],
    ) -> tuple[_Item, PlannedTransition | None, str] | None:  # fmt: skip
        """Queued songs keep failing. A song from elsewhere tells a lost drive from bad files.

        If it has to be loaded it is a probe: once it loads, the queue gets its turn again. A song that is in
        memory proves nothing, but it can play.
        """
        with self._state:
            queued, loaded = {i.track.id for i in self._queue}, set(self._songs)
        if plan and plan.to_id not in queued and plan.to_id not in failing:
            track = self.tracks.track(plan.to_id)
            if track is not None:
                return _Item(track, probe=track.id not in loaded), plan, plan.reason
        song = on_air.song if on_air else None
        for avoid in (queued | set(failing), queued):
            track, why = planner.pick_song(
                self.tracks, self.config, song, self._played, avoid, self._random
            )  # fmt: skip
            if track is not None and (track.id not in loaded or waiting is None):
                return _Item(track, probe=track.id not in loaded), None, why
        return None

    def _load(self, item: _Item) -> Song | None:
        tid = item.track.id
        with self._state:
            if tid in self._songs:
                return self._songs[tid]
        try:
            analysis = self._overrides.get(tid) or get_analysis(self.config, tid, Path(item.track.path))
            song = load_song(item.track, analysis)
        except Exception as error:
            log.exception("Loading %s", item.track.title)
            self._load_failed(item, error)
            return None
        words = lyric_events.load(self.config, item.track, analysis)
        with self._state:
            if self._streak >= STREAK:  # whatever was wrong is over
                self._failed.clear()
                for queued in self._queue:
                    queued.suspect = queued.suspect or queued.failed_at > 0
                    queued.failed_at = 0.0
            if item.suspect:  # so it was the drive, and the others get a clean slate too
                for queued in self._queue:
                    queued.suspect = False
            self._dropped.clear()
            self._streak, self._load_after, self._probed = 0, 0.0, False
            nudged = self._overrides.get(tid)
            if nudged is not None and nudged is not analysis:  # while this was loading
                song = song.with_analysis(nudged)
            self._songs[tid] = song
            self._words[tid] = words
            keep = {tid} | {s.song.id for s in self.mixer.segments if isinstance(s, Solo)}
            for old in [k for k in self._songs if k not in keep]:
                del self._songs[old]
                self._words.pop(old, None)
            self._stems.gains[tid] = song.gain
        return song

    def _only_tested(self, item: _Item) -> bool:
        """It loaded, but the head of the queue goes first: this was a probe, or a retry from further back.

        With the streak still on, it was in memory all along and the head still won't load, so this one plays.
        """
        with self._state:
            behind = item in self._queue and item is not self._queue[0]
            return self._streak < STREAK and (item.probe or behind)

    def _load_failed(self, item: _Item, error: Exception) -> None:
        """One bad file is skipped. Several in a row look like a lost drive: keep the queue, and try one song
        after every wait, first one from outside the queue, then a queued one, and so on.

        A suspect failed before while others loaded, so it says nothing about the drive.
        """
        tid = item.track.id
        with self._state:
            now = time.monotonic()
            self._failed[tid] = now + FAILED_FOR_S
            self._streak += not item.suspect
            self._probed = item.probe
            lost = self._streak >= STREAK and not item.suspect
            item.failed_at = now
            if item in self._queue and not lost:
                self._queue.remove(item)
                if not item.suspect:
                    self._dropped.append(item)
            if lost:
                self._queue[:0], self._dropped = self._dropped, []
                wait = min(BACK_OFF_MAX_S, BACK_OFF_S * 2 ** min(self._streak - STREAK, 10))
                self._load_after = now + wait
                self._decide(
                    "load",
                    f"{self._streak} songs in a row wouldn't load. Trying one again in {wait:.0f}s.",
                )
            if self._plan and self._plan.to_id == tid:
                self._plan = None
        self._problem(
            "track_failed", f"{'Could not load' if lost else 'Skipped'} {item.track.title}: {error}"
        )
        self._send_queue()

    def _start_from_silence(self, stop: threading.Event) -> None:
        with self._state:
            if not self._playing:
                return
            self._next, self._dirty, self._skip = None, False, False
        item, opener, why = self._choose(None, None)
        if item is None:
            if not self._failed or self._random.random() < 0.02:
                log.warning("Nothing to play: %s", why)
            time.sleep(0.5)
            return
        song = self._load(item)
        if song is None or self._only_tested(item):
            return
        with self._state:
            if stop.is_set():
                return
            song = self._songs.get(song.id, song)  # the grid may have been nudged
            if item in self._queue:
                self._queue.remove(item)
            last = self.mixer.last_solo
            # The brain opens a set with a plan from the song to itself; in_at_s says where to come in.
            begin = opener.in_at_s if opener and points.room(song.duration_s, opener.in_at_s) else 0.0
            solo = self.mixer.start(song, other(last.slot) if last else "a", round(begin * SR))
            self._entered_s = begin
            if opener is self._plan:
                self._plan = None
            self._set_on_air(solo)
        self._decide("start", f"Starting with {song.track.title}: {why}.")
        self._announce(solo, solo.at)
        self._send_queue()

    def _set_on_air(self, solo: Solo) -> None:
        with self._state:
            self._on_air, self._on_air_since = solo, time.monotonic()
            self._played = [*self._played, solo.song.id][-200:]

    def _announce(self, solo: Solo, frame: int) -> None:
        song = solo.song
        palette, vibe, has_cover = self._art(song.track)
        event = NowPlayingEvent(
            type="now_playing", deck=solo.slot, track=song.track, analysis_summary=song.summary(),
            palette=palette, vibe=vibe, cover_url=f"/tracks/{song.id}/cover" if has_cover else None,
        )  # fmt: skip
        self._at(round(frame + LEAD_S * SR), solo, lambda: event)

    def _wild_moves(self) -> list[str]:
        return [name for name, move in REGISTRY.items() if move.tier != "clean"]

    def _again(self, on_air: Solo, redo: bool = True) -> None:
        """Have another go at what was asked for, unless the next song took over in the meantime."""
        with self._state:
            if self._on_air is not None and self._on_air.at == on_air.at:
                self._dirty, self._redo = True, self._redo or redo

    def _skip_failed(self, on_air: Solo) -> None:
        """Give up on a skip out of this song. One pressed since the next song came in stays."""
        with self._state:
            if self._on_air is not None and self._on_air.at == on_air.at:
                self._skip = False

    def _prepare(self, on_air: Solo, waiting: _Next | None, stop: threading.Event) -> None:
        """Choose, load, render and place the next transition. Takes seconds; the ring doesn't notice.

        skip and force_wild are what was asked before this render. Pressed during it, they set _dirty and
        _redo again, and the next round takes care of them.
        """
        with self._state:
            asked = self._redo
            self._redoing = asked
            redo = asked or waiting is None
            relook = self._relook and not redo  # a mix rendered again looks for tricks by itself
            changed = self._dirty
            self._dirty = self._redo = self._relook = False
            skip, force_wild = self._skip, self._force_wild
            locked = self._locked and not skip
        item: _Item | None
        if relook and waiting and not changed:
            item, plan, why = waiting.item, None, "already lined up"
        else:
            item, plan, why = self._choose(on_air, waiting)
        if waiting is not None and item is not None and time.monotonic() < self._load_after:
            with self._state:
                if item.track.id not in self._songs:  # come back for it; the lined-up song is in memory
                    self._dirty = True
                    item, plan, why = waiting.item, None, "already lined up"
        if item is None:
            if skip:
                self._skip_failed(on_air)
                self._decide("skip", "There is no other song to skip to.")
            self._on_air_since = time.monotonic()  # look again in a while
            return
        if not redo and plan is None and waiting and waiting.item.track.id == item.track.id:
            with self._state:
                waiting.item = item
                if self._queue:
                    self._plan = None  # the queue goes first
            if not relook:
                return
        else:
            relook = False
        song = self._load(item)
        if song is None or self._only_tested(item) or stop.is_set():
            self._again(on_air, asked)
            self._wake.set()
            return
        try:
            with pin(on_air.song.id, song.id, config=self.config):  # one set of stems for the whole mix
                self._line_up(on_air, waiting, item, song, plan, why, skip, locked, force_wild, stop, relook)
        except Exception as error:
            log.exception("Lining up %s", song.track.title)
            self._line_up_failed(on_air, waiting, item, error)

    def _line_up_failed(self, on_air: Solo, waiting: _Next | None, item: _Item, error: Exception) -> None:
        """Twice may be the move's fault, so then only plain cuts are tried. After that the song has to go."""
        pair = on_air.song.id, item.track.id
        count = self._errors[pair] = self._errors.get(pair, 0) + 1
        what = f"{on_air.song.track.title} into {item.track.title} failed ({type(error).__name__}: {error})"
        if count < 3:
            self._problem("transition_failed", f"{what}; trying again.")
        elif waiting is not None and waiting.item.track.id == item.track.id:
            self._problem("transition_failed", f"{what}; keeping the mix that was ready.")
            return
        else:
            self._problem("transition_failed", f"{what}; skipped that song.")
            with self._state:
                self._failed[item.track.id] = time.monotonic() + FAILED_FOR_S
                if item in self._queue:
                    self._queue.remove(item)
                if self._plan and self._plan.to_id == item.track.id:
                    self._plan = None
            self._send_queue()
        self._again(on_air)
        self._wake.set()

    def _line_up(
        self, on_air: Solo, waiting: _Next | None, item: _Item, song: Song, plan: PlannedTransition | None,
        why: str, skip: bool, locked: bool, force_wild: bool, stop: threading.Event,
        relook: bool = False,
    ) -> None:  # fmt: skip
        """On a relook, only a favourite or trick landing no later may replace the clean mix."""
        safe = self._errors.get((on_air.song.id, song.id), 0) >= 2
        self._thumbs = ratings.Thumbs.load_or(self.config.db_path, self._thumbs)
        broken = self._broken.copy()
        if safe:
            broken = broken | {(name, on_air.song.id, song.id) for name in REGISTRY if name not in SAFE_MOVES}
        stems = (self._stems.names(on_air.song.id), self._stems.names(song.id))
        self._stems.keep(on_air.song.id, song.id)
        too_late = self._calm == (on_air.song.id, song.id)
        seed = self._random.randrange(1 << 30)

        spent: set[tuple[str, float, float]] = set()
        tries: Counter[str] = Counter()
        any_bar = False  # no phrase start worked, so full bars inside a phrase may be tried
        # Mixes that broke a rule: how badly, the mix, where it leaves the old song, and how long it took.
        flawed: list[tuple[float, planner.Choice, float, float]] = []
        lapsed = False  # the song has played past one of those

        song_ends = on_air.song.duration_s
        by_s = _lands_s(on_air, waiting) + 0.05 if relook and waiting else float("inf")

        tried: set[str] = set()  # planned mixes that had their turn in this line-up
        tricks: list[_Planned] = []  # ready ones the dial may pick
        picked: list[tuple[_Planned, str]] = []  # the one it picked, with its reason

        def settle(clean: bool) -> planner.Choice | str:
            for _ in range(BLOCKED_TRIES):
                found = plan_once(clean)
                if isinstance(found, str) or not self._thumbs.blocks_context(found.name, found.ctx):
                    return found
                spent.add((found.name, round(found.ctx.out.cue_s, 2), round(found.ctx.in_.cue_s, 2)))
            return "every spot tried for a mix here has a thumbs down"

        def plan_once(clean: bool) -> planner.Choice | str:
            out = {(name, on_air.song.id, song.id) for name in self._wild_moves()} if clean else set()
            return planner.plan_transition(
                on_air.song, song, entered_s=self._entered_s, free_from_s=on_air.source / SR,
                now_s=self._song_time(on_air),
                plan=plan, skip=skip, last_chance=locked,
                recent=self._moves, stems=stems, sync_prep_s=self._sync_prep_s,
                wild_prep_s=self._wild_prep_s,
                wild=lambda ctx, look: (
                    None if clean
                    else self._roll(ctx, look, force_wild, item, stems, seed, by_s, tricks, picked)
                ),
                seed=seed, broken=broken | out, spent=spent, any_bar=any_bar,
            )  # fmt: skip

        def stale() -> bool:
            with self._state:
                return stop.is_set() or self._dirty or self._on_air is not on_air

        def replay(found: _Planned, reason: str, latest_s: float) -> bool | None:
            """_place() for a planned mix. It may never count against the pair or the move."""
            tried.add(found.recipe.id)
            made = self._replay(found.recipe, on_air.song, song)
            if made is None:
                return False
            forced = force_wild and found.recipe.tier != "clean"
            return self._place(
                replace(found.choice, reason=reason), on_air, waiting, item, song, plan, why, skip,
                forced, stop, by_s=latest_s, ready=made, recipe=found.recipe,
            )  # fmt: skip

        # A mix worked out ahead of time comes before a live one, as long as the song leaves on time.
        bar_s = BAR * 60 / on_air.song.analysis.bpm
        limit_s = self._entered_s + points.MAX_PLAY_S + 2 * bar_s
        backed = False  # the clean backup is a planned mix
        live: planner.Choice | str | None = None
        spare: list[_Planned] = []  # on a weak line end: only before a live mix that breaks a rule
        while not (relook or skip or locked or safe or backed or stale()):
            calm = self._candidates(on_air, song, self._sync_prep_s, tried).calm
            if calm is None:
                if not tried and mixplan.candidates(on_air.song.id, song.id, self._moves).calm:
                    self._decide("planned", "The clean mix planned for this pair begins too soon.")
                break
            tried.add(calm.id)
            if planner.tired(calm.transition, self._moves):
                self._pass_over(calm, "that move played last or twice lately")
                continue
            found = self._preview(calm, on_air.song, song, limit_s)
            if found is None:
                continue
            if found.weak:  # a live mix that leaves on a measured line end is better
                live = live or settle(True)
                if not isinstance(live, str) and not self._on_weak_end(live):
                    self._pass_over(calm, "it leaves on a weak line end and a live mix needn't")
                    spare.append(found)
                    continue
            placed = replay(found, found.choice.reason, limit_s)
            if placed is None:
                return
            backed = placed

        # Install a real backup for this pair before even asking for wild fits.
        while not relook and not backed and not stale():
            now = self._song_time(on_air)
            ready = [x for x in flawed if x[2] > now + 0.5 + x[3]]
            lapsed = lapsed or len(ready) < len(flawed)
            flawed = ready
            # On a skip a mix a minute away is no use either: 15 s count as much as a second of silence.
            best = min(flawed, key=lambda x: x[0] + skip * (x[2] - now) / 15, default=None)
            # Near the end of the song, one more look could cost the best mix there is.
            hurry = (
                best is not None
                and waiting is None
                and (best[2] < now + HURRY_S + 2 * best[3] and song_ends - best[2] < 45)
            )
            plain = "no time to look further" if hurry else settle(True)
            keep = waiting is not None and waiting.item is item  # a sound mix into this song is ready
            stuck = not keep and (bool(flawed) or lapsed) and isinstance(plain, str)
            if isinstance(plain, str) and not keep and spare:  # checked, so better than any last resort
                found = spare.pop(0)
                if found.recipe.settings["mix"]["leaves_s"] < now + PLANNED_PREP_S:
                    continue
                placed = replay(found, found.choice.reason, limit_s)
                if placed is None:
                    return
                if placed:
                    break
                continue
            if stuck and not any_bar and not safe and not hurry:
                any_bar = True
                broken = broken - {("last_line", on_air.song.id, song.id)} | self._broken
                tries["last_line"] = LAST_TRIES - BAR_TRIES
                continue
            forced = stuck
            if forced and best is not None:
                plain = best[1]
                flawed.remove(best)
            elif forced:  # they have all gone by, so whatever still lies ahead
                lapsed = False
                spent.clear()
                broken = self._broken | (broken if safe else set())
                plain = settle(True)
            if isinstance(plain, str):
                if waiting is None:
                    self._decide("transition", f"No mix out of {on_air.song.track.title}: {plain}.")
                    self._no_exit = on_air
                    if skip:
                        self._skip_failed(on_air)
                return
            if stale():
                return
            faults: list[rules.Fault] = []
            begun = time.perf_counter()
            placed = self._place(
                plain, on_air, waiting, item, song, plan, why, skip, False, stop, faults=faults, force=forced
            )
            if placed is None:
                return
            if placed:
                break
            tries[plain.name] += 1
            if faults:  # it may still be fine somewhere else
                into = planner.ANY_WAY if faults[0].old else round(plain.ctx.in_.cue_s, 2)
                spent.add((plain.name, round(plain.ctx.out.cue_s, 2), into))
                if np.isfinite(faults[0].weight):
                    took = time.perf_counter() - begun
                    flawed.append((faults[0].weight, plain, planner.leaves_at(plain), took))
            most = LAST_TRIES if plain.name == "last_line" else SPOT_TRIES
            if not faults or tries[plain.name] >= most:
                broken.add((plain.name, on_air.song.id, song.id))
        if stale() or skip:
            return
        if safe or too_late:
            if force_wild:
                why_not = "the last trick here came too late" if too_late else "this pair kept failing"
                self._decide("wild", f"Go crazy: {why_not}, so this mix stays clean.")
            return
        with self._state:
            waiting = self._next
            if waiting is None or waiting.item is not item:
                return
        if self._paused():
            return
        # Like a live trick, a planned one may only keep the song past its limit if the clean mix does too.
        latest_s = min(by_s, max(limit_s, _lands_s(on_air, waiting) + 2 * bar_s))
        # Only upgrade a ready backup. A relook may never push its landing back.
        if not (locked or force_wild) and (on_air.song.id, song.id) in self._thumbs.favourite_pairs():
            clean_by_s = min(limit_s, by_s)
            after = max(
                self._song_time(on_air) + PLANNED_PREP_S,
                on_air.source / SR,
                self._entered_s + points.MIN_PLAY_S,
            )

            def eligible(recipe: MixRecipe) -> bool:
                name = recipe.transition
                if stale() or self._paused() or self._thumbs.blocks(recipe):
                    return False
                if (name, on_air.song.id, song.id) in broken or recipe.id in self._unfit:
                    return False
                wild = REGISTRY[name].tier != "clean"
                if wild:
                    if not self._level or name == planner.last_trick(self._moves):
                        return False
                    if self._moves[-9:].count(name) >= 2:
                        return False
                elif planner.tired(name, self._moves):
                    return False
                preview = self._preview(recipe, on_air.song, song, latest_s if wild else clean_by_s)
                return preview is not None and not preview.weak

            try:
                favourite = ratings.replay_favourite(
                    self.config, on_air.song, song, self._stems, after, eligible=eligible
                )
            except Exception:
                log.exception("Replaying a favourite")
                favourite = None
            if favourite and not stale() and not self._paused():
                saved, played = favourite
                recipe = saved.recipe
                recipe_choice = planner.Choice(
                    recipe.transition,
                    played.ctx,
                    recipe.settings["mix"]["synced"],
                    f"your favourite, {saved.name}",
                )
                # A saved live mix may have been a last resort. Check it against today's rules.
                fault = self._check_render(
                    recipe_choice.name, played.ctx, on_air.song, song, played.made, played.outgoing
                )
                if (
                    not fault
                    and self._place(
                        recipe_choice,
                        on_air,
                        waiting,
                        item,
                        song,
                        plan,
                        why,
                        False,
                        False,
                        stop,
                        by_s=clean_by_s if recipe.tier == "clean" else latest_s,
                        ready=played.made,
                        recipe=recipe,
                    )
                    is not False
                ):
                    return
        if not (self._chaos or force_wild or (plan and plan.transition in self._wild_moves())):
            return
        for _ in range(WILD_TRIES):  # one that breaks a rule once rendered makes room for the next
            begun = time.perf_counter()
            picked.clear()
            tricks[:] = self._tricks(on_air, song, tried, latest_s) if self._level or force_wild else []
            choice = settle(False)
            if stale() or self._paused():
                return
            if picked:
                trick, reason = picked[0]
                if replay(trick, f"{reason}. {trick.choice.reason}", latest_s) is not False:
                    return
                continue
            if isinstance(choice, str) or REGISTRY[choice.name].tier == "clean":
                return
            if self._place(
                choice, on_air, waiting, item, song, plan, why, skip, force_wild, stop,
                settled=begun, by_s=by_s,
            ) is not False:  # fmt: skip
                return
            broken.add((choice.name, on_air.song.id, song.id))

    def _candidates(
        self, on_air: Solo, song: Song, prep_s: float, tried: set[str]
    ) -> mixplan.Candidates:  # fmt: skip
        """Retry ranking with blocked ids excluded, even after a replan changes ids."""
        soonest = self._song_time(on_air) + max(PLANNED_PREP_S, prep_s)
        down: set[str] = set()
        while True:
            found = mixplan.candidates(
                on_air.song.id, song.id, self._moves,
                after_s=max(soonest, on_air.source / SR, self._entered_s + points.MIN_PLAY_S),
                failed=self._unfit | tried, down=down,
            )  # fmt: skip
            blocked = {r.id for r in (found.calm, *found.tricks) if r and self._thumbs.blocks(r)}
            if not blocked:
                return found
            if blocked <= down:
                return mixplan.Candidates(None, [])
            down.update(blocked)

    def _tricks(self, on_air: Solo, song: Song, tried: set[str], latest_s: float) -> list[_Planned]:
        """The planned tricks that would work now, the best one of each move."""
        found: dict[str, _Planned] = {}
        for recipe in self._candidates(on_air, song, self._wild_prep_s, tried).tricks:
            if recipe.transition == planner.last_trick(self._moves):
                tried.add(recipe.id)
                self._pass_over(recipe, "it was the last trick")
            elif recipe.transition not in found:
                trick = self._preview(recipe, on_air.song, song, latest_s)
                if trick is not None:
                    found[recipe.transition] = trick
                else:
                    tried.add(recipe.id)  # said once
        return list(found.values())

    def _preview(self, recipe: MixRecipe, old: Song, new: Song, latest_s: float) -> _Planned | None:
        """What a planned mix would do, without rendering it. None if it can't be used now."""
        name = recipe.transition
        if (name, old.id, new.id) in self._broken:
            self._pass_over(recipe, "that move broke in this pair")
            return None
        try:
            ctx, made = mixplan.preview(recipe, old, new)
            choice = planner.Choice(
                name, ctx, recipe.settings["mix"]["synced"], f"Planned ahead. {recipe.reason}", recipe.score
            )
            lands = planner.lands_at(choice, made)
            if lands > latest_s:
                self._pass_over(recipe, f"it lands at {lands:.0f}s, after {latest_s:.0f}s")
                return None
            return _Planned(recipe, choice, self._on_weak_end(choice, made))
        except Exception as error:
            self._cannot_replay(recipe, error)
            return None

    def _pass_over(self, recipe: MixRecipe, why: str) -> None:
        self._decide("planned", f"Passed over the planned {recipe.transition}: {why}.")

    def _replay(self, recipe: MixRecipe, old: Song, new: Song) -> Rendered | None:
        try:
            return mixplan.replay(recipe, old, new, self._stems).made
        except Exception as error:
            self._cannot_replay(recipe, error)
            return None

    def _cannot_replay(self, recipe: MixRecipe, error: Exception) -> None:
        self._unfit.add(recipe.id)
        log.info("Planned mix %s", recipe.id, exc_info=error)
        self._decide("fallback", f"The planned {recipe.transition} can't be played as it was: {error}.")

    @staticmethod
    def _on_weak_end(choice: planner.Choice, made: RenderPlan | None = None) -> bool:
        out = choice.ctx.out
        words = lines.voice_map(out.track_id, out.analysis)
        try:
            stops = planner.voice_stops(choice, made) if words is not None else []
        except Exception:  # the mixdown reports a move that breaks
            return False
        return any(lines.weak_at(words, at) for at in stops)

    def _paused(self) -> bool:
        """No tricks are prepared during a pause. play() looks again."""
        with self._state:
            self._held = self._held or not self._playing
            return not self._playing

    def _song_time(self, on_air: Solo) -> float:
        """Where the render thread is in the song on air."""
        return (self.mixer.cursor - on_air.at + on_air.source) / SR

    def _place(
        self, choice: planner.Choice, on_air: Solo, waiting: _Next | None, item: _Item, song: Song,
        plan: PlannedTransition | None, why: str, skip: bool, force_wild: bool, stop: threading.Event,
        settled: float | None = None, faults: list[rules.Fault] | None = None, force: bool = False,
        by_s: float = float("inf"), ready: Rendered | None = None, recipe: MixRecipe | None = None,
    ) -> bool | None:  # fmt: skip
        """True if installed, False to try another move, None to stop this attempt.

        ready: a planned mix, rendered. Its drums are lined up and its rules checked already.
        """
        begun = time.perf_counter() if settled is None else settled
        wild = REGISTRY[choice.name].tier != "clean"
        planned_in_s = recipe.settings["mix"]["planned_in_s"] if recipe else choice.ctx.in_.cue_s
        if skip and waiting and planner.lands_at(choice) > _lands_s(on_air, waiting) + 0.05:
            with self._state:
                self._plan = None if self._plan is plan else self._plan
            title = waiting.item.track.title
            self._decide("skip", f"Kept the mix into {title}: a new one would leave later.")
            return None
        if choice.synced and ready is None:
            ctx, note = lock_drums(choice.ctx, on_air.song.audio, song.audio)
            words = lines.voice_map(ctx.in_.track_id, ctx.in_.analysis, entering=True)
            if wild or not points.cuts_vocal(ctx.in_.analysis, ctx.in_.cue_s, words=words):
                reason = f"{choice.reason}, {note}" if note else choice.reason
                choice = replace(choice, ctx=ctx, reason=reason)
        if self._thumbs.blocks_context(choice.name, choice.ctx):
            return False
        if wild and ready is None and not (planner.fit(choice.name, choice.ctx) > 0):
            self._decide("fallback", f"{choice.name} no longer fits. Keeping the clean mix for now.")
            return False
        with self._state:
            late = stop.is_set() or self._dirty or self._on_air is not on_air or (wild and self._paused())
            if self._too_wild(wild, force_wild):
                return None
        if late and ready is None:  # don't start rendering. A finished clean mix still goes in
            return None
        made = ready or self._mixdown(choice, on_air.song, song, faults, force)
        if made is None:
            if wild:
                self._decide("fallback", f"{choice.name} failed. Keeping the clean mix for now.")
            return False
        if (made.a_from + made.land) / SR > by_s + 0.05:
            self._decide("fallback", f"{choice.name} would land later. Keeping the mix that is ready.")
            return False
        took = time.perf_counter() - begun
        if ready is not None:
            pass  # a replay says little about how long planning and rendering one takes
        elif wild:  # the next one may have twice the clips and a busier PC
            self._wild_prep_s = min(60.0, max(WILD_PREP_S, 2.5 * took, 0.8 * self._wild_prep_s))
        elif choice.synced:
            self._sync_prep_s = min(40.0, max(6.0, 1.5 * took))
        at = on_air.at + made.a_from - on_air.source
        blend = Blend(made, on_air.song, song, on_air.slot, at, choice.name, REGISTRY[choice.name].tier)
        # Everything that could raise comes before the install, or a mix would be on the timeline half known.
        handover = None
        if self.on_mix:
            try:
                ctx = choice.ctx if ready is not None else replace(choice.ctx, carry=self._carried)
                shown = replace(choice, ctx=ctx)
                handover = ratings.LiveMix.of(shown, planned_in_s, on_air.song, song, made, recipe)
            except Exception:
                log.exception("Preparing the mix for rating")
        try:
            sung = lyric_events.blend_pieces(
                made, choice.ctx, self._words.get(on_air.song.id), self._words.get(song.id)
            )  # fmt: skip
        except Exception as error:  # no words for this mix; it plays all the same
            log.warning("Lyric events for %s: %s", choice.name, type(error).__name__)
            sung = []
        art = self._art(item.track)
        entry = _entered_at(made, choice.ctx)
        planned = PlannedTransition(
            from_id=on_air.song.id, to_id=song.id, transition=choice.name, out_at_s=choice.ctx.out.cue_s,
            in_at_s=entry, bars=choice.ctx.bars, tier=blend.tier,
            stretch_ratio=recipe.stretch_ratio if recipe else
            choice.ctx.out.bpm / choice.ctx.in_bpm if choice.synced else 1.0,
            reason=f"{why}. {choice.reason}. Enters at {entry:.2f}s",
        )  # fmt: skip
        with self._state:
            if stop.is_set() or self._on_air is not on_air or (wild and (self._dirty or self._paused())):
                return None
            if self._too_wild(wild, force_wild):
                return None
            self._sung[blend] = sung  # before the install, or the events thread could see it without them
            after = self.mixer.install(blend, waiting.blend if waiting else None)
            if after is None:
                action = "keeping the prepared mix" if waiting else "trying again"
                self._decide("late", f"{choice.name} into {song.track.title} wasn't ready in time, {action}.")
                if wild:
                    self._calm = on_air.song.id, song.id
                if waiting is None or skip or (force_wild and self._calm is None):
                    self._again(on_air)
                return None
            fresh = self._songs.get(song.id, song)
            if fresh is not song:  # nudged while this was rendering
                self.mixer.replace_song(fresh)
                after = replace(after, song=fresh)
            if waiting:
                self._drop_events(waiting)
            clean = None
            if wild and waiting:
                clean = waiting if waiting.blend.tier == "clean" else waiting.clean
            self._next = _Next(blend, item, after, planned, force_wild and wild, art, clean)
            if self._plan is plan:  # a newer one may have arrived while this was rendering
                self._plan = None
            if handover and self.on_mix:
                try:
                    self.on_mix(handover)
                except Exception:
                    log.exception("Handing over the mix for rating")
            self._schedule(self._next)
        return True

    def _mixdown(
        self, choice: planner.Choice, old: Song, new: Song, faults: list[rules.Fault] | None = None,
        force: bool = False,
    ) -> Rendered | None:  # fmt: skip
        """force: use it whatever the rules say, because the song would end with nothing mixed in."""
        try:
            ctx = choice.ctx
            while True:
                made, fault = self._heard(choice.name, ctx, old, new)
                if not fault or fault.carry <= ctx.carry:
                    break
                ctx = replace(ctx, carry=fault.carry)  # the new song rests there, so the old drums stay on
            self._carried = ctx.carry
            if fault:
                if faults is not None:
                    faults.append(fault)
                if force and np.isfinite(fault.weight):
                    self._decide("last_resort", f"{choice.name}: nothing better was left, {fault.what}.")
                    return made
                self._decide("reject", f"{choice.name}: {fault.what}.")
                return None
            return made
        except Exception as error:
            log.exception("Rendering %s", choice.name)
            self._problem("transition_failed", f"{choice.name} failed ({error}); trying another move.")
            with self._state:
                self._broken.add((choice.name, old.id, new.id))
            return None

    def _heard(
        self, name: str, ctx: TransitionContext, old: Song, new: Song
    ) -> tuple[Rendered, rules.Fault | None]:  # fmt: skip
        """Check the exact render that can go on the timeline, including any stretch."""
        plan = REGISTRY[name].render(ctx)
        outgoing: list[np.ndarray] = []
        made = mixdown(plan, ctx, old.audio, new.audio, self._stems, outgoing)
        return made, self._check_render(name, ctx, old, new, made, outgoing[0])

    @staticmethod
    def _check_render(
        name: str, ctx: TransitionContext, old: Song, new: Song, made: Rendered, outgoing: np.ndarray
    ) -> rules.Fault | None:
        plan = made.plan
        land = made.b_to / SR - (plan.tail_end - plan.land) * 60 / ctx.in_bpm
        if not points.room(new.duration_s, max(land, _entered_at(made, ctx)), made.b_to / SR):
            return rules.Fault("too little music after the landing", 5)
        return rules.veto(made, ctx, old.audio, new.audio, outgoing, name)

    def _roll(
        self,
        ctx: TransitionContext,
        look: Callable[[], dict[str, planner.Choice]],
        force: bool,
        item: _Item,
        stems: tuple[frozenset[str], frozenset[str]],
        seed: int,
        by_s: float = float("inf"),
        planned: Sequence[_Planned] = (),
        picked: list[tuple[_Planned, str]] | None = None,
    ) -> tuple[str, str] | None:
        """Ask the chaos dial whether this one goes wild. Without a dial only Go crazy does.

        by_s: only tricks that land by then, in seconds of the old song.
        planned: ready mixes. They passed every check, so they go before live tricks, whose fit is another
        scale than their score. Only one on a weak line end waits for a live one on a measured end. If one is
        the answer, it goes into `picked` and this returns None: a name alone would get a live one rendered.
        """
        pair = ctx.out.track_id, ctx.in_.track_id
        last = planner.last_trick(self._moves)  # never twice in a row, also with clean mixes in between
        moves = [m for m in self._wild_moves() if m != last and (m, *pair) not in self._broken]
        if not moves or (self._chaos is None and not force):
            return None
        ready = {p.recipe.transition: p for p in planned if force or self._level}
        ready = {n: p for n, p in ready.items() if n in moves and not self._thumbs.blocks(p.recipe)}
        # The same trick a third time within ten changes only when nothing else fits.
        often = Counter(self._moves[-9:])
        fresh = {n: p for n, p in ready.items() if often[n] < 2}
        sound = {n: p for n, p in fresh.items() if not p.weak}
        # At 0 the dial says no anyway, and with a sound planned one there is no need to look.
        spots = look() if (force or self._level) and not sound else {}
        spots = {n: c for n, c in spots.items() if n in moves}
        live = {n: c for n, c in spots.items() if not self._cuts_vocal(n, c)}
        live = {n: c for n, c in live.items() if by_s == float("inf") or planner.lands_at(c) <= by_s}
        live = {n: c for n, c in live.items() if not self._thumbs.blocks_context(n, c.ctx)}
        new = {n: c for n, c in live.items() if often[n] < 2}
        measured = {n: c for n, c in new.items() if c.fit > 0 and not self._on_weak_end(c)} if fresh else {}
        ready = sound or ({} if measured else fresh) or ({} if new else ready)
        free = {n: p.choice.fit for n, p in ready.items()} or {
            n: c.fit for n, c in (measured or new or live).items()
        }
        fits = [WildCandidate(move=n, fit=self._thumbs.nudged(n, fit)) for n, fit in free.items() if fit > 0]

        def answer(move: str, reason: str) -> tuple[str, str] | None:
            if move not in ready or picked is None:
                return move, reason
            picked.append((ready[move], reason))
            return None

        if self._chaos is None:
            if not fits:
                self._decide("chaos", "Go crazy waits: no wild move has a good spot in this pair.")
                return None
            best = max(fits, key=lambda c: c.fit)
            return answer(best.move, "Go crazy")
        # At 3 every kind of trick counts for the pace. Below that only the wild ones do.
        since = self._since_wild
        if self._level == 3:
            tricks = set(self._wild_moves())
            since = next((n for n, m in enumerate(reversed(self._moves)) if m in tricks), len(self._moves))
        decision = self._chaos.decide(
            ChaosContext(
                level=self._level, transitions_since_wild=since, both_analysed=True,
                stems_ready=all(len(s) == 4 for s in stems), bars_to_phrase=0,
                cuts_vocal=bool(spots) and not free, energy_trend=planner.energy_trend(ctx),
                candidates=fits, last_move=last,
                go_crazy=force, hype_request=item.source == "request" and item.votes >= 3,
                seed=seed,  # asked again about the same change, the dice stay the same
            )
        )  # fmt: skip
        self._decide("chaos", decision.reason)
        if not decision.go or decision.move is None or decision.move not in free:
            return None
        return answer(decision.move, decision.reason)

    @staticmethod
    def _cuts_vocal(name: str, choice: planner.Choice) -> bool:
        """Would this move stop the old song in the middle of a line? Measured where the words are known."""
        if planner.finishes_voice(name):
            return False
        out = choice.ctx.out
        words = lines.voice_map(out.track_id, out.analysis)
        return points.cuts_vocal(out.analysis, out.cue_s, words=words, leaving=True)

    def _schedule(self, upcoming: _Next) -> None:
        """Line up every event this transition will send, on the frame it belongs to."""
        blend, made, planned = upcoming.blend, upcoming.blend.made, upcoming.planned
        start = blend.at + made.start

        def transition(phase: Literal["start", "peak", "end"], frame: int) -> Callable[[], TransitionEvent]:
            return lambda: TransitionEvent(
                type="transition", phase=phase, name=blend.name, tier=blend.tier, from_id=planned.from_id,
                to_id=planned.to_id, bars=planned.bars, starts_at_ms=self._ms_of(frame),
            )  # fmt: skip

        self._at(start, blend, transition("start", start))
        self._at(blend.at + made.peak, blend, transition("peak", blend.at + made.peak))
        self._at(blend.at + made.end, blend, transition("end", blend.at + made.end))
        for offset, length, cue in made.cues:
            self._at(
                blend.at + offset,
                blend,
                lambda frame=blend.at + offset, length=length, cue=cue: FxEvent(  # type: ignore[misc]
                    type="fx", name=cue.name, at_ms=self._ms_of(frame), duration_ms=length / SR * 1000,
                    params=cue.params,
                ),
            )  # fmt: skip

        palette, vibe, has_cover = upcoming.art
        song = upcoming.after.song
        now_playing = NowPlayingEvent(
            type="now_playing", deck=upcoming.after.slot, track=song.track, analysis_summary=song.summary(),
            palette=palette, vibe=vibe, cover_url=f"/tracks/{song.id}/cover" if has_cover else None,
        )  # fmt: skip

        def take_over() -> NowPlayingEvent | None:
            with self._state:
                if self._next is not upcoming:
                    return None
                if upcoming.item in self._queue:
                    self._queue.remove(upcoming.item)
                self._set_on_air(upcoming.after)
                self._calm = None
                self._next, self._skip = None, False  # a skip pressed on the way in got its wish
                self._dirty = self._redo = self._relook = False  # about the mix that is now playing
                if upcoming.forced:
                    self._force_wild = False
                self._entered_s = planned.in_at_s
                self._moves.append(blend.name)
                self._since_wild = 0 if blend.tier == "wild" else self._since_wild + 1
            self._send_queue()
            self._wake.set()
            return now_playing

        self._at(round(blend.at + made.peak + LEAD_S * SR), blend, take_over)
        starts_in = max(0.0, (start - self._frame_now()) / SR)
        self._post(
            NextUpEvent(
                type="next_up", track=song.track, palette=palette, transition=planned, starts_in_s=starts_in
            )
        )
        self._decide(
            "transition",
            f"{blend.name} from {blend.old.track.title} to {song.track.title} in {starts_in:.0f}s. "
            f"{planned.reason}",
        )
