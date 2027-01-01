"""Multi-year questions answered from SEC XBRL company facts."""

from __future__ import annotations

from typing import Any

import pytest

from finsight.llm import FakeLLM
from finsight.schemas import AskRequest
from finsight.sec.facts import METRICS
from finsight.sec.series import SeriesLookup, annual_values, certain_value
from finsight.service import AnswerService


def row(val: float, end: str, filed: str, accn: str, start: str | None = "auto") -> dict[str, Any]:
    if start == "auto":
        start = f"{int(end[:4]) - 1}{end[4:]}"
    r = {"val": val, "end": end, "filed": filed, "accn": accn, "form": "10-K"}
    if start:
        r["start"] = start
    return r


FACTS: dict[str, Any] = {
    "cik": 104169,
    "facts": {
        "us-gaap": {
            "Revenues": {
                "units": {
                    "USD": [
                        row(500e9, "2018-01-31", "2018-03-30", "0000104169-18-000028"),
                        # The same year restated in the next report: the original wins.
                        row(501e9, "2018-01-31", "2019-03-28", "0000104169-19-000016"),
                        row(514e9, "2019-01-31", "2019-03-28", "0000104169-19-000016"),
                        # A quarter, not a fiscal year: ignored.
                        row(130e9, "2019-01-31", "2019-03-28", "x", start="2018-11-01"),
                    ]
                }
            },
            # The company switched tags in 2020.
            "RevenueFromContractWithCustomerExcludingAssessedTax": {
                "units": {"USD": [row(524e9, "2020-01-31", "2020-03-20", "0000104169-20-000011")]}
            },
        }
    },
}


@pytest.mark.parametrize(
    ("question", "key"),
    [
        ("Walmart's total revenue from 2018 to 2026", "revenue"),
        ("walmart net sales 2018 to 2022", "revenue"),
        ("walmart profit over the years 2018 to 2022", "net_income"),
        ("walmart gross profit 2018 and 2022", "gross_profit"),
        ("total current assets of Walmart, 2018 to 2022", "current_assets"),
        ("walmart cash from operating activities 2018-2022", "operating_cash_flow"),
        ("walmart cost of sales 2018 to 2022", "cogs"),  # was read as sales
        ("walmart R&D 2018 to 2022", "rnd"),
        ("walmart dividends 2018 to 2022", "dividends"),
        ("show me how walmart revenue developed from 2018 to 2022", "revenue"),
        ("plot walmart capex for each year between 2018 and 2022", "capex"),
        ("can u explain revenue of walmart in 2018", "revenue"),
        # A part of the company, or another item: not the company's total.
        ("walmart e-commerce sales 2018 to 2022", None),
        ("walmart revenue in China 2018 to 2022", None),
        ("walmart US net income 2018 to 2022", None),
        ("walmart deferred revenue 2018 to 2022", None),
        ("walmart total debt and cash 2018 to 2022", None),
        ("walmart dividends per share 2018 to 2022", None),
        ("why did walmart revenue fall from 2018 to 2019", None),
        ("walmart gross margin 2018 to 2022", None),  # a ratio, left to the model
        ("walmart revenue growth 2018 to 2022", None),
        ("walmart risk factors 2018 to 2022", None),
    ],
)
def test_item_over_years(question: str, key: str | None) -> None:
    held = {"WMT": {2026}}  # so that 2018 is not covered by a report
    query = SeriesLookup(FakeEdgar, lambda: {"WMT": "Walmart Inc."}, lambda: held).match(question)
    assert (query.metric_key if query else None) == key


def test_annual_values_original_report_tag_switch_and_gaps() -> None:
    points = annual_values(FACTS, METRICS["revenue"], range(2018, 2022))
    assert [p.value_usd for p in points] == [500e9, 514e9, 524e9, None]
    assert points[0].filing_url == (
        "https://www.sec.gov/Archives/edgar/data/104169/000010416918000028/"
    )
    assert points[0].filed == "2018-03-30"


class FakeEdgar:
    calls = 0

    def lookup(self, ticker: str) -> tuple[int, str]:
        return 104169, "Walmart Inc."

    def company_facts(self, cik: int) -> dict[str, Any]:
        FakeEdgar.calls += 1
        return FACTS


class Broken(FakeEdgar):
    def company_facts(self, cik: int) -> dict[str, Any]:
        raise RuntimeError("SEC down")


