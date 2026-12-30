"""Names in a question that the report does not mention."""

from __future__ import annotations

import pytest

from finsight.checks.mentions import names_in, not_mentioned


@pytest.mark.parametrize(
    ("question", "names"),
    [
        ("What was revenue on Mars in 2022?", ["Mars"]),
        ("How does it describe Airbus' and Embraer's jets?", ["Airbus", "Embraer"]),
        ("What was revenue from Jordan Brand in Latin America?", ["Jordan Brand", "Latin America"]),
        ("iPhone revenue and iPad sales", ["iPad"]),  # the first word is never taken for a name
        ('What does it report for "Free cash flow" in 2024?', ["Free cash flow"]),
        ("What does it report for \u201cFree cash flow\u201d?", ["Free cash flow"]),
        ("Paid memberships in Asia-Pacific. How many?", ["Asia-Pacific"]),
        # No names: short forms, months, headings, explanations and ordinary words.
        ("What was EBITDA, R&D and AR in FY2022 and Q4?", []),
        ("What was cash at December 31, 2022 in the Annual Report?", []),
        ("What is revenue for it (formerly known as Square)?", []),
        ("What Was The Backlog In 2022?", []),
        ("WHAT WAS THE BACKLOG IN 2022", []),
        ("What was non-GAAP income?", []),
        ("revenue on mars", []),
        # Ordinary words of business, which a report can call by another name.
        ("How many Subscribers did it have?", []),
        ("What were Sales and Net Income in Stores?", []),
        ("How many Subscribers did it have in Brazil?", ["Brazil"]),
        ("", []),
        ("????", []),
    ],
)
def test_names_of_a_question(question: str, names: list[str]) -> None:
    assert names_in(question) == names


@pytest.mark.parametrize(
    ("name", "text", "missing"),
    [
        ("Mars", "The margin of Marshall rose", True),
        ("Mars", "Revenue on MARS rose", False),
        ("Europe", "Our European sales", False),
        ("European", "Sales in Europe", False),
        ("Japan", "Japanese customers", False),
        ("Asia-Pacific", "Asia-Pacific | 12", False),
        ("Jordan Brand", "the brand of shoes", True),  # one word is not enough
        ("Free cash flow", "Free cash flow | 12", False),
        ("Ecommerce", "sales of e-commerce rose", False),
        ("Sams Club", "Sam\u2019s Club | 90", False),
        ("Cardmember", "Card Member spending", False),
        ("Asia Pacific", "Asia-Pacific | 12", False),
        ("Mars", "the farm arsenal", True),  # not across the letters of other words
        ("Marsel", "the arms arselor", True),
        ("C++ (beta)", "nothing", True),  # signs of a pattern do no harm
        ("Mars", "", True),
    ],
)
def test_a_name_is_mentioned_in_any_form(name: str, text: str, missing: bool) -> None:
    assert not_mentioned([name], [text]) == ([name] if missing else [])


def test_a_very_long_question_is_read_quickly() -> None:
    assert len(names_in("a Bcdef " * 125)) == 1
