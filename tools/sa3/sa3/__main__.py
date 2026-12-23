"""CLI: python -m sa3 --model sfx|music --prompt "..." --seconds 8 --seed 1 --out x.wav"""

import argparse
import json
import os
import time
from pathlib import Path

# Generation never goes online: weights come from disk, fetched earlier by sa3.download.
os.environ["HF_HUB_OFFLINE"] = "1"

from sa3 import MODELS, models_dir  # noqa: E402

# The models' own limit, from the official model table.
MAX_SECONDS = 120.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="sa3", description="Stable Audio 3 Small on CPU")
    parser.add_argument("--model", required=True, choices=MODELS)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 0 < args.seconds <= MAX_SECONDS:
        parser.error(f"--seconds must be above 0 and at most {MAX_SECONDS:g}")
    if not 0 <= args.seed < 2**32:
        parser.error("--seed must be 0 or more (and below 2^32)")
    return args


def load_model(name: str):
    """Build the official model from local files, pointing its text encoder at the shared folder."""
    from stable_audio_3 import StableAudioModel
    from stable_audio_3.loading_utils import load_diffusion_cond

    folder = models_dir() / name
    encoder = models_dir() / "t5gemma-b-b-ul2"
    for needed in (folder / "model_config.json", folder / "model.safetensors", encoder / "model.safetensors"):
        if not needed.is_file():
            raise SystemExit(f"missing {needed}; run: uv run --project tools/sa3 python -m sa3.download")

    config = json.loads((folder / "model_config.json").read_text(encoding="utf-8"))
    encoders = [c for c in config["model"]["conditioning"]["configs"] if c["type"] == "t5gemma"]
    if len(encoders) != 1:
        raise SystemExit("model_config.json: expected exactly one t5gemma conditioner")
    for key in ("repo_id", "subfolder"):
        encoders[0]["config"].pop(key, None)
    encoders[0]["config"]["model_path"] = str(encoder)

    model = load_diffusion_cond(config, str(folder / "model.safetensors"), device="cpu")
    model.use_lora = False
    model.lora_names = []
    return StableAudioModel(model, config, "cpu", False)


def generate(model, prompt: str, seconds: float, seed: int):
    """(samples shaped (n, channels), peak before turning down).

    StableAudioModel.generate clamps its output to full scale, which flattens loud booms and drum hits.
    So keep what the decoder returned just before that, and turn it down instead.
    """
    from stable_audio_3 import model as official

    original = official.sample_diffusion
    decoded = []

    def keep(*args, **kwargs):
        decoded.append(original(*args, **kwargs))
        return decoded[-1]

    official.sample_diffusion = keep
    try:
        clamped = model.generate(
            prompt=prompt, duration=seconds, seed=seed, sample_size=model.model_config["sample_size"]
        )
    finally:
        official.sample_diffusion = original
    samples = decoded[-1][0, :, : clamped.shape[-1]].float().numpy().T
    peak = float(abs(samples).max())
    ceiling = 10 ** (-1 / 20)
    if peak > ceiling:
        samples = samples * (ceiling / peak)
    return samples, peak


def main() -> None:
    args = parse_args()
    started = time.perf_counter()

    import soundfile

    model = load_model(args.model)
    loaded = time.perf_counter()
    samples, peak = generate(model, args.prompt, args.seconds, args.seed)
    done = time.perf_counter()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    rate = model.model.sample_rate
    soundfile.write(args.out, samples, rate, subtype="PCM_24", format="WAV")
    print(
        f"wrote {args.out} ({len(samples) / rate:.2f} s at {rate} Hz, raw peak {peak:.3f}) "
        f"load {loaded - started:.1f} s, generate {done - loaded:.1f} s"
    )


if __name__ == "__main__":
    main()
