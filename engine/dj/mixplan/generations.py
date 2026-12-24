"""Use the same stem generation for a song's measurements, hashes and samples."""

from contextlib import AbstractContextManager, nullcontext
from importlib import import_module
from pathlib import Path
from types import ModuleType

from dj.config import Config
from dj.engine.tracks import StemStore


def _voices() -> ModuleType | None:
    try:
        return import_module("dj.analysis.voices")
    except ModuleNotFoundError as error:
        if error.name != "dj.analysis.voices":
            raise
        return None


def generation(tid: str, config: Config) -> Path:
    voices = _voices()
    return voices.generation(tid, config) if voices else config.track_cache(tid)


def pin(*tids: str, config: Config) -> AbstractContextManager[None]:
    voices = _voices()
    return voices.pin(*tids, config=config) if voices else nullcontext()


class PlannerStems(StemStore):
    """Keep the engine's thread-safe decoder and cache. Only its stem paths change."""

    def __init__(self, config: Config) -> None:
        class StemPaths(Config):
            def track_cache(self, track_id: str) -> Path:
                return generation(track_id, config)

        self.original = config
        super().__init__(StemPaths(**vars(config)))
