"""The years a question asks for, and an answer that is about other years."""

from __future__ import annotations

import pytest

from finsight.sec.years import (
    ends_early_in,
    looks_ahead,
    moved,
    nothing_since,
    other_years,
    printed,
    report_year,
    several_years,
    since,
    up_to,
    years_left_out,
)


@pytest.mark.parametrize(
    ("question", "years"),
    [
        ("What was Walmart's total revenue from 2018 to 2020?", (2018, 2019, 2020)),
        ("Net income between FY2015 and FY2017", (2015, 2016, 2017)),
        ("revenue 2022-2020", (2020, 2021, 2022)),
        ("revenue FY18 to FY20", (2018, 2019, 2020)),
        ("revenue 2018-20", (2018, 2019, 2020)),
        # A list asks for its own years, not for those between them.
        ("Total revenue in fiscal 2001 ans 2022?", (2001, 2022)),
        ("Revenue in 2018 and in 2022", (2018, 2022)),
        ("Revenue in FY2022, FY2018 and fiscal year 2020", (2018, 2020, 2022)),
        ("Revenue 2021 vs 2022", (2021, 2022)),
        ("Revenue FY21/FY22", (2021, 2022)),
        # No year may get lost.
        ("Revenue from 2018 to 2020 and 2022", (2018, 2019, 2020, 2022)),
        ("Revenue in 2021 and from 2018 to 2019", (2018, 2019, 2021)),
        ("Revenue in 2018 for the parent and in 2020 and 2022", None),
        ("Revenue in 2018 for the parent and in 2022", None),
        ("Revenue in 2022 not 2021", None),
        ("Revenue from 2018 to 2022 except 2020", None),
        ("Revenue from 2018 to 2020, but in millions", (2018, 2019, 2020)),
        ("Revenue from 1950 to 2022", None),  # too many years
        ("Revenue in 2026 and 2026", None),
        ("What was revenue in fiscal 2026?", None),
        ("Total assets on 2022-12-31", None),
        ("Total assets in 2018-12", None),
        ("Revenue 2005 - 10-K", None),
    ],
)
def test_several_years(question: str, years: tuple[int, ...] | None) -> None:
    found = several_years(question)
    assert (found[0] if found else None) == years


@pytest.mark.parametrize(
    ("question", "start"),
    [
        ("Boeing revenue since 2018", 2018),
        ("Boeing revenue since FY18", 2018),
        ("Boeing net income SINCE fiscal year 2018?", 2018),
        ("Boeing revenue in 2018", None),
        ("Boeing revenue since 2018 and in 2022", None),
        ("Boeing revenue since March 2018", None),
        ("Boeing revenue since the merger", None),
    ],
)
def test_since(question: str, start: int | None) -> None:
    assert since(question) == start


@pytest.mark.parametrize(
    ("question", "answer", "expected"),
    [
        ("Boeing revenue growth since 2018",
         "A = Total revenue, 2018: $101 million [Source 1]\n"
         "B = Total revenue, 2017: $94 million [Source 1]\nFormula: (A - B) / B * 100",
         (2018, [2017, 2018])),
        ("How much has Boeing's revenue grown since 2018?", "Revenue growth, 2018: 7.6%",
         (2018, [2018])),
        ("Boeing revenue growth since 2018", "Revenue growth, 2018 to 2025: -11.5%", None),
        ("Boeing revenue since 2025", "Total revenue, 2025: $89 million", None),  # no change asked
        ("Boeing revenue growth since 2018", "Revenue grew thanks to higher deliveries.", None),
        ("Boeing revenue growth in 2018", "Revenue growth, 2018: 7.6%", None),
    ],
)  # fmt: skip
def test_a_change_before_the_year_is_none_since(
    question: str, answer: str, expected: tuple[int, list[int]] | None
) -> None:
    assert nothing_since(question, answer) == expected


def test_since_ends_with_the_last_year() -> None:
    assert up_to("Boeing revenue since FY2018?", 2025) == "Boeing revenue from 2018 to 2025?"


