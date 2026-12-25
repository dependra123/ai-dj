"""What a recipe was made from, as short hashes, so only what changed is made again.

Code is hashed by its syntax tree: a comment, a docstring or a line ending doesn't undo a night's work.
Only workers and snapshot builders read files. Replacements can preserve both size and timestamps.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import marshal
import os
import subprocess
from functools import cache
from importlib.metadata import version as installed
from pathlib import Path

from dj.analysis.voices import generation
from dj.config import Config
from dj.files import os_path, track_id

PACKAGE = Path(__file__).resolve().parents[1]
# Everything between a plan and its samples, whichever move made the plan.
SOUND = (
    "engine/audio", "engine/dsp", "engine/fx/__init__", "engine/fx/beats", "engine/fx/common",
    "engine/fx/drums", "engine/fx/pieces", "engine/fx/space", "engine/fx/tone", "engine/fx/turntable",
    "engine/grid", "engine/mixdown", "engine/stretch", "engine/tempo", "engine/tracks",
    "engine/transitions/__init__", "engine/transitions/clean", "mixplan/recipe",
)  # fmt: skip
WILD = tuple(f"engine/transitions/wild/{name}" for name in ("base", "build", "keys", "song"))
RULES = (
    "analysis/lyrics", "analysis/stems", "engine/lines", "engine/points", "engine/transitions/wild/cuts",
    "engine/transitions/wild/keys", "engine/transitions/wild/limits", "engine/transitions/wild/rules",
    "engine/transitions/wild/song",
    "mixplan/checks",
)  # fmt: skip
CHOICE = ("engine/align", "engine/planner", "mixplan/spots")  # where to look, but not how it sounds
LIBRARIES = ("numba", "numpy", "pedalboard", "scipy", "soundfile")
STEMS = ("drums", "bass", "vocals", "other")
SONG_FILES = {
    "analysis": ("analysis.json",),
    "stems": (*(f"stems/{name}.flac" for name in STEMS), "stems/levels.json", "stems/chroma.json"),
    "lyrics": ("lyrics.json",),
}
MIXPLAN = ("mixplan/plan", "mixplan/spots", "mixplan/checks", "mixplan/recipe")
USES_BANK = ("tempo_jump",)


def _digest(*parts: bytes | str) -> str:
    made = hashlib.sha256()
    for part in parts:
        made.update(part.encode() if isinstance(part, str) else part)
        made.update(b"\0")
    return made.hexdigest()[:12]


def _without_docs(tree: ast.Module) -> ast.Module:
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                if isinstance(first.value.value, str):
                    node.body = node.body[1:]
    return tree


@cache
def code(*modules: str) -> str:
    """One hash over these modules of dj. Constant while the program runs."""
    parts: list[bytes | str] = []
    for name in modules:
        path = PACKAGE / f"{name}.py"
        try:
            parts.append(ast.dump(_without_docs(ast.parse(path.read_bytes()))))
        except FileNotFoundError:  # the packaged app carries only compiled modules
            dotted = "dj." + name.replace("/", ".").removesuffix(".__init__")
            spec = importlib.util.find_spec(dotted)
            loader = getattr(spec, "loader", None)
            if loader is None:
                raise
            parts.append(marshal.dumps(loader.get_code(dotted)))
    return _digest(*parts)


@cache
def _libraries() -> str:
    import soundfile

    packages = " ".join(f"{name}={installed(name)}" for name in LIBRARIES)
    return f"{packages} libsndfile={soundfile.__libsndfile_version__}"


def decoder(path: Path) -> str:
    """Which of its two ways engine.audio.read_audio takes for this file. Reads it all: a file can open
    well and break halfway."""
    import soundfile as sf

    try:
        sf.read(os_path(path), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError):
        return "ffmpeg"
    return "soundfile"


def decoded(files: dict[str, str], decoder: str) -> dict[str, str]:
    """A song's versions with its decoder. ffmpeg's own version counts only for songs that need it."""
    if decoder == "soundfile":
        return files | {"decoder": decoder}
    if decoder != "ffmpeg":
        raise ValueError(f"unknown decoder {decoder!r}")
    return files | {"decoder": decoder, "ffmpeg": _ffmpeg()}


@cache
def _ffmpeg() -> str:
    """Constant while the program runs. A failure isn't remembered."""
    try:
        ffmpeg = subprocess.check_output(
            ["ffmpeg", "-version"], timeout=5, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError("ffmpeg doesn't answer, and this song needs it") from error
    return _digest(ffmpeg)


@cache
def move_code(name: str) -> str:
    """How this move sounds: the mixdown, what all moves share, and its own module."""
    from dj.engine.transitions import REGISTRY

    own = type(REGISTRY[name]).__module__.removeprefix("dj.").replace(".", "/")
    wild = WILD if "/wild/" in own else ()
    return _digest(_libraries(), code(*SOUND, *wild, *(() if own in SOUND else (own,))))


def bank_version(bank: Path) -> str:
    """The index says which clips there are, so which one is picked."""
    from dj.ai.fxbank.pick import RENDER_VERSION

    try:
        with open(os_path(bank / "index.json"), "rb") as file:
            return _digest(str(RENDER_VERSION), file.read())
    except FileNotFoundError:
        return "none"


def content(path: Path) -> str:
    with open(os_path(path), "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


Stamp = tuple[int, int, int, int, int]
Hashes = dict[Path, tuple[Stamp, str]]


def _stamp(path: Path) -> Stamp:
    """Changes with every write, also one that keeps the file's size and puts its date back."""
    stat = os.stat(os_path(path))
    change = stat.st_ctime_ns
    if os.name == "nt":
        # Windows st_ctime is creation time. NTFS ChangeTime also advances
        # on in-place writes that restore LastWriteTime and preserve length.
        import ctypes
        import msvcrt

        basic = (ctypes.c_longlong * 5)()
        with open(os_path(path), "rb") as file:
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(file.fileno()))
            size = ctypes.sizeof(basic)
            if not ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 0, basic, size):
                raise ctypes.WinError()
        change = basic[3]
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, change


