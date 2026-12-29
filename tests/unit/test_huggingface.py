"""The pages on Hugging Face (docs/huggingface) and the scripts that publish them."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from huggingface_hub import metadata_load

from finsight.paths import PROJECT_ROOT
from finsight.prompts import SHOW_WORK_PROMPT, build_messages, render_gemma4
from tests.helpers import load_script

PAGES = PROJECT_ROOT / "docs" / "huggingface"
publish = load_script("publish_index")
CHUNKS = [
    {"ticker": "KO", "fiscal_year": 2021, "text": "a"},
    {"ticker": "KO", "fiscal_year": 2022, "text": "b"},
    {"ticker": "KO", "fiscal_year": 2022, "text": "c"},
    {"ticker": "PEP", "fiscal_year": 2015, "text": "d"},
]


@pytest.fixture
def index(tmp_path: Path) -> Path:
    folder = tmp_path / "index"
    folder.mkdir()
    lines = "".join(json.dumps(c) + "\n" for c in CHUNKS)
    (folder / "chunks.jsonl").write_text(lines, "utf-8")
    (folder / "embeddings.npy").write_bytes(b"vectors")
    (folder / "meta.json").write_text(json.dumps({"chunks": len(CHUNKS)}), "utf-8")
    return folder


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stands in for Hugging Face, and a copy for the Dockerfile."""
    uploaded: dict[str, Any] = {}

    class Api:
        def __init__(self, token: str | None = None) -> None: ...

        def create_repo(self, *args: object, **kwargs: object) -> None: ...

        def create_commit(self, operations: list[Any], **kwargs: object) -> SimpleNamespace:
            uploaded.update({op.path_in_repo: op.path_or_fileobj for op in operations})
            return SimpleNamespace(oid="abc123")

    copy = tmp_path / "Dockerfile"
    copy.write_bytes((PROJECT_ROOT / "Dockerfile").read_bytes())
    monkeypatch.setattr(publish, "HfApi", Api)
    monkeypatch.setattr(publish, "DOCKERFILE", copy)
    return uploaded


def _run(index: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["publish_index.py", "--repo", "someone/index", "--index-dir", str(index)]
    monkeypatch.setattr("sys.argv", argv)
    publish.main()


@pytest.mark.parametrize("name", ["model", "index", "experiments"])
def test_every_page_has_the_settings_that_hugging_face_reads(name: str) -> None:
    settings = metadata_load(PAGES / f"{name}.md")
    assert settings and settings["license"] and settings["language"] == ["en"]
    assert {"finance", "sec", "10-k"} <= set(settings["tags"])


def test_the_model_page_gives_the_prompt_that_the_app_sends() -> None:
    code = (PAGES / "model.md").read_text("utf-8").split("```python\n")[1].split("```")[0]
    names: dict[str, Any] = {}
    exec(code.split("body = ")[0], names)  # our own page, up to the request
    assert names["SYSTEM"] == SHOW_WORK_PROMPT
    messages = build_messages(names["question"], names["passages"], answer_format="show_work")
    assert names["prompt"] == render_gemma4(messages)


def test_the_index_goes_up_with_its_own_counts_and_is_pinned(
    index: Path, hub: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = publish.DOCKERFILE.read_bytes()
    _run(index, monkeypatch)
    assert set(hub) == {"chunks.jsonl", "embeddings.npy", "meta.json", "README.md"}
    text = " ".join(hub["README.md"].decode().split())
    assert "holds 4 passages from 3 reports of 2 companies, for fiscal years 2015 to 2022" in text
    assert "{{" not in text
    after = publish.DOCKERFILE.read_bytes()
    assert after == re.sub(rb"INDEX_REVISION=\w+", b"INDEX_REVISION=abc123", before)


@pytest.mark.parametrize("fault", ["a file is missing", "passages are missing"])
def test_an_incomplete_index_is_not_published(
    index: Path, hub: dict[str, Any], monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    if fault == "a file is missing":
        (index / "embeddings.npy").unlink()
    else:
        (index / "chunks.jsonl").write_text(json.dumps(CHUNKS[0]) + "\n", "utf-8")
    before = publish.DOCKERFILE.read_bytes()
    with pytest.raises(SystemExit, match="build_library"):
        _run(index, monkeypatch)
    assert hub == {} and publish.DOCKERFILE.read_bytes() == before


def test_a_dockerfile_without_the_line_is_reported(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_bytes(b"FROM scratch\n")
    with pytest.raises(SystemExit, match="INDEX_REVISION"):
        publish.pin(tmp_path / "Dockerfile", "abc123")


def test_the_experiments_get_their_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    script = load_script("build_experiments")
    given: list[Any] = []

    def build(*args: object) -> dict[str, dict[str, Any]]:
        given.extend(args)
        return {"files": {}}

    monkeypatch.setattr(script, "build", build)
    monkeypatch.setattr("sys.argv", ["build_experiments.py", "--out", str(tmp_path)])
    script.main()
    assert given[-1] == (PAGES / "experiments.md").read_text("utf-8")
