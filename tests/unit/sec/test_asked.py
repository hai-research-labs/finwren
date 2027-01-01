"""Reading the item a question asks for, strictly: unsure means None."""

from __future__ import annotations

import pytest

from finsight.data.companies import FINANCEBENCH_TICKERS
from finsight.evals.search import EVERYDAY, label_of
from finsight.sec.asked import Asked, asked_item, future_result, item_of_the_whole, one_year
from finsight.sec.formulas import read
from finsight.service import display_name

COMPANIES = {ticker: name for name, ticker in FINANCEBENCH_TICKERS.items()}


@pytest.mark.parametrize("key", EVERYDAY)
@pytest.mark.parametrize("ticker", ["AMCR", "JNJ", "MMM"])
def test_reads_every_tested_item_formal_and_everyday(key: str, ticker: str) -> None:
    name = COMPANIES[ticker]
    formal = f"What was {name}'s {label_of(key)} in fiscal 2023?"
    everyday = EVERYDAY[key].format(c=name.lower(), y=2023)
    assert asked_item(formal, ticker, COMPANIES) == Asked(key, 2023)
    assert asked_item(everyday, ticker, COMPANIES) == Asked(key, 2023)


@pytest.mark.parametrize(
    "name",
    [
        "BOEING CO",
        "AMAZON COM INC",
        "Meta Platforms, Inc.",
        "3M CO",
        "JPMORGAN CHASE & CO",
        "American Water Works Company, Inc.",
    ],
)
def test_reads_the_question_the_company_list_fills_in(name: str) -> None:
    question = f"What was {display_name(name)}'s total revenue in fiscal 2022?"
    assert asked_item(question, "ABC", {"ABC": name}) == Asked("revenue", 2022)


@pytest.mark.parametrize(
    ("question", "asked"),
    [
        ("What will Netflix's revenue be in 2031?", Asked("revenue", 2031)),
        ("Netflix revenue 2031", Asked("revenue", 2031)),
        ("Predict Netflix's net income for 2030", Asked("net_income", 2030)),
        ("What is Netflix's revenue forecast for 2030?", Asked("revenue", 2030)),
        # A report does give these for later years.
        ("How much of Netflix's debt is due in 2031?", None),
        ("What lease payments does Netflix owe in 2029?", None),
        ("Netflix's expected capital expenditure in 2028", None),
        ("How many members will Netflix have in 2031?", None),
        ("Netflix's estimated amortization expense for 2028", None),
    ],
)
def test_the_result_of_a_year_to_come(question: str, asked: Asked | None) -> None:
    assert future_result(question, "NFLX", COMPANIES) == asked


@pytest.mark.parametrize(
    ("question", "key", "year"),
    [
        ("NFLX research and development expense FY17", "rnd", 2017),
        ("What is Netflix's net income?", "net_income", None),
        ("What was Netflix Inc's net loss in 2017?", "net_income", 2017),
        ("What was Netflix.com's net income in 2017?", "net_income", 2017),
        ("What was Netflix's year-over-year revenue growth in 2017?", "revenue_growth", 2017),
        ("Netflix's FY2017 revenue growth? Answer in units of percents.", "revenue_growth", 2017),
        ("Netflix revenue growth from 2016 to 2017", "revenue_growth", 2017),
        (
            "Using only the information within the balance sheet, how much total assets did "
            "Netflix have at the end of FY2021? Answer in USD millions.",
            "total_assets",
            2021,
        ),
        ("What is the FY2018 capital expenditure amount (in USD millions) for Netflix?",
         "capex", 2018),
    ],
)  # fmt: skip
def test_reads_other_forms(question: str, key: str, year: int | None) -> None:
    assert asked_item(question, "NFLX", COMPANIES) == Asked(key, year)


@pytest.mark.parametrize(
    "question",
    [
        "What was Netflix's streaming revenue in 2023?",  # a part of revenue
        "Netflix company sales 2023",  # of a chain's own stores, without the franchises
        "What were Netflix's company sales in 2023?",
        "What was Netflix's net income per share in 2023?",
        "What were Netflix's unit sales in 2023?",
        "How many units were Netflix's sales in 2023?",
        "What was Netflix's year-over-year net income in 2023?",
        "What was Netflix's yoy revenue in 2023?",
        "How did Netflix make its revenue in 2023?",
        "How does Netflix report revenue in 2023?",
        "Which units had net sales in 2023 at Netflix?",
        "What was Netflix's revenue in the third quarter of 2023?",
        "What were Netflix's revenue and net income in 2023?",  # two items
        "What was Netflix's net income in 2021, 2022 and 2023?",  # several years
        "What was Netflix's adjusted net income in 2023?",
        "What is Netflix's current ratio in 2023? Current ratio is defined as cash / debt.",
        "How much did Netflix make in 2023?",  # sales or profit
        "What are Netflix's main risks?",
        "In Europe, what was Netflix's revenue in 2023?",
        "What was Netflix's revenue (in Europe) in 2023?",
        "Consider only its streaming business. What was Netflix's revenue in 2023?",
        "Considering US operations, what was Netflix's revenue in 2023?",
        "Not considering licensing, what was Netflix's revenue in 2023?",
        "US only. What was Netflix's revenue in 2023?",
    ],
)
def test_anything_uncertain_is_not_read(question: str) -> None:
    assert asked_item(question, "NFLX", COMPANIES) is None


