"""Spelling correction of finance terms and clarification of "margin"."""

from __future__ import annotations

import re

import pytest

from finsight.rag.normalize import (
    clarify_margin,
    correct_names,
    correct_spelling,
    name_average_shares,
    name_words,
    suggest_companies,
    suggest_years,
)

NAMES = name_words(["Apple Inc.", "AAPL", "Marinus Pharmaceuticals", "Boeing"])


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is apples Marin % in 2026?", "What is apples margin % in 2026?"),
        ("What was Apple's revnue in 2023?", "What was Apple's revenue in 2023?"),
        ("Microsoft operatng incme 2024", "Microsoft operating income 2024"),
        ("How much went to reserch and developmnt?", "How much went to research and development?"),
        ("What were the dividents?", "What were the dividends?"),
        ("AWK reve from 2020 to 2022", "AWK revenue from 2020 to 2022"),  # cut off
        ("awk reven 2021", "awk revenue 2021"),
        ("gros margin 2022", "gross margin 2022"),  # no plural of a word "gros"
        ("adobe nt incme 2022", "adobe net income 2022"),
        ("can u explian reven of lmt", "can u explain revenue of lmt"),
    ],
)
def test_misspelt_terms_are_corrected(question: str, expected: str) -> None:
    fixed, changes = correct_spelling(question, NAMES)
    assert fixed == expected
    assert changes


@pytest.mark.parametrize(
    "question",
    [
        "What are the main risk factors for Boeing?",
        "Describe Apple's business model",
        "What does Costco sell?",
        "How did iPhone sales grow at Apple in 2025?",
        "How much did Apple earn with its largest product?",
        "Who audits Apple and what was their opinion?",
        "What was Marinus Pharmaceuticals' revenue?",  # a company name, not "margin"
        "This explains and describes what Apple compared",
        "What was Apple's oper income?",  # operating or operations: not guessed
        "Asset value of retirement funds",  # not "assets value": a row of a report
        "What was the total asset of Apple?",
        "NIKE Brand factory stores",  # not "factors"
        "Certain asset write-offs and impairments, and gross bookings",
        "The state of the internet business: a good line, invested in 2024",
    ],
)
def test_ordinary_words_and_names_are_left_alone(question: str) -> None:
    assert correct_spelling(question, NAMES) == (question, [])


def test_an_ordinary_word_does_not_become_a_company_or_the_other_way_round() -> None:
    names = ["linde", "booking", "micron"]
    question = "Product line exits, gross bookings and micro loans"
    assert correct_spelling(question, names, names) == (question, [])
    assert correct_spelling("micrn revenue", names, names)[0] == "micron revenue"


def test_misspelt_company_name_is_corrected() -> None:
    fixed, changes = correct_spelling("aple revenue in 2017", NAMES, names=["apple", "boeing"])
    assert fixed == "apple revenue in 2017"
    assert changes == [("aple", "apple")]


COMPANIES = [
    ["Boeing"],
    ["Microsoft"],
    ["Netflix"],
    ["Johnson & Johnson", "Jnj"],
    ["Block"],
    ["Adobe"],
]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("oeing's net income 2022", "Boeing's net income 2022"),
        ("What was beoing revenue in 2022?", "What was Boeing revenue in 2022?"),
        ("netfl revenue 2021", "Netflix revenue 2021"),
        ("jonson & jonson revenue 2022", "Johnson & Johnson revenue 2022"),
        ("obe net income 2018", "Adobe net income 2018"),
    ],
)
def test_misspelt_company_is_offered_to_choose(question: str, expected: str) -> None:
    assert suggest_companies(question, COMPANIES) == [expected]


@pytest.mark.parametrize(
    "question",
    ["Ford revenue 2022", "BlackRock revenue 2022", "What was the total income last year?"],
)
def test_other_companies_and_ordinary_words_get_no_suggestion(question: str) -> None:
    assert suggest_companies(question, COMPANIES) == []


def test_short_ordinary_words_are_not_taken_for_a_name() -> None:
    question = "how much oil revenue in 2022"
    assert suggest_companies(question, [["Boil"]]) == ["how much Boil revenue in 2022"]
    assert suggest_companies(question, [["Boil"]], common={"oil"}) == []


@pytest.mark.parametrize(
    ("question", "years"),
    [
        ("Adobe net income 2918", [2018, 2022, 2017]),  # one wrong digit
        ("What was Adobe's revenue in 2202?", [2022, 2017, 2016]),  # digits swapped
        ("Adobe revenue in 1492", [2022, 2017, 2016]),  # nothing close: the reports
        ("fy2107 revenue of Adobe", [2017, 2022, 2016]),
    ],
)
def test_impossible_year_offers_possible_ones(question: str, years: list[int]) -> None:
    offered = suggest_years(question, held=[2016, 2017, 2022], latest=2026)
    assert [int(re.findall(r"20\d\d", q)[-1]) for q in offered] == years


