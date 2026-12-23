"""Fetch the model weights from Stability's official Hugging Face repos.

Run once: `uv run --project tools/sa3 python -m sa3.download`. The repos are gated, so it needs
`hf auth login` done by the user; huggingface_hub reads that stored token itself. Partial files resume.
"""

from huggingface_hub import HfApi, hf_hub_download

from sa3 import MODELS, models_dir

ENCODER = "t5gemma-b-b-ul2"
MODEL_FILES = ("model_config.json", "model.safetensors", "LICENSE.md", "LICENSE_GEMMA.md", "NOTICE")


def main() -> None:
    api = HfApi()
    for name in MODELS:
        repo = f"stabilityai/stable-audio-3-small-{name}"
        files = {info.path: info for info in api.list_repo_tree(repo, recursive=True)}
        wanted = [(f, models_dir() / name) for f in MODEL_FILES]
        # Both repos hold the same text encoder, so one copy from the sfx repo serves both.
        if name == "sfx":
            encoder = [f for f in files if f.startswith(f"{ENCODER}/") and not f.endswith("attributes")]
            wanted += [(f, models_dir()) for f in encoder]
        for filename, target in wanted:
            path = hf_hub_download(repo, filename, local_dir=target)
            size = (target / filename).stat().st_size
            if size != files[filename].size:
                raise SystemExit(f"{path}: size {size}, expected {files[filename].size}")
            print(f"ok {size:>13,} {path}")


if __name__ == "__main__":
    main()
