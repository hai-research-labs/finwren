"""What an explanation says about the whole company, against the figures it filed. The answers
of the first tests were given by the site on 2027-01-01."""

from __future__ import annotations

from typing import Any

import pytest

from finsight.sec.explanation_check import (
    check_explanation,
    contradicts_itself,
    explain_check,
    explain_part,
    gives_a_reason,
    read_in_one_part,
)

REVENUE, PROFIT, INCOME = "Revenues", "OperatingIncomeLoss", "NetIncomeLoss"


def filed(tag: str, *millions: float, last: int = 2022) -> dict[str, Any]:
    """One 10-K with a value for each year up to `last`."""
    first = last - len(millions) + 1
    rows = [
        {"form": "10-K", "accn": "a", "filed": f"{last + 1}-02-01", "start": f"{year}-01-01",
         "end": f"{year}-12-31", "val": value * 1e6}
        for year, value in enumerate(millions, start=first)
    ]  # fmt: skip
    return {"facts": {"us-gaap": {tag: {"units": {"USD": rows}}}}}


BOEING = ("BA", "BOEING CO")


@pytest.mark.parametrize(
    ("company", "facts", "question", "answer", "gives"),
    [
        (
            BOEING,
            filed(REVENUE, 62_286, 66_608),
            "What drove the change in Boeing's total revenue in 2022?",
            "Total revenue increased from $19,493 million in 2021 to $25,867 million in 2022 "
            "[Source 3]. This increase was primarily driven by higher 737 deliveries [Source 3].",
            "$66,608 million to the SEC for fiscal 2022 and $62,286 million for fiscal 2021",
        ),
        (
            ("MMM", "3M CO"),
            filed(REVENUE, 35_355, 34_229),
            "Why did 3M's sales fall in 2022?",
            "Total sales fell by 3.9% in 2022 compared to 2021 on a U.S. dollar basis [Source 4]. "
            "On an organic basis, total sales decreased by 10.8% in 2022 [Source 4].",
            "(-3.2%)",
        ),
        (  # "in U.S. dollars" names no part
            ("MMM", "3M CO"),
            filed(REVENUE, 35_355, 34_229),
            "Why did 3M's sales fall in 2022?",
            "3M's total sales fell by 3.9% in U.S. dollars in 2022 [Source 4].",
            "(-3.2%)",
        ),
        (
            ("PEP", "PEPSICO INC"),
            filed(PROFIT, 11_162, 11_512),
            "Why did PepsiCo's operating profit change in 2022?",
            "Operating profit increased 122%, primarily due to a $3.0 billion gain from the Juice "
            "Transaction [Source 1].",
            "(+3.1%)",
        ),
        (
            ("VZ", "VERIZON COMMUNICATIONS INC"),
            filed(PROFIT, 32_448, 30_467),
            "Why did Verizon's operating income change in 2022?",
            "Operating income increased by $1,109 million in 2022 compared to 2021 [Source 2].",
            "(-6.1%)",
        ),
        (
            ("JNJ", "JOHNSON & JOHNSON"),
            filed(REVENUE, 93_775, 94_943),
            "Why did Johnson & Johnson's sales change in 2022?",
            "Sales by U.S. companies increased by 3.0% in 2022 [Source 1]. Worldwide sales grew "
            "by 4.4% in 2022 compared to 2021 [Source 1].",
            "(+1.2%)",
        ),
    ],
)
def test_the_figure_of_a_part_is_not_the_one_of_the_company(
    company: tuple[str, str], facts: dict[str, Any], question: str, answer: str, gives: str
) -> None:
    check = check_explanation(question, answer, facts, *company)
    assert check is not None and check.wrong is not None
    message = explain_check(check, facts, company[1])
    assert gives in message and "one part of the company" in message


@pytest.mark.parametrize(
    "answer",
    [
        "Total revenue increased by $4,322 million in 2022 compared with 2021 [Source 1].",
        "Revenues rose 7%, or $4.3 billion, to $66.6 billion in fiscal 2022 [Source 1].",
        "Total revenue was $66,608 million in 2022, an increase of $4,322 million or 6.9% [1]",
        "Boeing's revenue grew from $62.3 billion to $66.6 billion due to a 30% rise [Source 1].",
        "Revenue for the year ended December 31, 2022, was $66,608 million, compared to $62,286 "
        "million in 2021 [Source 1].",
        "Revenue increased in 2022 [Source 1].",
        "Revenue increased 7% in dollar terms in 2022 [Source 1].",
        "Revenue increased 7% in reported terms [Source 1].",
        "Revenue increased 7% to $66.6 billion (or 51.6% of orders) in 2022 [Source 1].",
    ],
)
def test_what_is_right_agrees(answer: str) -> None:
    facts = filed(REVENUE, 62_286, 66_608)
    check = check_explanation("Why did Boeing's revenue grow in 2022?", answer, facts, *BOEING)
    assert check is not None and check.wrong is None and check.agreed


