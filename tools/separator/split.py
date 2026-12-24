"""Offline BS-RoFormer batch for the DirectML environment. See README.md."""

import copy
import hashlib
import io
import json
import os
import re
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4

MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
SHA256 = "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa"
RATE = 44100
# Attention slices along time and frequency, as the library batch ran on the RX 6800 XT.
TIME_SLICE, BAND_SLICE = 8, 128


def report(step, **fields):
    print(json.dumps(dict(step=step, **fields)), file=sys.__stdout__, flush=True)


class Unusable(RuntimeError):
    """The separator can't work at all, whatever the song."""


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise OSError("Offline separator. Check the local model and audio-separator metadata cache.")


def slice_layers(torch):
    from audio_separator.separator.uvr_lib_v5.roformer import bs_roformer

    tables = {}

    def rotation(rot, length, like):
        key = (id(rot), length)
        if key not in tables:
            # Rotate unit vectors once on CPU. DirectML then only needs real multiplies.
            unit = torch.zeros(1, 1, length, like.shape[-1], device="cpu")
            unit[..., 0::2] = 1
            coeff = copy.deepcopy(rot).to("cpu").rotate_queries_or_keys(unit)
            tables[key] = tuple(coeff[..., i::2].contiguous().to(like.device) for i in (0, 1))
        return tables[key]

    def rotate(x, cosine, sine):
        pairs = x.reshape(*x.shape[:-1], -1, 2)
        a, b = pairs[..., 0], pairs[..., 1]
        return torch.stack((a * cosine - b * sine, b * cosine + a * sine), -1).reshape(x.shape)

    def attend(layer, x):
        batch, length, _ = x.shape
        x = layer.norm(x)
        q, k, v = (
            t.reshape(batch, length, layer.heads, -1).transpose(1, 2)
            for t in layer.to_qkv(x).chunk(3, -1)
        )
        if layer.rotary_embed is not None:
            cs = rotation(layer.rotary_embed, length, q)
            q, k = rotate(q, *cs), rotate(k, *cs)
        scores = torch.matmul(q, k.transpose(-1, -2)) * q.shape[-1] ** -0.5
        result = torch.matmul(torch.softmax(scores, -1), v)
        result = result * torch.sigmoid(layer.to_gates(x)).transpose(1, 2).unsqueeze(-1)
        return layer.to_out(result.transpose(1, 2).reshape(batch, length, -1))

    def sliced(x, size, run):
        pieces = []
        for start in range(0, len(x), size):
            part = run(x[start : start + size])
            part[0, 0, 0].item()  # Wait for this dispatch so DirectML can reuse scratch memory.
            pieces.append(part)
        return torch.cat(pieces)

    def attention(layer, x):
        size = TIME_SLICE if x.shape[1] > 200 else BAND_SLICE
        return sliced(x, size, lambda part: attend(layer, part))

    def feed_forward(layer, x):
        return sliced(x, max(1, len(x) // 4), layer.net)

    bs_roformer.Attention.forward = attention
    bs_roformer.FeedForward.forward = feed_forward


def load_model(folder):
    path = folder / MODEL
    if not path.is_file():
        raise FileNotFoundError(f"Missing local BS-RoFormer model: {path}")
    weights = path.read_bytes()
    if hashlib.sha256(weights).hexdigest() != SHA256:
        raise ValueError(f"Wrong SHA-256 for {path}. Refusing to load it.")
    report("verified", model=MODEL, sha256=SHA256)

    os.environ["AUDIO_SEPARATOR_FORCE_DML_MDXC"] = "1"
    os.environ["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "1"
    try:
        import torch
        import torch_directml
    except ImportError as error:
        raise RuntimeError("Use the separator Python with torch-directml installed.") from error
    if not torch_directml.is_available():
        raise RuntimeError("No DirectML card available. Check the GPU driver.")

    # audio-separator owns the call to torch.load. Load only the actual bytes we checked,
    # even if the path is replaced while the library is initialising.
    original = torch.load
    loaded = False

    def checked_load(file, *args, **kwargs):
        nonlocal loaded
        if Path(getattr(file, "name", file)).name != MODEL:
            raise ValueError("Unexpected checkpoint requested by audio-separator")
        kwargs["weights_only"] = True
        result = original(io.BytesIO(weights), *args, **kwargs)
        loaded = True
        return result

    torch.load = checked_load
    try:
        slice_layers(torch)
        from audio_separator.separator import Separator

        separator = Separator(
            log_level=40, model_file_dir=folder.as_posix(), output_dir=folder.as_posix(),
            output_format="WAV", normalization_threshold=1.0, sample_rate=RATE, use_directml=True,
            mdxc_params=dict(segment_size=256, override_model_segment_size=False,
                             batch_size=1, overlap=2, pitch_shift=0),
        )
        try:
            separator.load_model(MODEL)
        except SystemExit as error:  # audio-separator exits instead of raising; its reason is on stderr
            raise RuntimeError(
                "The model didn't load, most often too little GPU memory. Close other GPU apps and retry. "
                "The log above has the library's reason."
            ) from error
    finally:
        torch.load = original
    if not loaded:
        raise RuntimeError("The library did not use the verified weights loader")
    if not str(separator.torch_device).startswith(("privateuseone", "dml")):
        raise RuntimeError(f"No DirectML card selected (got {separator.torch_device})")
    report("loaded", device=str(separator.torch_device))
    return separator.model_instance


def separate(model, audio):
    import numpy as np
    import torch

    gain = min(1.0, 0.9 / max(1e-9, float(np.abs(audio).max())))
    with torch.no_grad():
        result = model.demix((audio * gain).T)
    if isinstance(result, dict):
        result = next((v for k, v in result.items() if k.lower() == "vocals"), None)
    voice = np.asarray(result)
    if voice.ndim == 3 and voice.shape[0] == 1:
        voice = voice[0]
    if voice.shape != audio.T.shape or not np.isfinite(voice).all():
        raise ValueError(f"Invalid vocals: expected finite {audio.T.shape}, got {voice.shape}")
    return np.clip(voice.T / gain, -1, 1)


def complete(path, frames):
    import soundfile as sf

    try:
        with sf.SoundFile(path) as stream:
            return (stream.format == "FLAC" and stream.samplerate == RATE and stream.channels == 2
                    and stream.frames == frames and sum(map(len, stream.blocks(65536))) == frames)
    except (OSError, RuntimeError):
        return False


def rotate(path):
    """Keep what is about to be replaced as <name>.old1, three at most."""
    old = [path.with_name(f"{path.stem}.old{n}{path.suffix}") for n in (1, 2, 3)]
    for newer, older in ((old[1], old[2]), (old[0], old[1]), (path, old[0])):
        if newer.is_file():
            os.replace(newer, older)


def run(job):
    import numpy as np
    import soundfile as sf

    model = None
    for song in job["songs"]:
        source, out = Path(song["input"]), Path(song["out"])
        if out.suffix.lower() != ".flac" or source.resolve() == out.resolve():
            raise ValueError("Choose a separate .flac output for each song")
        report("start", out=str(out))
        started = time.monotonic()
        audio, rate = sf.read(source, dtype="float32", always_2d=True)
        if rate != RATE or audio.shape[1] != 2 or not len(audio) or not np.isfinite(audio).all():
            raise ValueError(f"Expected finite 44.1 kHz stereo input: {source}")
        if out.exists() and complete(out, len(audio)):
            report("skip", out=str(out))
            continue
        if model is None:
            try:
                model = load_model(Path(job["model_dir"]))
            except (Exception, SystemExit) as error:
                raise Unusable(f"{type(error).__name__}: {error}") from error
        voice = separate(model, audio)
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(f"{out.name}.{uuid4().hex}.part")
        try:
            sf.write(part, voice, RATE, format="FLAC", subtype="PCM_24")
            if not complete(part, len(audio)):
                raise ValueError("Incomplete FLAC write")
            rotate(out)  # something of the wrong length or kind is in the way: keep it
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
        report("done", out=str(out), frames=len(audio), seconds=round(time.monotonic() - started, 2))


if __name__ == "__main__":
    sys.addaudithook(offline)
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: python split.py JOB.json")
        with redirect_stdout(sys.stderr):
            run(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")))
    except (Exception, SystemExit) as error:
        message = str(error) if isinstance(error, Unusable) else f"{type(error).__name__}: {error}"
        kind = "setup" if isinstance(error, Unusable) else "song"
        if re.search(r"device.{0,20}(removed|suspended|lost)|0x887a000[5-7]", message, re.IGNORECASE):
            kind = "card"
        if isinstance(error, MemoryError) or re.search(
            r"out of memory|enough .*memory|too little .*memory|allocat|0x8007000e|\boom\b|-2147024882",
            message, re.IGNORECASE,
        ):
            kind = "memory"
            message = f"Too little GPU or system memory. Close other GPU apps and retry. {message}"
        report("error", kind=kind, message=message)
        sys.exit(1)
