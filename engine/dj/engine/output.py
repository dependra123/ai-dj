"""The path from rendered audio to the sound card.

The audio callback is compiled machine code (numba). It copies frames out of one block of memory and updates
a few counters there: no Python, no GIL, no locks, no allocation. Everything else reaches it through that
memory.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import Any

import numpy as np
from numba import carray, cfunc, njit, types

from dj.engine.dsp import SR

log = logging.getLogger("dj.engine")

BLOCK = 512
RAMP = 1 / 256  # gain per frame when playback starts, stops or runs dry

# Slots of the shared header. The render side writes the first group, the callback the rest.
WRITE, CAPACITY, PLAY, MUTE, END = 0, 1, 2, 3, 4
READ, UNDERRUNS, MISSING, CALLBACKS, DEVICE_UNDERFLOWS, SEQ, ANCHOR, MOVED, LOWEST = (
    8,
    9,
    10,
    11,
    12,
    13,
    14,
    15,
    16,
)
ANCHOR_TIME, GAIN = 24, 25  # these two hold float64
HEADER = 64
FOREVER = 1 << 62
_UNDERFLOW_FLAG = 4  # paOutputUnderflow


@njit(nogil=True, cache=True)
def _fill(out: Any, head: Any, real: Any, ring: Any, frames: int, heard_at: float, flags: int) -> None:
    head[SEQ] += 1
    read, ready, size = head[READ], head[WRITE], head[CAPACITY]
    gain, target = real[GAIN], 1.0 if head[PLAY] else 0.0
    if target > 0 and head[END] == FOREVER and ready - read < head[LOWEST]:
        head[LOWEST] = ready - read
    head[ANCHOR], real[ANCHOR_TIME] = read, heard_at
    missing, used = 0, 0
    for i in range(frames):
        if gain < target:
            gain = min(target, gain + RAMP)
        elif gain > target:
            gain = max(target, gain - RAMP)
        left = right = 0.0
        if gain > 0:
            if read + used < ready:
                at = ((read + used) % size) * 2
                left, right = ring[at] * gain, ring[at + 1] * gain
                used += 1
            else:
                gain = 0.0
                if read + used < head[END]:
                    missing += 1
        out[2 * i] = 0.0 if head[MUTE] else left
        out[2 * i + 1] = 0.0 if head[MUTE] else right
    real[GAIN] = gain
    head[READ] = read + used
    head[MOVED] = used
    head[CALLBACKS] += 1
    if missing:
        head[UNDERRUNS] += 1
        head[MISSING] += missing
    if flags & _UNDERFLOW_FLAG:
        head[DEVICE_UNDERFLOWS] += 1
    head[SEQ] += 1


@cfunc(
    types.int32(types.voidptr, types.voidptr, types.uint32, types.voidptr, types.uint32, types.voidptr),
    cache=True,
)
def pa_callback(_input, output, frames, time_info, flags, shared):  # type: ignore[no-untyped-def]
    """PaStreamCallback. time_info->outputBufferDacTime is its third double."""
    head = carray(shared, HEADER, np.int64)
    real = carray(shared, HEADER, np.float64)
    ring = carray(shared, HEADER * 2 + head[CAPACITY] * 2, np.float32)[HEADER * 2 :]
    out = carray(output, frames * 2, np.float32)
    _fill(out, head, real, ring, frames, carray(time_info, 3, np.float64)[2], flags)
    return 0


class RingBuffer:
    """One writer (the render thread), one reader (the callback). Positions only ever grow.

    It keeps twice what is rendered ahead, so telemetry can look at frames that were just played.
    """

    def __init__(self, seconds: float = 6.0) -> None:
        self.capacity = round(seconds * SR)
        self.memory = np.zeros(HEADER + self.capacity, dtype=np.int64)  # 2 float32 per int64
        self.head = self.memory[:HEADER]
        self.real = self.head.view(np.float64)
        self.audio = self.memory[HEADER:].view(np.float32).reshape(-1, 2)
        self.head[CAPACITY] = self.capacity
        self.head[END] = FOREVER
        self.head[LOWEST] = self.capacity

    @property
    def address(self) -> int:
        return int(self.memory.ctypes.data)

    @property
    def ahead(self) -> int:
        return int(self.head[WRITE] - self.head[READ])

    def write(self, block: np.ndarray) -> None:
        start = int(self.head[WRITE])
        at = start % self.capacity
        first = min(len(block), self.capacity - at)
        self.audio[at : at + first] = block[:first]
        self.audio[: len(block) - first] = block[first:]
        self.head[WRITE] = start + len(block)

    def window(self, start: int, frames: int, out: np.ndarray) -> bool:
        """Copy frames [start, start + frames) into out. False if they aren't in the buffer."""
        ready = int(self.head[WRITE])
        if start < 0 or start < ready - self.capacity + SR or start + frames > ready:
            return False
        at = start % self.capacity
        first = min(frames, self.capacity - at)
        out[:first] = self.audio[at : at + first]
        out[first:frames] = self.audio[: frames - first]
        return True

    def anchor(self) -> tuple[int, float, bool]:
        """(frame, time it is heard, moving) from the last callback, never half-updated."""
        for _ in range(50):
            copy = self.head.copy()
            if copy[SEQ] % 2 == 0 and copy[SEQ] == self.head[SEQ]:
                break
        return int(copy[ANCHOR]), float(copy.view(np.float64)[ANCHOR_TIME]), bool(copy[MOVED])