@pytest.mark.parametrize(
    "answer",
    [
        # The sentence names the part, another measure, or what one cause added.
        "Commercial Airplanes revenue increased 33% in 2022 [Source 1].",
        "In the services segment, revenue fell 12% in 2022 [Source 1].",
        "Revenue increased 33% in U.S. stores in 2022 [Source 1].",
        "Organic revenue fell 2% in 2022 [Source 1].",
        "Revenue increased 2% from higher prices in 2022 [Source 1].",
        "Revenue fell 5% in the fourth quarter of 2022 [Source 1].",
        "Revenue decreased to 34.0% of the total in 2022 [Source 1].",
        "Revenue in 2022 and 2021 was $62,286 million and $66,608 million, respectively.",
        # Nothing that could be compared, or years that are not filed.
        "Higher deliveries of the 737 [Source 1].",
        "Revenue fell 40% in 2015 [Source 1].",
        "",
        "Revenue " * 300 + "increased",
    ],
)
def test_what_is_not_about_the_company_is_left_alone(answer: str) -> None:
    facts = filed(REVENUE, 62_286, 66_608)
    question = "Why did Boeing's revenue change in 2022?"
    assert check_explanation(question, answer, facts, *BOEING) is None


@pytest.mark.parametrize(
    "question",
    [
        "Why did Boeing's defense revenue fall in 2022?",
        "Why did Boeing's adjusted operating profit fall?",
        "Why did Boeing's segment revenue change in 2022?",
        "Why did Boeing close a factory in 2022?",
        "",
    ],
)
def test_only_a_question_about_a_total_is_compared(question: str) -> None:
    answer = "Revenue fell 50% in 2022 [Source 1]."
    assert check_explanation(question, answer, filed(REVENUE, 62_286, 66_608), *BOEING) is None


KRAFT = ("KHC", "Kraft Heinz Co")
KRAFT_SALES = filed(REVENUE, 26_268, 24_977, last=2019)
WHY_KRAFT = "Why did Kraft Heinz's net sales fall in 2019?"
IN_US = (
    "Net sales and Organic Net Sales both decreased 2.0% to $17.8 billion in 2019 compared to "
    "$18.1 billion in 2018. This decrease was primarily due to unfavorable volume/mix (2.4 pp)."
)
IN_CANADA = "Net sales decreased 13.4% to $1.9 billion in 2019 compared to $2.2 billion in 2018."
OF_ALL = "Net sales decreased 4.9% to $25.0 billion in 2019 compared to $26.3 billion in 2018."


def test_reasons_read_in_the_section_on_one_part_are_noticed() -> None:
    """The answer names only causes, so only the passage can show whose they are."""
    said = read_in_one_part(WHY_KRAFT, [(IN_US, 2019), (IN_CANADA, 2019)], KRAFT_SALES, *KRAFT)
    assert said is not None and said.written == "2.0%"
    message = explain_part(said, "revenue", KRAFT_SALES, KRAFT[1])
    assert "gives 2.0% for total revenue" in message and "(-4.9%)" in message
    assert "$24,977 million to the SEC for fiscal 2019" in message


@pytest.mark.parametrize(
    "passages",
    [
        [],
        [(OF_ALL, 2019)],
        [(IN_US, 2019), (OF_ALL, 2019)],  # one of them is about the company
        [(f"{OF_ALL} {IN_CANADA}", 2019)],
        [("Net sales decreased 4.9%. The report does not repeat the year here.", 2020)],
        [("Net sales decreased in 2019 due to lower volume.", 2019)],  # no figure
        [("Net sales decreased 2.0% in Canada in 2019.", 2019)],  # it says so itself
        [("On a currency-neutral basis, sales were flat. Net sales fell 1.2% in 2019.", 2019)],
        [("Organic Net Sales decreased 1.9% to $1.7 billion in 2019.", 2019)],
        [("Net sales | $ | 1,882 | $ | 2,173 | (13.4 | )%", 2019)],
    ],
)
def test_a_passage_on_the_company_or_without_a_figure_is_no_part(
    passages: list[tuple[str, int]],
) -> None:
    assert read_in_one_part(WHY_KRAFT, passages, KRAFT_SALES, *KRAFT) is None


def test_only_a_total_of_the_company_can_be_read_in_one_part() -> None:
    question = "Why did Kraft Heinz's net sales in Canada fall in 2019?"
    assert read_in_one_part(question, [(IN_CANADA, 2019)], KRAFT_SALES, *KRAFT) is None
    assert read_in_one_part(WHY_KRAFT, [(IN_US, 2019)], {}, *KRAFT) is None  # nothing filed


