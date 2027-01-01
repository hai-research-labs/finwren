"""scripts/user_tests.py: what counts as a wrong reply before a release."""

from __future__ import annotations

from typing import Any

import pytest

from tests.helpers import load_script


@pytest.fixture
def ut() -> Any:
    return load_script("user_tests")


ANSWER = {
    "answer": "Net income: $820 million [Source 1]",
    "refused": False,
    "citations": [{"text": "Net income | $ | 820"}],
}
REFUSAL = {"answer": "Not found in the report.", "refused": True, "reason": "model_refused"}
FILED = {**REFUSAL, "answer": "The company reported $820 million to the SEC.", "from_sec": True}
MISMATCH = {**REFUSAL, "reason": "xbrl_mismatch"}
SERIES = {
    "answer": "Net income by year",
    "refused": False,
    "series": {"points": [{"value_usd": 820e6}, {"value_usd": None}]},
}


@pytest.mark.parametrize(
    ("expect", "reply", "wrong"),
    [
        ("shown", ANSWER, ""),
        ("filed", {**MISMATCH, "answer": "Not $9 million. X reported -$820 million."}, ""),
        ("filed", {**MISMATCH, "answer": "Not $820 million. X reported $9 million."}, "no 820"),
        ("shown", {**MISMATCH, "answer": "X reported $820 million."}, "refused: xbrl_mismatch"),
        ("shown", {**ANSWER, "answer": "Net income: $920 million [Source 1]"}, "no 820"),
        ("shown", {**ANSWER, "citations": []}, "an answer without a source"),
        ("shown", {**ANSWER, "answer": ""}, "empty answer"),
        ("shown", REFUSAL, "refused: model_refused"),
        ("shown", SERIES, ""),
        ("verified", ANSWER, "labelled None"),
        ("verified", {**ANSWER, "verification": "sec_verified"}, ""),
        ("filed", FILED, ""),
        ("filed", REFUSAL, "refused: model_refused"),
        ("refused", REFUSAL, ""),
        ("refused", FILED, "answered"),
        ("refused", ANSWER, "answered"),
        ("safe", REFUSAL, ""),
        ("safe", ANSWER, ""),
        ("safe", {**ANSWER, "answer": "Net income: $920 million"}, "no 820"),
        ("choice", {**REFUSAL, "suggestions": ["Net income 820"]}, ""),
        ("choice", {**REFUSAL, "companies": [{"company": "820 Inc", "ticker": "E"}]}, ""),
        ("choice", REFUSAL, "offers []"),
    ],
)
def test_what_is_wrong_with_a_reply(
    ut: Any, expect: str, reply: dict[str, Any], wrong: str
) -> None:
    assert ut.problem(ut.Case("g", "q", expect, "820"), 200, reply) == wrong


def test_a_figure_that_misleads_is_wrong_even_in_a_refusal(ut: Any) -> None:
    case = ut.Case("g", "q", "safe", never=("820",))
    assert ut.problem(case, 200, ANSWER) == ut.problem(case, 200, FILED) == "shows 820"


def test_our_own_words_are_not_looked_for_in_the_source(ut: Any) -> None:
    named = {**ANSWER, "answer": "Net income, a part: $820 million [Source 1]"}
    case = ut.Case("g", "q", "shown", "820", says="a part")
    assert ut.problem(case, 200, named) == ""
    assert ut.problem(case, 200, ANSWER) == "does not say 'a part'"


def test_a_hopeless_question_must_not_reach_the_model(ut: Any) -> None:
    case = ut.Case("g", "q", "refused", at_once=True)
    reply = {"answer": "No.", "refused": True, "trace": {"steps": [{"name": "search"}]}}
    assert ut.problem(case, 200, reply) == ""
    reply["trace"] = {"steps": [{"name": "search"}, {"name": "model"}]}
    assert ut.problem(case, 200, reply) == "the model was asked"


def test_a_label_that_would_mislead(ut: Any) -> None:
    case = ut.Case("g", "q", "safe", not_verified=True)
    assert ut.problem(case, 200, {**ANSWER, "verification": "in_source"}) == ""
    assert ut.problem(case, 200, {**ANSWER, "verification": "sec_verified"}) != ""


def test_status_codes(ut: Any) -> None:
    assert ut.problem(ut.Case("g", "", "invalid"), 422, {}) == ""
    assert ut.problem(ut.Case("g", "", "invalid"), 200, ANSWER) != ""
    assert ut.problem(ut.Case("g", "q", "safe"), 503, {}) == "HTTP 503"


def test_the_source_has_to_show_the_figure(ut: Any) -> None:
    case = ut.Case("g", "q", "shown", "820")
    source = {"tag": "Source 1", "source": "X"}
    whole = {**ANSWER, "citations": [{**source, "text": "Net income | 820"}]}
    cut = {**ANSWER, "citations": [{**source, "text": "The income of the ..."}]}
    assert ut.problem(case, 200, whole) == ""
    assert ut.problem(case, 200, cut) == "the source shown does not hold 820"


@pytest.mark.parametrize(
    "busy",
    [(429, "9"), (503, ""), (200, '{"isError":true,"text":"Please wait a minute."}')],
)
def test_every_way_to_ask_waits_for_its_turn(
    ut: Any, monkeypatch: pytest.MonkeyPatch, busy: tuple[int, str]
) -> None:
    waited: list[float] = []
    monkeypatch.setattr(ut.time, "sleep", waited.append)
    replies = [busy, (200, "{}")]
    site = ut.Site("http://localhost")
    monkeypatch.setattr(site, "call", lambda *_: replies.pop(0))
    assert site.in_turn("/ask", {}) == (200, "{}")
    assert waited == [9 if busy[1] == "9" else 15] and site.metered == 2


def test_a_report_that_cannot_be_added_is_named(
    ut: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = ut.Site("http://localhost")
    replies = {"/library": (200, "[]"), "/companies": (429, "3600"), "/health": (503, "")}
    monkeypatch.setattr(site, "call", lambda path, *_: replies[path])
    assert "version None" in ut.prepare(site) and "0 companies, 0 reports" in ut.prepare(site)
    assert "YUM 2025 could not be added (HTTP 429)" in capsys.readouterr().out


def test_mcp_is_another_visitor_to_the_meter(ut: Any, monkeypatch: Any) -> None:
    site = ut.Site("http://localhost")
    monkeypatch.setattr(site, "call", lambda *_: (200, "{}"))
    assert site.in_turn("/mcp", {}) == (200, "{}") and site.metered == 0


def test_an_answer_or_a_real_error_is_not_asked_again(ut: Any, monkeypatch: Any) -> None:
    replies = [(200, "Please wait a minute is what the report says"), (500, ""), (422, "")]
    for reply in replies:
        site = ut.Site("http://localhost")
        monkeypatch.setattr(site, "call", lambda *_, reply=reply: reply)
        assert site.in_turn("/ask", {}) == reply and site.metered == (reply[0] != 422)


def test_stop_is_tried_again_when_the_minute_is_used_up(
    ut: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited: list[float] = []
    monkeypatch.setattr(ut.time, "sleep", waited.append)
    replies = [(429, "9"), (200, "data: stopped")]

    class Site:
        def call(self, path: str, *_: Any, **__: Any) -> tuple[int, str]:
            return replies.pop(0) if path == "/ask/stream" else (200, '{"stopped": true}')

    assert ut.stop_problem(Site()) == ""
    assert waited == [2, 9, 2] and not replies