MGM = (
    "Total revenue, 2022: $13,127,485 thousand [Source 2]\nTotal revenue, 2021: $9,680,140 thousand"
)

CALCULATED = "Income, FY2020: $20 million\nIncome, FY2019: $21 million\n\nAnswer: 20.5"
ENDS_ONLY = "Income, FY2018: $20 million\nIncome, FY2020: $22 million\n\nFormula: B - A\nAnswer: 2"
ADDED_UP = "Income, FY2018: $20 million\nIncome, FY2020: $22 million\n\nFormula: A + B\nAnswer: 42"
# As the model writes a calculation (finsight.checks.calculator).
INPUTS = """Inputs:
A = Total revenue, 2022: $66,608 million [Source 1]
B = Total revenue, FY2021: $62,286 million [Source 1]
C = Total revenue, FY2020: $58,158 million [Source 1]
Formula: (A + B + C) / 3
Answer: $62,350.67 million [Source 1]"""
PICKED = INPUTS.replace("Formula: (A + B + C) / 3\nAnswer: $62,350.67 million", "Answer: 2022")
HIGHEST = "Boeing's revenue the highest"
GROWTH = INPUTS.replace("(A + B + C) / 3", "(A - B) / B")


@pytest.mark.parametrize(
    ("question", "answer", "expected"),
    [
        ("MGM's total revenue in 2001 and 2022?", MGM, ([2001], [2021, 2022])),
        ("MGM's total revenue in 2020?", MGM, ([2020], [2021, 2022])),
        ("MGM's total revenue in 2022?", MGM, None),  # a further year is a comparison
        ("MGM's total revenue in 2021 and 2022?", MGM, None),
        ("MGM's total revenue in 2020, 2021 and 2022?", MGM, None),  # part of what was asked
        ("MGM's casino revenue from 2018 to 2022?", MGM, None),
        ("MGM's total revenue the year before 2023?", MGM, None),
        ("MGM's total revenue?", MGM, None),
        ("MGM's total revenue in 2020?", "Revenue was $5,162 million [Source 1]", None),
        ("MGM's total revenue in 2020?", "Revenue, 2021: about US$9,680 million", ([2020], [2021])),
        ("MGM's total revenue in 2020?", "Revenue, FY2021 = $9,680 million", ([2020], [2021])),
        ("Payables in 2022?", "Accounts payable 2021: $5 million", ([2022], [2021])),
        ("MGM's total revenue in 2020?", "Revenue by segment, 2021: $9,680", ([2020], [2021])),
        # A calculation needs each year that the question names.
        ("Average margin FY2018 - FY2020?", CALCULATED, ([2018], [2019, 2020])),
        ("Average margin FY18-20?", CALCULATED, ([2018], [2019, 2020])),
        ("Change in income from 2019 to 2020?", CALCULATED, None),
        # An average or a sum needs the years between them too, a change does not.
        ("Average income FY2018 - FY2020?", ENDS_ONLY, ([2019], [2018, 2020])),
        ("Three year average income 2018 to 2020?", ENDS_ONLY, ([2019], [2018, 2020])),
        ("Total income from 2018 to 2020?", ADDED_UP, ([2019], [2018, 2020])),
        ("Change in total income from 2018 to 2020?", ENDS_ONLY, None),
        # The inputs of a calculation have a name before the label.
        ("Average revenue from 2018 to 2022?", INPUTS, ([2018, 2019], [2020, 2021, 2022])),
        ("Average revenue from 2020 to 2022?", INPUTS, None),
        ("Revenue growth in 2022?", GROWTH, None),
        ("Change in revenue from 2021 to 2022?", GROWTH, None),
        # The highest of five years is not known from three, nor from one.
        (
            f"In which year from 2018 to 2022 was {HIGHEST}?",
            PICKED,
            ([2018, 2019], [2020, 2021, 2022]),
        ),
        (f"In which year from 2020 to 2022 was {HIGHEST}?", PICKED, None),
        ("Highest revenue from 2021 to 2022?", "Revenue, 2022: $5", ([2021], [2022])),
        ("Lowest revenue in 2022?", "Revenue, 2022: $5", None),
        ("Best Buy's casino revenue from 2018 to 2022?", MGM, None),
        # The year of the report is not a year asked for.
        ("According to the 2022 10-K, average income in 2020 and 2019?", CALCULATED, None),
        ("Income in the 2020 annual report?", "Income, 2019: $21", ([2020], [2019])),
        # Years that are not the year of the figure.
        ("Total debt in 2022?", "Payments due after 2027, 2022: $500 million", None),
        ("Total debt in 2022?", "Notes due 2030: $500 million\nLoans maturing in 2027: $1", None),
        ("Sales in 2022?", "Sales, fiscal year ended January 1, 2023: $94,943 million", None),
        ("Sales in 2023?", "Sales, year ended January 28, 2023: $46,298 million", None),
        ("Sales in 2022?", "Sales, year ended Dec. 31, 2021: $9,680", ([2022], [2021])),
    ],
)
def test_figures_of_another_year_than_asked(
    question: str, answer: str, expected: tuple[list[int], list[int]] | None
) -> None:
    assert other_years(question, answer) == expected