def lookup(edgar: type[FakeEdgar] = FakeEdgar) -> SeriesLookup:
    return SeriesLookup(edgar, lambda: {"WMT": "Walmart Inc.", "AAPL": "Apple Inc."})


def test_match_needs_one_known_company() -> None:
    s = lookup()
    q = s.match("What was Walmart's total revenue from 2018 to 2021?")
    assert q is not None
    assert (q.ticker, q.metric_key, q.years) == ("WMT", "revenue", (2018, 2019, 2020, 2021))
    assert s.match("Revenue of Walmart and Apple from 2018 to 2021") is None
    assert s.match("Revenue of Nike from 2018 to 2021") is None


def test_one_year_not_held_is_answered_from_sec_figures() -> None:
    held = {"WMT": {2026}, "AAPL": {2026}}
    s = SeriesLookup(FakeEdgar, lambda: {"WMT": "Walmart Inc.", "AAPL": "Apple Inc."}, lambda: held)
    q = s.match("apple revenue in 2017")
    assert q is not None and (q.ticker, q.years) == ("AAPL", (2017,))
    # The FY2026 report covers 2026 and 2025: those go to the report, as before.
    assert s.match("apple revenue in 2025") is None
    assert s.match("apple revenue in 2026") is None
    assert s.match("Apple's gross margin in 2017") is None  # not a single XBRL item
    assert lookup().match("apple revenue in 2017") is None  # no year list: off


def test_since_reaches_to_the_last_year_filed() -> None:
    s = lookup()
    last = s.latest_filed("WMT")
    assert last is not None
    question = f"Walmart revenue since {last - 2}"
    assert s.up_to_last_filed(question) == f"Walmart revenue from {last - 2} to {last}"
    # Since the last year itself: that year, and nothing that could have changed.
    assert s.up_to_last_filed(f"Walmart revenue since {last}") == f"Walmart revenue in {last}"
    # A year to come, no company, and no "since": nothing to add.
    for other in (
        f"Walmart revenue growth since {last}",
        f"Walmart revenue since {last + 1}",
        "Nike revenue since 2018",
        "Walmart revenue in 2018",
    ):
        assert s.up_to_last_filed(other) == other


def test_only_a_question_with_since_asks_the_sec_for_its_last_year() -> None:
    s = lookup(Broken)
    assert s.up_to_last_filed("Walmart revenue in 2018") == "Walmart revenue in 2018"
    with pytest.raises(RuntimeError):
        s.up_to_last_filed("Walmart revenue since 2018")


def test_facts_are_cached() -> None:
    s = lookup()
    FakeEdgar.calls = 0
    q = s.match("Walmart revenue 2018 to 2021")
    assert q is not None
    s.fetch(q)
    s.fetch(q)
    assert FakeEdgar.calls == 1


def test_service_answers_a_range_without_the_model() -> None:
    llm = FakeLLM(reply="should not be called")
    service = AnswerService(llm, series=lookup())
    result = service.answer(
        AskRequest(question="What was Walmart's total revenue from 2018 to 2021?")
    )
    assert not result.refused and result.series is not None
    assert "FY2018 (ended January 31, 2018): $500,000 million" in result.answer
    assert "FY2021: not reported in a 10-K" in result.answer
    assert result.trace is not None
    assert [s.name for s in result.trace.steps] == ["input checks", "SEC figures"]


def test_a_list_of_years_gives_those_years_and_says_which_are_missing() -> None:
    service = AnswerService(FakeLLM(reply="should not be called"), series=lookup())
    result = service.answer(AskRequest(question="Walmart's total revenue in fiscal 2001 ans 2020?"))
    assert result.series is not None
    assert [p.fiscal_year for p in result.series.points] == [2001, 2020]
    assert "fiscal 2001 and 2020" in result.answer
    assert "FY2001: not available: the SEC's figure data starts around 2009" in result.answer
    assert "FY2020 (ended January 31, 2020): $524,000 million" in result.answer


def test_service_falls_back_when_the_sec_is_unreachable() -> None:
    service = AnswerService(FakeLLM(), series=lookup(Broken))
    result = service.answer(
        AskRequest(question="What was Walmart's total revenue from 2018 to 2021?")
    )
    assert result.series is None
    assert result.trace is not None
    steps = {s.name: s for s in result.trace.steps}
    assert steps["SEC figures"].ok is False


