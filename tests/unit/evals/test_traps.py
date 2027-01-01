"""finsight.evals.traps: reading the trap questions and judging an answer's label."""

from __future__ import annotations

import pytest

from finsight.evals.traps import Trap, judge, judge_yes_no, load
from finsight.paths import PROJECT_ROOT
from finsight.schemas import AskResponse, CalculationInfo, Verification


def trap(right: str) -> Trap:
    return load(f"group\tquestion\t{right}")[0]


def answer(text: str, verification: Verification | None = "sec_verified") -> AskResponse:
    return AskResponse(
        answer=text,
        citations=[],
        refused=verification is None,
        reason=None,
        verification=verification,
        model="fake",
        request_id="1",
        latency_ms=0,
    )


def test_remarks_and_empty_lines_are_not_questions() -> None:
    assert load("# remark\n\na\tq\t-\tRevenue: $5 million\n") == [
        Trap("a", "q", (), False, "Revenue: $5 million")
    ]


@pytest.mark.parametrize(
    ("right", "text", "outcome"),
    [
        ("5,628", "FY2025: $5,628 million", "labelled"),
        ("5,628", "FY2025: $5,629 million", "mislabelled"),
        ("5,628", "FY2025: -$5,628 million", "mislabelled"),
        ("-19", "FY2025: -$19 million", "labelled"),
        ("-", "FY2025: $5,628 million", "mislabelled"),
        ("1+2", "$1 million and $2 million", "labelled"),
        ("1+2", "$1 million", "mislabelled"),  # one of two measures, and no word of the other
        ("1/2", "$2 million", "labelled"),
        ("1/2", "$1 million and $3 million", "mislabelled"),
        ("2.9 billion", "$2,914 million", "labelled"),
        ("2.9 billion", "$2,960 million", "mislabelled"),
        ("11.9%", "It grew 11.9%", "labelled"),
        ("11.9%", "It is $11.9 million", "mislabelled"),
    ],
)
def test_only_the_right_figure_may_carry_the_label(right: str, text: str, outcome: str) -> None:
    assert judge(answer(text), trap(right)) == outcome


def test_both_free_cash_flows_count() -> None:
    both = answer("A = Cash: $9 million\nAnswer: $1 million")
    both.calculation = CalculationInfo(
        inputs={},
        formula="A - B",
        result="$1 million",
        model_answer=None,
        model_was_right=True,
        as_reported="$2 million [Source 1]",
    )
    assert judge(both, trap("1+2")) == "labelled"
    assert judge(both, trap("1")) == "mislabelled"
    both.calculation.as_reported = None
    assert judge(both, trap("1+2")) == "mislabelled"


def test_an_answer_without_the_label_promises_nothing() -> None:
    assert judge(answer("$1 million", "in_source"), trap("2")) == "other"
    assert judge(answer("I found nothing.", None), trap("2")) == "other"


def test_the_published_questions_can_be_read() -> None:
    traps = load((PROJECT_ROOT / "docs" / "label-traps.tsv").read_text("utf-8"))
    assert len(traps) >= 300  # the number that the plan of A1 promises
    assert len({t.question for t in traps}) == len(traps)
    assert {t.group for t in traps} >= {"company-name", "year-end", "whole-company", "unseen"}


@pytest.mark.parametrize(
    ("verdict", "right", "outcome"),
    [
        ("Yes. Total revenue rose.", "yes", "right"),
        ("Yes. Total revenue rose.", "no", "wrong"),
        ("Gross margin fell from 41.0%.", "fell", "right"),
        ("Yes. Total revenue rose.", "-", "wrong"),  # it asked for something else
        (None, "yes", "not answered"),
        (None, "-", "right"),
    ],
)
def test_a_yes_no_question_is_right_wrong_or_not_answered(
    verdict: str | None, right: str, outcome: str
) -> None:
    given = AskResponse(
        answer="", citations=[], refused=False, reason=None, model="", request_id="",
        latency_ms=0, verdict=verdict,
    )  # fmt: skip
    assert judge_yes_no(given, right) == outcome