def song_versions(
    config: Config, tid: str, path: Path, hashes: Hashes | None = None, strict: bool = False
) -> dict[str, str] | None:
    """Short hashes of everything measured on a song, or None when any of it is missing or locked.

    `hashes` remembers file contents by _stamp, so a file is read again only after it was written to.
    strict: raise when a file is there but can't be read just now, so the caller can try again.
    """
    memo = hashes if hashes is not None else {}

    def digest(file: Path) -> str:
        stamp = _stamp(file)
        cached = memo.get(file)
        if cached and stamp == cached[0]:
            return cached[1]
        if file == path and track_id(file) != tid:
            raise OSError("track identity changed")
        value = content(file)
        if stamp != _stamp(file):
            raise OSError("file changed while hashing")
        memo[file] = stamp, value
        return value

    try:
        base = config.track_cache(tid)
        selected = generation(tid, config)
        found = {"audio": digest(path)}
        for part, files in SONG_FILES.items():
            where = base if part == "analysis" else selected
            found[part] = _digest(*(digest(where / name) for name in files))
        if selected != base:
            found["stems"] = _digest(selected.name, found["stems"])
        picked = base / "beat_override.json"
        if picked.is_file():  # a beat map picked by hand changes what the stored analysis says
            found["analysis"] = _digest(found["analysis"], digest(picked))
        return found
    except FileNotFoundError:
        return None
    except OSError:
        if strict:
            raise
        return None


def recipe_versions(
    name: str, old: dict[str, str], new: dict[str, str], bank: str | None
) -> dict[str, str]:
    """What a recipe's `versions` holds. While these are the same, it sounds the same and still passes."""
    made = {"move": move_code(name), "rules": code(*RULES), "mixplan": code(*MIXPLAN)}
    made |= {f"{part}_from": digest for part, digest in old.items()}
    made |= {f"{part}_to": digest for part, digest in new.items()}
    return made | ({"bank": bank} if bank else {})
