import ctypes
import sys
import threading
import time

import numpy as np
import pytest
from numba import njit

from dj.engine.dsp import SR
from dj.engine.output import (
    BLOCK,
    DEVICE_UNDERFLOWS,
    END,
    MISSING,
    MUTE,
    PLAY,
    READ,
    UNDERRUNS,
    WRITE,
    RingBuffer,
    pa_callback,
)


def pull(ring: RingBuffer, blocks: int = 1, flags: int = 0, heard: float = 0.0) -> np.ndarray:
    """What the sound card would get, through the real callback."""
    out = np.full((blocks, BLOCK, 2), 9.0, dtype=np.float32)
    times = np.array([0.0, 0.0, heard])
    for block in out:
        assert pa_callback.ctypes(None, block.ctypes.data, BLOCK, times.ctypes.data, flags, ring.address) == 0
    return out.reshape(-1, 2)


def ramp(frames: int, start: int = 0) -> np.ndarray:
    values = (np.arange(start, start + frames) % 1000 + 1) / 1000
    return np.stack([values, -values], axis=1).astype(np.float32)


def test_callback_copies_every_frame_once_across_the_wrap():
    ring = RingBuffer(seconds=0.1)
    ring.head[PLAY] = 1
    heard, sent = [], 0
    for _ in range(40):
        while ring.ahead < 2000:
            ring.write(ramp(700, sent))
            sent += 700
        heard.append(pull(ring))
    got = np.concatenate(heard)
    assert np.array_equal(got[256:], ramp(len(got), 0)[256:])  # the first 256 frames fade in
    assert ring.head[UNDERRUNS] == 0
    assert ring.head[READ] == 40 * BLOCK


def test_underruns_are_counted_and_do_not_lose_audio():
    ring = RingBuffer(1)
    ring.head[PLAY] = 1
    ring.write(ramp(BLOCK + 100))
    out = pull(ring, 3)
    assert ring.head[UNDERRUNS] == 2 and ring.head[MISSING] == 2 * BLOCK - 100
    assert not out[BLOCK + 100 :].any()
    assert ring.head[READ] == BLOCK + 100
    pull(ring, flags=4)
    assert ring.head[DEVICE_UNDERFLOWS] == 1


def test_running_out_at_the_end_of_a_set_is_not_an_underrun():
    ring = RingBuffer(1)
    ring.write(ramp(100))
    ring.head[PLAY], ring.head[END] = 1, ring.head[WRITE]
    pull(ring, 2)
    assert ring.head[UNDERRUNS] == 0


def test_pause_fades_holds_its_place_and_resumes():
    ring = RingBuffer(1)
    ring.write(np.full((20_000, 2), 0.5, dtype=np.float32))
    ring.head[PLAY] = 1
    pull(ring, 2)
    ring.head[PLAY] = 0
    fading = pull(ring, 1)
    assert np.abs(np.diff(fading[:, 0])).max() < 0.005 and fading[-1, 0] == 0
    held = int(ring.head[READ])
    assert not pull(ring, 5).any() and ring.head[READ] == held
    assert ring.anchor()[2] is False
    ring.head[PLAY] = 1
    assert np.abs(np.diff(pull(ring, 1)[:, 0])).max() < 0.005


def test_mute_sends_zeros_but_plays_on():
    ring = RingBuffer(1)
    ring.write(ramp(2000))
    ring.head[PLAY] = ring.head[MUTE] = 1
    assert not pull(ring, 2).any()
    assert ring.head[READ] == 2 * BLOCK


def test_anchor_carries_the_device_time():
    ring = RingBuffer(1)
    ring.write(ramp(4000))
    ring.head[PLAY] = 1
    pull(ring, heard=12.5)
    pull(ring, heard=12.51)
    assert ring.anchor() == (BLOCK, 12.51, True)


Callback = ctypes.CFUNCTYPE(
    ctypes.c_int32, ctypes.c_ssize_t, ctypes.c_ssize_t, ctypes.c_uint32, ctypes.c_ssize_t, ctypes.c_uint32,
    ctypes.c_ssize_t,
)  # fmt: skip


def native_pacer():
    """A sound card's thread: calls back every BLOCK frames, in machine code that never asks for the GIL."""
    kernel = ctypes.WinDLL("kernel32")
    sleep, clock = kernel.Sleep, kernel.QueryPerformanceCounter
    sleep.argtypes, sleep.restype = [ctypes.c_uint32], None
    clock.argtypes, clock.restype = [ctypes.c_void_p], ctypes.c_int32
    ticks = ctypes.c_int64()
    kernel.QueryPerformanceFrequency(ctypes.byref(ticks))
    period = ticks.value * BLOCK / SR

    @njit(nogil=True)
    def run(call, out, times, shared, blocks, calls):
        now = np.zeros(1, np.int64)
        clock(now.ctypes)
        begin = now[0]
        for i in range(blocks):
            while now[0] < begin + i * period:
                sleep(1)
                clock(now.ctypes)
            call(0, out, BLOCK, times, 0, shared)
            calls[0] = i + 1

    return run


def drained_while_python_holds_the_gil(callback, ring) -> tuple[int, int, float]:
    """(callbacks, frames, seconds) while this thread runs pure Python and never lets go of the GIL."""
    run, calls = native_pacer(), np.zeros(1, np.int64)
    out, times = np.zeros(BLOCK * 2, np.float32), np.zeros(3)
    run(callback, out.ctypes.data, times.ctypes.data, ring.address, 0, calls)  # compile
    args = callback, out.ctypes.data, times.ctypes.data, ring.address, 150, calls
    card = threading.Thread(target=run, args=args, daemon=True)
    switch = sys.getswitchinterval()
    card.start()
    while calls[0] < 5:
        time.sleep(0.001)
    sys.setswitchinterval(1000)
    try:
        begin, before, read = time.perf_counter(), int(calls[0]), int(ring.head[READ])
        while (took := time.perf_counter() - begin) < 1:
            pass
        done, played = int(calls[0]) - before, int(ring.head[READ]) - read
    finally:
        sys.setswitchinterval(switch)
    card.join(5)
    assert not card.is_alive()
    return done, played, took


def test_callback_never_waits_for_python():
    """Nobody else gets the GIL for a second. The ring must drain at exactly the device's pace."""
    ring = RingBuffer(4)
    ring.write(np.zeros((3 * SR, 2), np.float32))
    ring.head[PLAY] = 1
    done, played, took = drained_while_python_holds_the_gil(Callback(pa_callback.address), ring)
    assert played == done * BLOCK == pytest.approx(took * SR, abs=0.1 * SR)
    assert ring.head[UNDERRUNS] == 0


def test_the_gil_check_catches_a_callback_that_needs_python():
    done, _, _ = drained_while_python_holds_the_gil(Callback(lambda *_: 0), RingBuffer(1))
    assert done <= 1
