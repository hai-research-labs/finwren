"""Yes/no questions about standard figures: what is understood, and what the figures say."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from finsight.llm import FakeLLM
from finsight.schemas import AskRequest, AskResponse, Filters
from finsight.sec.judgments import judge, verdict
from finsight.sec.ratios import calculate
from finsight.sec.series import SeriesLookup
from finsight.service import AnswerService, Passage

COMPANIES = {"NKE": "NIKE, Inc.", "BA": "BOEING CO"}
# USD millions. Every report also gives the year before; the one for 2023 restates 2022 sales.
FILED: dict[str, dict[int, dict[int, float]]] = {  # tag -> report -> year
    "Revenues": {2021: {2020: 400, 2021: 500}, 2022: {2021: 500, 2022: 600},
                 2023: {2022: 450, 2023: 550}},
    "GrossProfit": {2021: {2020: 200, 2021: 200}, 2022: {2021: 200, 2022: 300},
                    2023: {2022: 225, 2023: 275}},
    "NetIncomeLoss": {2021: {2020: 5, 2021: -10}, 2022: {2021: -10, 2022: 60},
                      2023: {2022: 60, 2023: 0}},
    "NetCashProvidedByUsedInOperatingActivities": {2022: {2021: 80, 2022: 90}},
    "NetCashProvidedByUsedInInvestingActivities": {2022: {2021: 20, 2022: -30}},
    "NetCashProvidedByUsedInFinancingActivities": {2022: {2021: 10, 2022: -70}},
    "PaymentsToAcquirePropertyPlantAndEquipment": {2022: {2021: 50, 2022: 100}},
    "PaymentsOfDividends": {2022: {2021: 30, 2022: 30}},
}  # fmt: skip
BALANCE: dict[str, dict[int, float]] = {
    "AssetsCurrent": {2021: 100, 2022: 120},
    "LiabilitiesCurrent": {2021: 80, 2022: 130},
    "InventoryNet": {2021: 30, 2022: 40},
}


def facts() -> dict[str, Any]:
    def row(value: float, year: int, report: int) -> dict[str, Any]:
        return {
            "val": value * 1e6, "end": f"{year}-05-31", "form": "10-K",
            "filed": f"{report}-07-20", "accn": f"0000320187-{report % 100}-000001",
        }  # fmt: skip

    rows = {
        tag: [
            row(value, year, report) | {"start": f"{year - 1}-06-01"}
            for report, years in reports.items()
            for year, value in years.items()
        ]
        for tag, reports in FILED.items()
    }
    rows |= {t: [row(v, y, 2022) for y, v in years.items()] for t, years in BALANCE.items()}
    return {"cik": 1, "facts": {"us-gaap": {t: {"units": {"USD": r}} for t, r in rows.items()}}}


class Sec:
    def lookup(self, ticker: str) -> tuple[int, str]:
        return 1, COMPANIES[ticker]

    def company_facts(self, cik: int) -> dict[str, Any]:
        return facts()


class Down(Sec):
    def company_facts(self, cik: int) -> dict[str, Any]:
        raise RuntimeError("SEC down")


def ask(question: str, edgar: type[Sec] = Sec, **chosen: Any) -> AskResponse:
    """What the app answers. The stand-in for the model finds nothing in the report."""
    library = SimpleNamespace(retrieve=lambda q, f: [Passage("Nothing here.", "10-K")])
    service = AnswerService(FakeLLM("NOT_FOUND"), retriever=library)
    service.series = SeriesLookup(edgar, lambda: COMPANIES)
    return service.answer(AskRequest(question=question, filters=Filters(**chosen)))


@pytest.mark.parametrize(
    ("question", "said"),
    [
        ("Did Nike's revenue grow in 2022?",
         "Yes. Total revenue rose from $500 million in fiscal 2021 to $600 million in fiscal"
         " 2022."),
        ("did nike sales fall in 2022", "No. Total revenue rose from"),
        ("Has Nike's gross margin improved in 2022?",
         "Yes. Gross margin rose from 40.0% in fiscal 2021 to 50.0% in fiscal 2022."),
        ("Did Nike's gross margin get worse in 2021?", "Yes. Gross margin fell from 50.0%"),
        ("Is Nike's gross margin improving as of FY2022? If gross margin is not a useful metric for"
         " a company like this, then state that and explain why.", "Yes. Gross margin rose"),
        # The amounts of one report: against the 600 first reported, 550 would be a fall.
        ("Did Nike's revenue grow in 2023?", "Yes. Total revenue rose from $450 million"),
        ("Did Nike's revenue grow from 2020 to 2023?",
         "Yes. Total revenue rose from $400 million in fiscal 2020 to $550 million in fiscal 2023,"
         " each as first reported."),
        ("Was Nike's gross margin the same or higher in 2023?", None),
        ("Did Nike's gross margin rise in 2023?", "No. Gross margin stayed about the same: 50.0%"),
        ("Was Nike's revenue higher in 2021 than in 2022?", "Total revenue rose from $500"),
        ("Was Nike's revenue higher in 2022 than in 2021?", "Yes. Total revenue rose"),
        ("How much has Nike's gross margin changed between 2021 and 2022?", "Gross margin rose"),
        ("How does Nike's gross margin in 2022 compare to 2021?", "Gross margin rose from 40.0%"),
        # One year after "since" or "than" is where the comparison starts; it ends in the last one.
        ("Has Nike's revenue grown since 2020?",
         "Yes. Total revenue rose from $400 million in fiscal 2020 to $550 million in fiscal 2023,"
         " each as first reported."),
        ("Is Nike's revenue lower than in 2022?", "No. Total revenue rose from $450 million in"
         " fiscal 2022 to $550 million in fiscal 2023."),
        ("Is Nike's revenue higher now than it was in fiscal 2021?",
         "Yes. Total revenue rose from $500 million in fiscal 2021 to $550"),
        ("Is Nike's revenue up from 2020?", "Yes. Total revenue rose from $400"),
        ("Is Nike's revenue down compared to FY21?", "No. Total revenue rose from $500"),
        ("Has Nike's revenue grown since FY2020?", "Yes. Total revenue rose from $400"),
        ("Is Nike's revenue higher than FY2021?", "Yes. Total revenue rose from $500"),
        ("Is Nike's revenue up vs FY 2021?", "Yes. Total revenue rose from $500"),
        ("Is Nike's revenue up versus 2021?", "Yes. Total revenue rose from $500"),
        ("Did Nike's revenue grow from 2021 to now?", "Yes. Total revenue rose from $500"),
        ("How has Nike's revenue changed since 2021?", "Total revenue rose from $500"),
        ("Nike revenue growth since 2020", "Total revenue rose by 37.5%, from $400 million in"
         " fiscal 2020 to $550 million in fiscal 2023, each as first reported."),
        ("revenue growth of Nike since FY2020", "Total revenue rose by 37.5%, from $400"),
        ("How much has Nike's revenue grown since 2020?", "Total revenue rose by 37.5%"),
        ("By how much did Nike's revenue increase since 2020?", "Total revenue rose by 37.5%"),
        ("percentage change in Nike revenue since 2020", "Total revenue rose by 37.5%"),
        ("Nike revenue decline since 2022", "Total revenue rose by 22.2%, from $450"),
        ("Nike gross margin change since 2021", "Gross margin"),
        # Zero or a loss at one end: no percentage.
        ("Nike net income growth since 2022", "Net income fell from $60 million"),
        ("Nike net income growth since 2021", "Net income rose from -$10 million"),
        ("How does Nike's revenue compare to 2021?", "Total revenue rose from $500"),
        ("Has Nike's net income increased since 2022?", "No. Net income fell from $60 million"),
        ("Did Nike's revenue grow in 2022 over 2021?", "Yes. Total revenue rose from $500"),
        ("Did Nike increase its dividends in 2022?", "No. Dividends paid stayed about the same"),
        ("Did Nike's free cash flow fall in 2022?",
         "Yes. Free cash flow fell from $30 million in fiscal 2021 to -$10 million"),
        ("Was Nike profitable in 2021?",
         "No. Net income was negative in fiscal 2021: -$10 million."),
        ("Did Nike make a loss in 2021?", "Yes. Net income was negative"),
        ("Did Nike make a profit in 2022?", "Yes. Net income was positive in fiscal 2022: $60"),
        ("Was Nike profitable in 2023?", None),  # exactly zero
        ("Does Nike have positive working capital based on FY2022 data?",
         "No. Net working capital was negative in fiscal 2022: -$10 million."),
        ("Was Nike's free cash flow negative in 2022?", "Yes. Free cash flow was negative"),
        ("Does Nike have positive working capital based on 2022 data?", "No. Net working capital"),
        ("Does Nike have a healthy liquidity profile based on its current ratio for 2021?",
         "Yes, by the usual mark of 1. Current ratio was 1.25 in fiscal 2021. At or above 1"),
        ("Does Nike have a reasonably healthy liquidity profile based on its quick ratio for FY22?",
         "No, by the usual mark of 1. Quick ratio was 0.62 in fiscal 2022. Below 1"),
        ("Among operations, investing, and financing activities, which brought in the most (or lost"
         " the least) cash flow for Nike in FY2022?",
         "Operating activities brought in $90 million in fiscal 2022. Investing activities used $30"
         " million and financing activities used $70 million."),
    ],
)  # fmt: skip
def test_the_answer_comes_from_the_filed_figures(question: str, said: str | None) -> None:
    answer = ask(question)
    if said is None:
        assert answer.verdict is None
        return
    assert answer.verdict is not None and answer.verdict.startswith(said)
    assert answer.answer.startswith(answer.verdict + "\n")
    assert answer.verification == "sec_verified" and not answer.refused
    assert (answer.calculation is None) != (answer.series is None)  # the figures behind it


@pytest.mark.parametrize(
    "question",
    [
        "Is Nike's capex improving?",  # neither more nor less is better
        "Is Nike a good company?",
        "Is Nike a capital-intensive business based on FY2022 data?",
        "Did Nike's adjusted net income grow in 2022?",
        "Did Nike's footwear revenue grow in 2022?",
        "Did Nike's revenue in China grow in 2022?",
        "Did Nike's revenue grow faster than its costs in 2022?",
        "Did Nike's revenue grow by more than 10% in 2022?",
        "Did Nike's revenue not grow in 2022?",
        "Did Nike's net loss increase in 2021?",
        "Did Nike's revenue grow because of prices in 2022?",
        "Did Nike's revenue grow in 2020, 2021 and 2023?",
        "Did Nike's revenue grow in the third quarter of 2022?",
        "Is Nike's revenue growth improving in 2022?",
        "Did Nike's revenue grow and its net income fall in 2022?",
        "Was Nike profitable and growing in 2022?",
        "Was Nike profitable in 2021 and 2022?",
        "Was Nike profitable since 2021?",
        "Was Nike less profitable in 2021?",
        "Was Nike more profitable in 2022?",
        "Was Nike as profitable in 2022?",
        "Was Nike's net income less in 2022?",
        "Was Nike profitable before 2022?",
        "Did Nike's revenue grow in 2020, 2021 and 2022?",  # in each of them
        "Did Nike's revenue grow in 2021 and 2022?",
        "How has Nike's revenue changed in 2021 and 2022?",
        "Did Nike's revenue grow after 2021?",
        "Did Nike's revenue grow before FY2022?",
        "Did Nike's revenue grow over FY2022?",
        "Has Nike's revenue fallen since 2021 and 2022?",
        "Has Nike's revenue grown since at least 2021?",
        "Has Nike's revenue grown since the start of 2021?",
        "Has Nike's revenue grown since early 2021?",
        "Has Nike's revenue grown since '21?",
        "Did Nike's revenue grow by 2022?",
        "Did Nike's revenue grow over 2022?",
        "Has Nike's revenue grown since 2023?",  # the last one filed
        "Has Nike's revenue grown since 2030?",
        "Was Nike's revenue higher in 2022 than before 2021?",
        "Will Nike's revenue grow in 2022?",
        "Nike revenue growth since 2023",  # the last one filed
        "Nike average revenue growth since 2020",
        "annual revenue growth of Nike since 2020",  # of each year, or the average one
        "Nike yearly revenue growth since 2020",
        "Nike revenue growth in each year since 2020",
        "Nike footwear revenue growth since 2020",
        "Nike revenue and net income growth since 2020",
        "Nike revenue growth since March 2020",
        "Nike loss increase since 2021",
        "Nike revenue growth in 2022",
        "Nike revenue growth from 2020 to 2022",  # asks which growth is meant
        "Nike revenue since 2020",  # every year
        "Are Nike's gross margins historically consistent?",
        "Did Nike's revenue grow more than Boeing's in 2022?",
        "Why did Nike's revenue grow in 2022?",
        "What was Nike's revenue in 2022?",
        "How does Nike compare to its peers in 2022?",
        "Among operations, investing, and financing activities, which brought in the most cash flow"
        " for Nike's Converse in 2022?",
        "Did it grow?",
        "Is?",
    ],
)
def test_what_figures_do_not_settle_gets_no_verdict(question: str) -> None:
    assert ask(question).verdict is None


YEAR_FORMS = ("2021", "FY2021", "FY 2021", "FY21", "fy2021", "fiscal 2021", "fiscal year 2021")


@pytest.mark.parametrize(
    ("words", "ends"),
    [(w, "fiscal 2023") for w in ("since", "than", "than in", "from", "vs", "versus", "against",
                                  "compared to", "relative to", "since the end of")]
    + [(w, "fiscal 2020") for w in ("in", "for", "as of", "at the end of", "during")]
    + [(w, "") for w in ("before", "after", "by", "until", "till", "through", "over", "on", "to",
                         "prior to", "as in", "since around", "since mid", "starting in")],
)  # fmt: skip
def test_every_way_to_write_the_year_is_read_alike(words: str, ends: str) -> None:
    """2021 to the last year filed, 2020 to 2021, or no verdict."""
    for year in YEAR_FORMS:
        said = ask(f"Is Nike's revenue up {words} {year}?").verdict or ""
        assert (ends in said and "fiscal 2021" in said) if ends else not said, year


@pytest.mark.parametrize("form", ["{}", "FY{}", "fiscal {}", "fiscal year {}"])
def test_two_years_joined_by_and_are_not_a_way_from_one_to_the_other(form: str) -> None:
    years = f"{form.format(2020)} and {form.format(2021)}"
    for words in ("fallen since", "been higher than in"):
        assert ask(f"Has Nike's revenue {words} {years}?").verdict is None


def test_without_a_year_the_last_filed_one_is_meant() -> None:
    said = ask("Is Nike's revenue growing?").verdict
    assert said is not None and said.endswith("to $550 million in fiscal 2023.")
    chosen = ask("Is Nike's revenue growing?", ticker="NKE", year=2021).verdict
    assert chosen is not None and "fiscal 2021" in chosen
    # A year chosen beside the question is where "since" ends.
    since = ask("Has Nike's revenue grown since 2020?", ticker="NKE", year=2021).verdict
    assert since is not None and since.endswith("to $500 million in fiscal 2021.")
    # Otherwise the year of the question counts, not the one chosen beside it.
    both = ask("Did Nike's revenue grow in 2022?", ticker="NKE", year=2021).verdict
    assert both is not None and "fiscal 2022" in both


@pytest.mark.parametrize(
    "question", ["Is Nike's revenue growing?", "Did Nike's revenue grow in 2022?"]
)
def test_without_the_sec_the_report_is_read(question: str) -> None:
    answer = ask(question, Down)
    assert answer.verdict is None and answer.refused


def test_years_that_are_not_filed_give_no_verdict() -> None:
    for year in (2010, 2030):
        assert ask(f"Did Nike's revenue grow in {year}?").verdict is None


def test_a_year_that_was_restated_is_not_compared_with_another_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a report that holds both years there is no answer."""
    monkeypatch.setitem(FILED, "Revenues", {2022: {2022: 600}, 2023: {2023: 550}})
    question = "Did Nike's revenue grow in 2023?"
    assert ask(question).verdict is None
    judgment = judge(question, "NKE", COMPANIES)
    assert judgment is not None
    result = calculate(judgment.query, facts())
    assert result is None or verdict(judgment, result) is None


def test_the_largest_of_three_is_picked_not_added_up() -> None:
    calculation = ask(
        "Among operating, investing and financing activities, which brought in the most cash for"
        " Nike in 2022?"
    ).calculation
    assert calculation is not None
    assert (calculation.formula, calculation.result) == ("max(A, B, C)", "$90 million")
    assert calculation.inputs["C"].endswith("-$70.0 million")


def test_how_often_the_inventory_was_sold_is_its_turnover() -> None:
    answer = ask("Roughly how many times has Boeing sold its inventory in 2022?")
    assert answer.calculation is None and answer.refused  # no cost of sales filed here
    from finsight.sec.formulas import read

    query = read("How many times did Boeing sell its inventory in 2022?", "BA", COMPANIES)
    assert query is not None and query.label == "inventory turnover ratio"
