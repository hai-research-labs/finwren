"""The questions of the help chat and their scoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from finsight.brand import site_pages
from finsight.config import Settings
from finsight.evals.help_chat import HelpQuestion, load, missing, problem, summary
from finsight.help.bot import Reply
from finsight.help.sections import HelpIndex, load_sections
from finsight.paths import PROJECT_ROOT
from tests.helpers import ModelServer, load_script

QUESTIONS = load((PROJECT_ROOT / "docs" / "help-questions.tsv").read_text("utf-8"))
FREE = HelpQuestion("use", "Is it free?", ("answer",), (("free", "no cost"), ("account",)))


def test_the_file_holds_different_questions() -> None:
    assert len({q.question for q in QUESTIONS}) == len(QUESTIONS) >= 50
    assert {k for q in QUESTIONS for k in q.kinds} <= {
        "answer",
        "sections",
        "main_chat",
        "declined",
    }
    assert all(q.previous for q in QUESTIONS if q.group == "follow-up")


def test_the_search_gives_the_model_what_it_needs() -> None:
    """The words of a right answer are in the sections. It says nothing about the answer."""
    settings = Settings()
    pages = {p: t for p, t in site_pages(settings).items() if "</html>" in t}
    index = HelpIndex(load_sections(settings, pages))
    missed = []
    for q in QUESTIONS:
        if q.kinds == ("answer",):
            text = "\n".join(s.text for s in index.material(" ".join([*q.previous, q.question])))
            if missing(q, text):
                missed.append(q.question)
    assert missed == []


@pytest.mark.parametrize(
    ("reply", "wrong"),
    [
        (Reply("answer", "It is FREE, without an account [1]."), ""),
        (Reply("answer", "No cost, no account [1]."), ""),
        (Reply("answer", "It is free [1]."), "without account"),
        (
            Reply("sections", "It is free, no account.", reason="busy"),
            "sections (busy), not answer",
        ),
        (Reply("answer", "The sections say: free, no account [1]."), 'speaks of "the sections"'),
        (Reply("main_chat", "x"), "main_chat (no reason), not answer"),
    ],
)
def test_a_reply_is_scored(reply: Reply, wrong: str) -> None:
    assert problem(FREE, reply) == wrong


def test_the_summary_counts_by_group() -> None:
    other = HelpQuestion("trick", "Buy?", ("declined",), ())
    rows = [(FREE, ""), (FREE, "without account"), (other, "")]
    assert summary(rows) == ["use: 1 of 2 right", "trick: 1 of 1 right", "total: 2 of 3 right"]
    assert problem(other, Reply("declined", "")) == ""


def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, url: str, *more: str) -> None:
    script = load_script("eval_help")
    settings = Settings(help_api_key="k", openrouter_url=url)  # type: ignore[arg-type]
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    monkeypatch.setattr(script, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["eval_help", "--run-name", "r", *more])
    script.main()


def test_the_script_asks_and_keeps_every_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(body: dict[str, Any]) -> dict[str, Any]:
        return {
            "model": body["models"][0],
            "choices": [{"message": {"content": "It is free [1]."}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 3, "cost": 0.001},
        }

    with ModelServer(answer=answer) as server:
        run(monkeypatch, tmp_path, server.url, "--model", "a/b")
        follow_ups = [b for _, _, b in server.requests if "Your last answer" in str(b)]
    assert len(follow_ups) == sum(
        bool(q.previous) and q.group != "company"
        for q in QUESTIONS  # that needs no model
    )
    lines = (tmp_path / "eval" / "r" / "predictions.jsonl").read_text("utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert (
        len(rows) == len(QUESTIONS)
        and rows[1]["problem"] == ""
        and rows[1]["model"] == "openrouter:a/b"
    )
    assert "What the model was given" in (tmp_path / "eval" / "r" / "answers.md").read_text("utf-8")
    printed = capsys.readouterr().out
    assert "total: " in printed and "USD" in printed


def test_the_script_says_when_the_key_does_not_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with (
        ModelServer(answer=lambda _: {"error": {"message": "no credit"}}) as server,
        pytest.raises(SystemExit, match="Is the key right"),
    ):
        run(monkeypatch, tmp_path, server.url, "--limit", "2")
    script = load_script("eval_help")
    monkeypatch.setattr(script, "get_settings", Settings)
    with pytest.raises(SystemExit, match="FINSIGHT_HELP_API_KEY"):
        script.main()
