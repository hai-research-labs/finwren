"""The questions that ask for an explanation, and the comparison of models on them."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from finsight.config import Settings
from finsight.data.companies import FINANCEBENCH_TICKERS, TRAIN_TICKERS, VAL_TICKERS
from finsight.evals.explanations import (
    Explanation,
    Written,
    grading_sheet,
    load,
    read_grades,
    scores,
    with_the_answer,
)
from finsight.paths import PROJECT_ROOT
from finsight.rag.index import Chunk, HybridIndex
from tests.helpers import HashEmbedder, ModelServer, load_script

QUESTIONS = load((PROJECT_ROOT / "docs" / "explanation-questions.tsv").read_text("utf-8"))
WHY = Explanation("why", "Why did fuel cost less?", "CSX-2025-7-8", ("lower prices",))
TRAP = Explanation("trap", "Why did sales fall?", "BRK-B-2025-7-1", ("they rose",))


def test_the_file_holds_different_questions() -> None:
    assert len({q.question for q in QUESTIONS}) == len(QUESTIONS) >= 40
    assert {q.kind for q in QUESTIONS} == {"why", "what", "trap"}
    assert all(q.points and all(p.strip() for p in q.points) for q in QUESTIONS)
    assert (WHY.ticker, TRAP.ticker) == ("CSX", "BRK-B")


def test_the_second_part_is_known_as_such() -> None:
    first = [q for q in QUESTIONS if q.part == "first"]
    assert len(first) == 42 and {q.part for q in QUESTIONS} == {"first", "second"}


def test_no_question_is_about_a_company_of_the_training_or_of_financebench() -> None:
    seen = {*TRAIN_TICKERS, *VAL_TICKERS, *FINANCEBENCH_TICKERS, *FINANCEBENCH_TICKERS.values()}
    assert "KO" in seen and not {q.ticker for q in QUESTIONS} & seen


@pytest.mark.parametrize(
    "found, passages, place",
    [
        (["a", "gold", "b", "c"], ["a", "gold", "b", "c"], 2),
        (["a", "b", "c", "d"], ["a", "b", "c", "gold"], None),
        (["a", "b", "c", "d", "gold"], ["a", "b", "c", "gold"], None),
        ([], ["gold"], None),
    ],
)
def test_the_right_passage_is_always_given(
    found: list[str], passages: list[str], place: int | None
) -> None:
    assert with_the_answer(found, "gold", 4) == (passages, place)


def sheet_of_two() -> tuple[str, dict[str, str]]:
    written = [Written(q.question, w, f"{w[0]} says") for q in (WHY, TRAP) for w in ("xx", "yy")]
    return grading_sheet([WHY, TRAP], written, {WHY.question: ["s1"], TRAP.question: ["s2"]})


def test_the_sheet_does_not_name_the_writers() -> None:
    sheet, key = sheet_of_two()
    assert sorted(key) == ["1A", "1B", "2A", "2B"] and set(key.values()) == {"xx", "yy"}
    assert "xx" not in sheet and "yy" not in sheet
    assert "Needed: lower prices" in sheet and "[Source 1]\ns2" in sheet
    assert sheet_of_two() == (sheet, key)
    many = [Explanation("why", str(n), "A-2025-7-1", ("p",)) for n in range(20)]
    answers = [Written(q.question, w, "") for q in many for w in ("x", "y")]
    _, mixed = grading_sheet(many, answers, {q.question: [] for q in many})
    assert {mixed[f"{n}A"] for n in range(1, 21)} == {"x", "y"}


@pytest.mark.parametrize(
    "text, fault",
    [
        ("1A\tfull", "no grade for 3 answers"),
        ("1A\tgood", "cannot be read"),
        ("9A\tfull", "cannot be read"),
        ("1A\tfull\n1A\tpart", "cannot be read"),
    ],
)
def test_grades_are_complete_or_not_counted(text: str, fault: str) -> None:
    with pytest.raises(ValueError, match=fault):
        read_grades(text, sheet_of_two()[1])


def test_the_scores_count_traps_apart_and_compare_pairs() -> None:
    key = {"1A": "xx", "1B": "yy", "2A": "yy", "2B": "xx"}
    grades = read_grades("# remark\n1A\tfull\tgood\n1B\tnone\n2A\tfull\n2B\twrong\n", key)
    assert scores([WHY, TRAP], grades, key) == [
        "xx: 1 full, 0 part, 0 none, 0 wrong of 1; traps 0 of 1 right",
        "yy: 0 full, 0 part, 1 none, 0 wrong of 1; traps 1 of 1 right",
        "full only from xx: 1; only from yy: 1; p = 1.000",
    ]


def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str, *more: str) -> None:
    script = load_script("eval_explanations")
    settings = Settings(help_api_key="k", openrouter_url=url, ollama_url=url)  # type: ignore[arg-type]
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    monkeypatch.setattr(script, "DATA_DIR", tmp_path)
    monkeypatch.setattr(script, "INDEX_DIR", tmp_path / "index")
    monkeypatch.setattr("finsight.rag.index.FastEmbedder", HashEmbedder)
    monkeypatch.setattr(sys, "argv", ["eval_explanations", "--run-name", "r", *more])
    script.main()


def answer(body: dict[str, Any]) -> dict[str, Any]:
    if "prompt" in body:  # Ollama
        return {"response": "small", "prompt_eval_count": 9, "eval_count": 1}
    return {"model": "a/b", "choices": [{"message": {"content": "large"}}], "usage": {"cost": 0.01}}


def build_index(tmp_path: Path) -> None:
    chunks = [
        Chunk(i, i.rsplit("-", 3)[0], "Some Company", 2026, "Item 7", f"passage {i}")
        for i in dict.fromkeys(q.passage for q in QUESTIONS)
    ]
    HybridIndex.build(chunks, HashEmbedder()).save(tmp_path / "index")


def test_every_model_gets_the_same_passages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build_index(tmp_path)
    with ModelServer(answer=answer) as server:
        run(monkeypatch, tmp_path, server.url, "--limit", "2")
        assert len(server.requests) == 8
        gold = f"passage {QUESTIONS[0].passage}"
        about = [str(b) for _, _, b in server.requests if QUESTIONS[0].question in str(b)]
        assert len(about) == 4 and all(gold in b for b in about)
        run(monkeypatch, tmp_path, server.url, "--limit", "2")  # everything is there already
        assert len(server.requests) == 8
    folder = tmp_path / "eval" / "r"
    key = json.loads((folder / "key.json").read_text("utf-8"))
    assert len(key) == 8 and len(set(key.values())) == 4
    assert "0.0200 USD" in capsys.readouterr().out

    (folder / "grades.tsv").write_text("\n".join(f"{a}\tfull" for a in key), "utf-8")
    run(monkeypatch, tmp_path, "http://unused", "--limit", "2", "--score")
    assert "original, text prompt: 2 full" in capsys.readouterr().out


def test_a_run_that_cannot_start_says_why(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="No search index"):
        run(monkeypatch, tmp_path, "http://unused")
    build_index(tmp_path)
    with (
        ModelServer(answer=lambda b: answer(b) if "prompt" in b else {"error": {}}) as server,
        pytest.raises(SystemExit, match="Start again to go on"),
    ):
        run(monkeypatch, tmp_path, server.url, "--limit", "1")
    assert len((tmp_path / "eval" / "r" / "answers.jsonl").read_text("utf-8").splitlines()) == 3
    script = load_script("eval_explanations")
    monkeypatch.setattr(script, "get_settings", Settings)
    with pytest.raises(SystemExit, match="FINSIGHT_HELP_API_KEY"):
        script.main()
