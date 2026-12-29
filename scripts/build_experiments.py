"""Collect the experiments, with the answer to every question, into one folder to publish.

    uv run python scripts/build_experiments.py

Reads docs/experiments.toml, the runs under data/eval and the training logs under
models/runs. Writes data/experiments: README.md, experiments.json, the answers of each run,
the training logs and manifest.json with a checksum for every file. README.md is
docs/huggingface/experiments.md. Nothing is uploaded.
See finsight.evals.experiments for what is left out.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from finsight.evals.experiments import build
from finsight.paths import DATA_DIR, MODELS_DIR, PROCESSED_DIR, PROJECT_ROOT

PAGE = PROJECT_ROOT / "docs" / "huggingface" / "experiments.md"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DATA_DIR / "experiments")
    args = parser.parse_args()

    training = ["sft", "sft_v2", "sft_v3", "sft_v31", "sft_sw"]
    # The Llama runs v2 were trained on the file that was later kept as "for-v3".
    suffix = {"sft_v2": ".for-v3"}
    inputs = {
        f"training data/{name}_{part}": PROCESSED_DIR / f"{name}_{part}{suffix.get(name, '')}.jsonl"
        for name in training
        for part in ("train", "val")
    }
    inputs["held-out questions with their passages"] = (
        DATA_DIR / "eval" / "heldout" / "questions.jsonl"
    )
    manifest = build(
        PROJECT_ROOT / "docs" / "experiments.toml",
        DATA_DIR / "eval",
        MODELS_DIR / "runs",
        inputs,
        args.out,
        PAGE.read_text("utf-8"),
    )
    size = sum(f["bytes"] for f in manifest["files"].values()) / 1e6
    print(f"{len(manifest['files'])} files, {size:.0f} MB in {args.out}")


if __name__ == "__main__":
    main()