@pytest.mark.parametrize(
    ("question", "choice"),
    [
        ("Walmart 2024 net sales", "Walmart 2022 net sales"),
        ("Walmart revenue growth in FY24", "Walmart revenue growth in 2022"),
        ("Walmart revenue growth from 2023 to 2024", "Walmart revenue growth from 2021 to 2022"),
        ("Walmart revenue from 2025 to 2026", "Walmart revenue from 2021 to 2022"),
    ],
)
def test_a_year_without_a_report_yet_is_named_and_the_latest_offered(
    question: str, choice: str
) -> None:
    llm = FakeLLM(reply="should not be called")
    service = AnswerService(llm, series=held_lookup(FakeEdgar))
    result = service.answer(AskRequest(question=question))
    assert result.reason == "not_filed" and result.verification is None and llm.calls == []
    assert "no annual report (10-K) of Walmart Inc. for fiscal 202" in result.answer
    assert result.answer.endswith("The latest one I found is for fiscal 2022.")
    assert result.suggestions == [choice]


@pytest.mark.parametrize(
    "question",
    [
        "How much debt of Walmart is due in 2028?",
        "What does Walmart expect for 2027?",
        "What was Walmart's net income in 2022?",
    ],
)
def test_a_later_year_can_be_meant(question: str) -> None:
    service = AnswerService(FakeLLM(reply="no"), series=held_lookup(FakeEdgar))
    assert service.answer(AskRequest(question=question)).reason != "not_filed"


def test_without_sec_data_a_later_year_is_searched_in_the_reports() -> None:
    service = AnswerService(FakeLLM(reply="no"), series=held_lookup(Broken))
    result = service.answer(AskRequest(question="Walmart 2024 net sales"))
    assert result.reason == "no_sources"


def held_lookup(edgar: type[FakeEdgar]) -> SeriesLookup:
    return SeriesLookup(edgar, lambda: {"WMT": "Walmart Inc."}, lambda: {"WMT": {2021, 2022}})


@pytest.mark.parametrize(
    ("question", "found"),
    [
        ("What was Walmart's total revenue in fiscal 2019?", "$514,000 million"),
        ("walmart sales fy2020", "$524,000 million"),
        ("Explain Walmart's revenue in 2019", None),  # wants words
        ("Compare Walmart's revenue in 2019", None),
        ("Walmart revenue in China in 2019", None),
        ("Walmart adjusted revenue 2019", None),
        ("Walmart revenue", None),  # no year
        ("Walmart's gross margin in 2019", None),
        ("Walmart net income 2019", None),  # not in the SEC data of this test
        ("Walmart and Apple revenue 2019", None),
        ("Walmart revenue " + "in 2019 " * 100, "$514,000 million"),
    ],
)
def test_one_year_of_a_report_that_is_held_comes_from_the_filed_data(
    question: str, found: str | None
) -> None:
    held = {"WMT": {2019, 2020}}
    series = SeriesLookup(
        FakeEdgar, lambda: {"WMT": "Walmart Inc.", "AAPL": "Apple Inc."}, lambda: held
    )
    llm = FakeLLM(reply="no")
    result = AnswerService(llm, series=series).answer(AskRequest(question=question))
    assert (result.series is not None) is (found is not None), result.answer
    if found:
        assert found in result.answer and result.verification == "sec_verified"
        assert llm.calls == []


@pytest.mark.parametrize(
    ("key", "tags"),
    [
        # Sales beside a total with membership fees: the words of the report decide.
        ("revenue", {"Revenues": 514e9, "SalesRevenueNet": 510e9}),
        # All receivables, which is more than "accounts receivable".
        ("accounts_receivable", {"ReceivablesNetCurrent": 6e9}),
        ("accounts_receivable", {}),
    ],
)
def test_the_report_is_read_when_the_filed_figure_leaves_a_doubt(
    key: str, tags: dict[str, float]
) -> None:
    facts = {
        "cik": 1,
        "facts": {
            "us-gaap": {
                tag: {"units": {"USD": [row(value, "2019-01-31", "2019-03-28", "x")]}}
                for tag, value in tags.items()
            }
        },
    }
    assert certain_value(facts, METRICS[key], 2019) is False
    assert certain_value(FACTS, METRICS["revenue"], 2019) is True
    assert certain_value(FACTS, METRICS["revenue"], 2035) is False