class Output:
    """Something that calls pa_callback. Times are on time.perf_counter()."""

    name = "none"
    latency_s = 0.0
    clock_offset = 0.0  # add to an anchor time to get perf_counter time

    def __init__(self, ring: RingBuffer) -> None:
        self.ring = ring

    def start(self) -> None: ...

    def stop(self) -> None: ...


class NullOutput(Output):
    """No device. A paced thread calls the same callback at the same rate a sound card would."""

    name = "null"
    latency_s = 0.03

    def __init__(self, ring: RingBuffer) -> None:
        super().__init__(ring)
        self.worst_late_s = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="null-output")
        self._thread.start()

    def _run(self) -> None:
        raise_priority()
        sink = np.zeros(BLOCK * 2, dtype=np.float32)
        times = np.zeros(3)
        call, shared = pa_callback.ctypes, self.ring.address
        begin, count = time.perf_counter(), 0
        while not self._stop.is_set():
            due = begin + count * BLOCK / SR
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            self.worst_late_s = max(self.worst_late_s, time.perf_counter() - due)
            times[2] = due + self.latency_s
            call(None, sink.ctypes.data, BLOCK, times.ctypes.data, 0, shared)
            count += 1

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(2)


class WasapiOutput(Output):
    """The default Windows playback device, shared mode. `silent` runs it for real but sends zeros."""

    def __init__(self, ring: RingBuffer, silent: bool = False) -> None:
        super().__init__(ring)
        import sounddevice as sd

        # PortAudio caches the device list, so start over in case the user switched devices.
        sd._terminate()
        sd._initialize()
        api = next((a for a in sd.query_hostapis() if a["name"] == "Windows WASAPI"), None)
        if api is None or api["default_output_device"] < 0:
            raise RuntimeError("Windows has no playback device")
        device = api["default_output_device"]
        ring.head[MUTE] = int(silent)
        # _StreamBase takes a C function pointer, which the public classes would wrap in Python.
        self._stream = sd._StreamBase(
            kind="output", samplerate=SR, blocksize=BLOCK, device=device, channels=2, dtype="float32",
            latency=0.04, extra_settings=sd.WasapiSettings(auto_convert=True),
            callback=sd._ffi.cast("PaStreamCallback*", pa_callback.address),
            userdata=sd._ffi.cast("void*", ring.address),
        )  # fmt: skip
        self.name = f"{sd.query_devices(device)['name']}{' (silent)' if silent else ''}"
        self.latency_s = float(self._stream.latency)

    def start(self) -> None:
        self._stream.start()
        self.clock_offset = time.perf_counter() - float(self._stream.time)

    def stop(self) -> None:
        self._stream.close()


def raise_priority() -> None:
    """Ask Windows to favour this thread over the UI and the server."""
    windll = getattr(ctypes, "windll", None)
    if windll is not None:
        windll.kernel32.SetThreadPriority(ctypes.c_void_p(-2), 2)  # -2 is "this thread"
