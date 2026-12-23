"""Quit when the program that started us goes away, even if it crashed."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
from typing import NoReturn


def exit_when_stdin_closes() -> None:
    """Whoever started us holds our stdin open, so end-of-file means it has gone.

    The watch reads a private copy. On Windows a program we start hangs while it inherits a pipe that is being
    read, so everything else gets an empty stdin.
    """
    mine = os.dup(0)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)

    def watch() -> None:
        with contextlib.suppress(OSError):
            while os.read(mine, 1):
                pass
        os._exit(0)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def leave(code: int = 0) -> NoReturn:
    """Exit now. A normal exit can hang on a lost drive, and crashes while the stdin watch is reading."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            stream.flush()
    os._exit(code)