@pytest.mark.parametrize("item", ["revenue", "net income", "total assets"])
@pytest.mark.parametrize("place", ["US", "U.S.", "us", "United States"])
def test_a_country_is_not_the_whole_company(item: str, place: str) -> None:
    for question in (
        f"What was Netflix's {place} {item} in 2017?",
        f"What was Netflix's {item} in the {place} in 2017?",
        f"What was Netflix's 2017 {item} in the {place}",
    ):
        assert asked_item(question, "NFLX", COMPANIES) is None


def test_a_word_in_another_script_is_not_overlooked() -> None:
    assert asked_item("Netflix \u4e2d\u56fd revenue 2022", "NFLX", COMPANIES) is None  # China


def test_tell_us_is_not_a_country() -> None:
    question = "Can you tell us Netflix's revenue in 2017?"
    assert asked_item(question, "NFLX", COMPANIES) == Asked("revenue", 2017)


def test_growth_needs_two_consecutive_years() -> None:
    assert one_year({2016, 2017}, "revenue_growth") == 2017
    assert one_year({2015, 2017}, "revenue_growth") is None
    assert one_year({2016, 2017}, "revenue") is None


@pytest.mark.parametrize(
    ("question", "key"),
    [
        ("Boeing total asset 2022", "total_assets"),
        ("Boeing current liability 2022", "current_liabilities"),
        ("Boeing net sale 2022", "revenue"),
        ("Boeing cost of good sold 2022", "cogs"),
        ("Boeing account payable 2022", "accounts_payable"),
    ],
)
def test_an_item_may_be_typed_in_the_singular(question: str, key: str) -> None:
    asked = asked_item(question, "BA", {"BA": "BOEING CO"})
    assert asked is not None and (asked.key, asked.year) == (key, 2022)


@pytest.mark.parametrize(
    ("question", "key"),
    [
        ("Waste Management waste revenue 2025", None),  # one of its parts
        ("Waste Management revenue 2025", "revenue"),
        ("Waste Management (WM) revenue 2025", "revenue"),
        ("WM: what was Waste Management's revenue in 2025?", "revenue"),
        ("WM waste revenue 2025", None),
        ("WM revenue 2025", "revenue"),
    ],
)
def test_a_word_of_the_name_that_is_said_again_is_a_part(question: str, key: str | None) -> None:
    asked = asked_item(question, "WM", {"WM": "WASTE MANAGEMENT INC"})
    assert (asked.key if asked else None) == key


def test_the_item_of_the_whole_is_known_when_a_part_is_named() -> None:
    block = {"XYZ": "Block, Inc."}
    item = item_of_the_whole("Block's Square gross profit 2020", "XYZ", block)
    assert item == Asked("gross_profit", 2020)
    for question in ("Block gross profit 2020", "Block's Square sellers 2020"):
        assert item_of_the_whole(question, "XYZ", block) is None
    assert item_of_the_whole("Block's Square gross profit 2020", "XYZ", {}) is None


@pytest.mark.parametrize(
    ("ticker", "company", "question", "whole"),
    [
        ("XYZ", "Block, Inc.", "Block's Square revenue 2020", False),
        ("XYZ", "Block, Inc.", "Block (Square) revenue 2020", True),
        ("XYZ", "Block, Inc.", "XYZ Square revenue 2020", True),
        ("GOOGL", "Alphabet Inc.", "Alphabet\u2019s Google revenue 2025", False),
        ("GOOGL", "Alphabet Inc.", "GOOGL's Google revenue 2025", False),
        ("GOOGL", "Alphabet Inc.", "Google revenue 2025", True),
        ("GOOGL", "Alphabet Inc.", "Alphabet/Google revenue 2025", True),
        ("PEP", "PEPSICO INC", "PepsiCo's Pepsi revenue in 2022", False),
        ("RTX", "RTX Corp", "RTX's Raytheon revenue 2024", False),
        ("VZ", "VERIZON COMMUNICATIONS INC", "VZ Verizon revenue 2024", True),
        ("VZ", "VERIZON COMMUNICATIONS INC", "Verizon's (VZ) revenue 2024", True),
        ("MMM", "3M CO", "3M revenue 2024, for 3M", True),  # the same name again
        ("BSX", "BOSTON SCIENTIFIC CORP", "BSX Boston revenue 2025", False),
        ("ADI", "ANALOG DEVICES INC", "ADI analog revenue 2025", False),
    ],
)
def test_a_brand_beside_the_company_is_a_part(
    ticker: str, company: str, question: str, whole: bool
) -> None:
    companies = {ticker: company}
    asked = asked_item(question, ticker, companies)
    assert (asked is not None and asked.key == "revenue") == whole
    margin = question.replace("revenue", "net profit margin")
    assert (read(margin, ticker, companies) is not None) == whole