@pytest.mark.parametrize(
    ("question", "answer", "expected"),
    [
        ("MGM's casino revenue from 2018 to 2022", MGM, [2018, 2019, 2020]),
        ("MGM's casino revenue in 2021 and 2022", MGM, []),
        ("MGM's casino revenue in 2022", MGM, []),
        ("Casino revenue from 2020 to 2022", MGM + "\nThe report has nothing for 2020.", []),
        ("How did the strategy change from 2018 to 2022?", "It moved to online sales.", []),
        # A change needs only the years it names.
        ("How did income change from 2018 to 2020?", ENDS_ONLY, []),
        ("How did casino revenue change from 2018 to 2022?", MGM, [2018]),
        # The year ended January 2, 2022 is fiscal 2021.
        ("Sales in 2021 and 2020?", "Sales, year ended January 2, 2022: $5\nSales, 2020: $4", []),
    ],
)
def test_the_years_that_an_answer_leaves_out(
    question: str, answer: str, expected: list[int]
) -> None:
    assert years_left_out(question, answer) == expected


@pytest.mark.parametrize(
    ("question", "ahead"),
    [
        ("How much of Verizon's debt is due in 2025?", True),
        ("Verizon debt maturities in 2025", True),
        ("What does Nike expect for 2025?", True),
        ("What was Verizon's total debt in 2023?", False),
        ("What are Nike's main risks in 2025?", False),
    ],
)
def test_a_question_about_the_future_of_an_older_report(question: str, ahead: bool) -> None:
    assert looks_ahead(question) is ahead


def test_a_year_is_printed_only_as_a_number_of_its_own() -> None:
    assert printed(2023, ["", "At December 31, 2023"]) and printed(2023, ["2023(a) | 2022"])
    assert not printed(2023, ["$12023 | 20230"]) and not printed(2023, [])


@pytest.mark.parametrize(
    ("text", "early"),
    [
        ("As of January 28, 2023, we operated 1,355 stores", True),
        ("January 28, | January 29,\n2023 | 2022", True),
        ("For the year ended December 31, 2023", False),
        ("Fiscal 2022 ended on January 1, 2023", False),
        ("As of January 29, 2022", False),
    ],
)
def test_a_year_that_ends_in_january_can_have_two_names(text: str, early: bool) -> None:
    assert ends_early_in(2023, [text]) is early


def test_the_year_of_a_report_comes_from_its_name() -> None:
    assert report_year("KO 10-K FY2025, Item 8") == 2025
    assert report_year("Provided context") is None


@pytest.mark.parametrize(
    ("question", "latest", "expected"),
    [
        ("Total debt in 2023?", 2022, "Total debt in 2022?"),
        ("Debt growth from 2023 to FY24", 2022, "Debt growth from 2021 to 2022"),
        ("Total debt?", 2022, "Total debt?"),
    ],
)
def test_the_years_of_a_question_move_together(question: str, latest: int, expected: str) -> None:
    assert moved(question, latest) == expected
