"""Publish the built 10-K library index as a versioned Hugging Face dataset.

The index (chunks + embeddings, ~66 MB) is derived data, so it is not in git.
The Docker build downloads it from this dataset, pinned to a commit, which
makes every image reproducible from git alone.

    $env:HF_TOKEN = Read-Host "HF token" -MaskInput
    python scripts/publish_index.py --repo yogasuhas/finsight-10k-index

Uploads the index together with its page, docs/huggingface/index.md, whose counts are
taken from the index. Then writes the new dataset commit into the Dockerfile
(INDEX_REVISION). Needs only huggingface_hub, so that it also runs in a plain container.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi

ROOT = Path(__file__).resolve().parents[1]
INDEX_DIR = ROOT / "data" / "library" / "index"
PAGE = ROOT / "docs" / "huggingface" / "index.md"
DOCKERFILE = ROOT / "Dockerfile"
FILES = ("chunks.jsonl", "embeddings.npy", "meta.json")


def page(text: str, chunks: list[dict[str, object]]) -> str:
    """The page with the counts of this index in it."""
    years = sorted({str(c["fiscal_year"]) for c in chunks})
    counts = {
        "passages": f"{len(chunks):,}",
        "reports": str(len({(c["ticker"], c["fiscal_year"]) for c in chunks})),
        "companies": str(len({c["ticker"] for c in chunks})),
        "years": f"{years[0]} to {years[-1]}",
    }
    for name, value in counts.items():
        text = text.replace("{{" + name + "}}", value)
    return text


def pin(dockerfile: Path, revision: str) -> None:
    """Write the dataset commit into the Dockerfile and leave all else as it is."""
    text, n = re.subn(
        rb"(?m)^ARG INDEX_REVISION=\w+",
        b"ARG INDEX_REVISION=" + revision.encode(),
        dockerfile.read_bytes(),
    )
    if n != 1:
        raise SystemExit(f"{dockerfile}: expected one INDEX_REVISION, found {n}")
    dockerfile.write_bytes(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name of the dataset")
    parser.add_argument("--index-dir", type=Path, default=INDEX_DIR)
    args = parser.parse_args()

    if missing := [name for name in FILES if not (args.index_dir / name).exists()]:
        raise SystemExit(f"{args.index_dir} lacks {missing}: run scripts/build_library.py first")
    with (args.index_dir / "chunks.jsonl").open(encoding="utf-8") as lines:
        chunks = [json.loads(line) for line in lines]
    if json.loads((args.index_dir / "meta.json").read_text("utf-8"))["chunks"] != len(chunks):
        raise SystemExit(f"{args.index_dir} is incomplete: run scripts/build_library.py again")

    api = HfApi(token=os.environ.get("HF_TOKEN"))
    api.create_repo(args.repo, repo_type="dataset", exist_ok=True)
    files: dict[str, bytes | str] = {name: str(args.index_dir / name) for name in FILES}
    files["README.md"] = page(PAGE.read_text("utf-8"), chunks).encode()
    commit = api.create_commit(
        repo_id=args.repo,
        repo_type="dataset",
        operations=[
            CommitOperationAdd(path_in_repo=name, path_or_fileobj=content)
            for name, content in files.items()
        ],
        commit_message=f"Index: {len(chunks)} chunks",
    )
    pin(DOCKERFILE, commit.oid)
    print(json.dumps({"repo": args.repo, "chunks": len(chunks), "revision": commit.oid}))
    print(f"Written to the Dockerfile:  ARG INDEX_REVISION={commit.oid}")


if __name__ == "__main__":
    main()