def test_a_net_loss_with_the_share_of_other_owners_is_right() -> None:
    """Boeing's report says $5.1 billion in its text and files $4,935 million beside it."""
    facts = filed("NetIncomeLoss", -4_202, -4_935)
    answer = "Net loss for 2022 was $5.1 billion compared with net loss of $4.3 billion in 2021."
    question = "Why did Boeing lose money in 2022?"
    check = check_explanation(question, answer, facts, *BOEING)
    assert check is not None and check.wrong is not None
    facts["facts"]["us-gaap"] |= filed("ProfitLoss", -4_290, -5_053)["facts"]["us-gaap"]
    check = check_explanation(question, answer, facts, *BOEING)
    assert check is not None and check.wrong is None


def test_the_growth_of_the_year_before_is_not_taken_for_this_years() -> None:
    answer = "Worldwide sales increased 1.3% to $94.9 billion as compared to an increase of 13.6%."
    facts = filed(REVENUE, 93_775, 94_943)
    question = "Why did Johnson & Johnson's sales change in 2022?"
    check = check_explanation(question, answer, facts, "JNJ", "JOHNSON & JOHNSON")
    assert check is not None and check.wrong is None


def test_a_loss_is_compared_by_its_size() -> None:
    facts = filed(INCOME, -4_290, -5_053)
    question = "Why did Boeing lose money in 2022?"
    right = "Net loss increased from $4.3 billion in 2021 to $5.1 billion in 2022 [Source 1]."
    check = check_explanation(question, right, facts, *BOEING)
    assert check is not None and check.wrong is None and check.agreed == 2
    wrong = check_explanation(question, right.replace("5.1", "3.5"), facts, *BOEING)
    assert wrong is not None and wrong.wrong is not None
    assert "%" not in explain_check(wrong, facts, "Boeing")  # no percentage between two losses


def test_a_margin_is_compared_in_points() -> None:
    facts = filed(REVENUE, 46_710, 51_217, last=2023)
    facts["facts"]["us-gaap"] |= filed("GrossProfit", 21_479, 22_292, last=2023)["facts"]["us-gaap"]
    question = "Why did Nike's gross margin decrease in 2023?"
    answer = "Gross margin decreased {} basis points to {}% in 2023 from 46.0% [Source 1]."
    nike = ("NKE", "NIKE, Inc.")
    good = check_explanation(question, answer.format(250, 43.5), facts, *nike)
    assert good is not None and good.wrong is None and good.agreed == 4
    for figures in ((90, 43.5), (250, 51.2)):
        bad = check_explanation(question, answer.format(*figures), facts, *nike)
        assert bad is not None and bad.wrong is not None
        assert "43.5% in fiscal 2023 and 46.0% in fiscal 2022" in explain_check(bad, facts, "Nike")


def test_a_year_that_is_filed_alone_is_given_alone() -> None:
    facts = filed(REVENUE, 66_608)
    answer = "Revenue was $25,867 million in 2022 [Source 1]."
    check = check_explanation("Why did Boeing's revenue grow in 2022?", answer, facts, *BOEING)
    assert check is not None
    assert "reported $66,608 million to the SEC" in explain_check(check, facts, "Boeing")


PAIRS = "driven by higher revenues at {}, partially offset by lower revenues at {} [Source 1]."


@pytest.mark.parametrize(
    ("raised", "lowered", "part"),
    [
        ("Commercial Airplanes and Defense, Space & Security", "BDS", "Defense, Space & Security"),
        ("BDS", "Defense, Space & Security", "Defense, Space & Security"),
        ("Europe and Asia", "Asia", "Asia"),
        ("Commercial Airplanes and Global Services", "BDS", None),
        ("BCA and BGS", "BDS", None),
    ],
)
def test_one_part_cannot_raise_and_lower_the_total(
    raised: str, lowered: str, part: str | None
) -> None:
    assert contradicts_itself(f"It was {PAIRS.format(raised, lowered)}", "BOEING CO") == part


def test_prices_up_and_volumes_down_in_one_place_is_no_contradiction() -> None:
    text = "driven by higher prices in Asia, partially offset by lower volumes in Asia"
    assert contradicts_itself(text, "BOEING CO") is None


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("Operating income was $1,438 million, a decrease of $674 million [Source 4].", False),
        ("Fuel expense decreased primarily due to lower prices [Source 4].", True),
        ("Growth was driven by AI demand [Source 1].", True),
        ("Sales rose 4.4% [Source 1].", False),
    ],
)
def test_an_answer_that_only_repeats_the_change_gives_no_reason(answer: str, reason: bool) -> None:
    assert gives_a_reason(answer) is reason