@pytest.mark.parametrize(
    "question",
    [
        "Adobe net income 2018",
        "When is the debt due in 2045 repaid?",
        "Why did the company close 2500 stores?",
        "Were 1,250 jobs cut in 2020?",
        "What is the $2500 item?",
        "Did Walmart open more than 1500 in 2022?",
    ],
)
def test_real_years_and_amounts_are_left_alone(question: str) -> None:
    assert suggest_years(question, held=[2022], latest=2026) == []


def test_unqualified_margin_offers_three_questions() -> None:
    assert clarify_margin("What was Apple's margin in 2023?") == [
        "What was Apple's gross margin in 2023?",
        "What was Apple's operating margin in 2023?",
        "What was Apple's net profit margin in 2023?",
    ]


@pytest.mark.parametrize(
    ("question", "without_company", "named"),
    [
        ("Yum restaurant margin % in 2025", "restaurant margin % in 2025", True),
        ("Yum company restaurant margin 2025", "company restaurant margin 2025", True),
        ("MPC refining and marketing margin", "refining and marketing margin", True),
        ("Walmart U.S. margin 2025", "U.S. margin 2025", True),
        ("Nike margin 2022", "margin 2022", False),
        ("nike FY22 margin", "FY22 margin", False),
        ("What was Nike's highest margin?", "What was highest margin?", False),
        ("Did Nike improve margins in 2022?", "Did improve margins in 2022?", False),
        ("nkie margin 2022", "", False),  # no company recognised: the word can be its name
        ("Boeing revenue", "revenue", True),
        # A mistyped question word names no margin, but "fuel" is not a mistyped "full".
        ("whta margin 2019 bby", "whta margin 2019", False),
        ("wht margins at bby", "wht margins at", False),
        ("Casey's fuel margin", "fuel margin", True),
        ("Kroger food margin", "food margin", True),
    ],
)
def test_a_margin_with_its_own_name_is_not_asked_back(
    question: str, without_company: str, named: bool
) -> None:
    assert (clarify_margin(question, without_company) == []) is named


@pytest.mark.parametrize(
    "question",
    [
        "What was Apple's gross margin?",
        "Operating margins of Ford",
        "What was revenue?",
        "What is the FY2019 - FY2021 3 year average unadjusted operating income % margin?",
        "What is the FY2022 unadjusted EBITDA % margin for PepsiCo?",
        "What is Coca Cola's FY2021 COGS % margin?",
        "What is the net profit margin of Best Buy?",
    ],
)
def test_qualified_margin_needs_no_clarification(question: str) -> None:
    assert clarify_margin(question) == []


FULL_NAMES = [
    ("YUM", "yum brands"),
    ("BBY", "best buy"),
    ("AXP", "american express"),
    ("COST", "costco wholesale"),
    ("AWK", "american water works"),
    ("AAPL", "apple"),
    ("X", ""),
]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("YUM brnads revenue 2025", "YUM brands revenue 2025"),
        ("Yum Brnads revenue 2025", "Yum Brands revenue 2025"),
        ("costco wholsale revenue", "costco wholesale revenue"),
        ("american watr wrks revenue", "american water works revenue"),
        # Already right, or another word.
        ("best buys revenue", "best buys revenue"),
        ("American Express's revenue", "American Express's revenue"),
        ("American expenses in 2022", "American expenses in 2022"),
        ("Yum revenue 2025", "Yum revenue 2025"),
        ("yum", "yum"),
        ("Apple brnads", "Apple brnads"),
        ("", ""),
    ],
)
def test_the_misspelt_rest_of_a_name_is_corrected(question: str, expected: str) -> None:
    assert correct_names(question, FULL_NAMES) == expected


@pytest.mark.parametrize(
    ("question", "read_as"),
    [
        (
            "What was Coca-Cola's average diluted shares outstanding in 2022?",
            "What was Coca-Cola's weighted average diluted shares outstanding in 2022?",
        ),
        # Without "outstanding" the model divided the net income by them: 2.19 million.
        (
            "Coca-Cola average diluted shares 2022",
            "Coca-Cola weighted average diluted shares outstanding 2022",
        ),
        ("ko avg diluted share count 2022", "ko weighted average diluted shares outstanding 2022"),
        ("nike avg basic shares FY22", "nike weighted average basic shares outstanding FY22"),
        (
            "KO average number of common shares 2022",
            "KO weighted average number of common shares outstanding 2022",
        ),
        *(
            (same, same)
            for same in (
                "KO weighted average diluted shares 2022",
                "KO weighted-average diluted shares 2022",
                "KO 3-year average diluted shares in 2022",
                "KO three year average diluted shares in 2022",
                "KO average diluted shares 2020 to 2022",
                "KO average diluted shares",
                "KO average common share price 2022",
                "KO average inventory in 2022",
            )
        ),
    ],
)
def test_average_shares_of_one_year_are_one_figure(question: str, read_as: str) -> None:
    assert name_average_shares(question) == read_as
