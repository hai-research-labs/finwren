import pytest

from finsight.checks.units import (
    NO_UNIT,
    as_printed,
    asked_unit,
    in_asked_unit,
    in_printed_scale,
    with_unit,
)


def test_asked_unit() -> None:
    assert asked_unit("What is FY2018 revenue for 3M? Answer in USD billions.") == "billion"
    assert asked_unit("What was capex in USD millions in FY2022?") == "million"
    assert asked_unit("What was Apple's revenue in fiscal 2026?") is None


def test_million_answer_gets_billions_added() -> None:
    answer = "Inputs:\nA = $94,827 million [Source 1]\nAnswer: $94,827 million [Source 1]"
    out = in_asked_unit("Tesla revenue FY2025 in USD billions?", answer)
    assert out.endswith("Answer: $94,827 million ($94.83 billion) [Source 1]")
    assert out.startswith("Inputs:\nA = $94,827 million [Source 1]")


def test_thousands_to_millions() -> None:
    out = in_asked_unit("in USD millions", "Answer: $1,234,567 thousand [Source 2]")
    assert out == "Answer: $1,234,567 thousand ($1,235 million) [Source 2]"


def test_same_unit_percent_or_no_unit_unchanged() -> None:
    for answer in [
        "Answer: $94,827 million [Source 1]",
        "Answer: 24.5% [Source 1]",
        "No Answer line here",
    ]:
        assert in_asked_unit("revenue in USD millions", answer) == answer


# ---- the unit that the report prints ------------------------------------------------------

PASSAGE = """The table shows how our business developed.
(In millions, except per share data and store count) | 2025 | 2024
Net sales | $ | 9,503 | $ | 8,434
Dividends to shareholders ($2.80 per ordinary share) | (3,589) | (3,527)
Rental car days | 88 | 83
Diluted earnings per share | $ | 12.49 | $ | 11.85
Expense per ton | 6.96 | 6.36
Revenue ton-miles (billions) | 426.9 | 409.7
Medical customers (in thousands) | 18,118 | 19,147
Store count | 6,447 | 6,265
Due from customers | 512 | 498
Weighted-average shares outstanding | 401.5 | 402.9
Common stock, par value $0.01; shares authorized: 1,700 | 4,709 | 4,239
Growth in sales | 5.1 | % | 4.2 | %"""


def shown(item: str, value: str, passage: str = PASSAGE, question: str = "") -> str:
    """What is left of "item, fiscal year 2025: value" for the visitor."""
    start = f"{item}, fiscal year 2025: "
    out = as_printed(f"{start}{value} [Source 1]", [passage], question)
    assert out.startswith(start)
    return out.removeprefix(start).replace(" [Source 1]", "")


@pytest.mark.parametrize(
    ("item", "written", "right"),
    [
        ("Rental car days", "$88 million", "88 million"),
        ("Rental car days", "$88", "88 million"),
        ("Diluted earnings per share", "$12.49 million", "$12.49"),
        ("Expense per ton", "$6.96 million per ton", "$6.96 per ton"),
        ("Revenue ton-miles", "$426.9 million", "426.9 billion"),
        ("Medical customers (in thousands)", "$18,118 thousand", "18,118 thousand"),
        ("Store count", "6,447 million", "6,447"),
        ("Weighted-average shares outstanding", "$401.5 million", "401.5 million"),
        ("Net sales", "$9,503 thousand", "$9,503 million"),
        ("Dividends to shareholders", "$(3,589) thousand", "$(3,589) million"),
        ("Due from customers", "$512 thousand", "$512 million"),
    ],
)
def test_the_unit_is_the_one_of_the_row_and_its_heading(
    item: str, written: str, right: str
) -> None:
    assert shown(item, written) == right


@pytest.mark.parametrize(
    ("item", "right"),
    [
        ("Net sales", "$9,503 million"),
        ("Dividends to shareholders", "$(3,589) million"),
        ("Due from customers", "$512 million"),
        ("Diluted earnings per share", "$12.49"),
        ("Store count", "6,447"),
        ("Common stock, par value $0.01; shares authorized", "$4,709 million"),
        ("Growth in sales", "5.1%"),
        ("Net sales", "$9,503"),  # nothing is added to an amount without a unit
        ("Something else", "$9,503 thousand"),  # not the row it names
        ("Net sales", "$1,234 thousand"),  # a figure that the passage does not print
    ],
)
def test_a_right_or_unknown_unit_stays(item: str, right: str) -> None:
    assert shown(item, right) == right


def test_the_question_can_say_that_it_is_an_amount_for_one_barrel() -> None:
    passage = "2025 | 2024\nTransportation costs | 4.74 | 4.43"
    question = "What were the transportation costs per barrel of oil equivalent in 2025?"
    assert shown("Transportation costs", "$4.74 million", passage, question) == "$4.74"
    two = (
        "Transportation costs, 2025: $4.74 million [Source 1]\nIncome, 2025: $5 million [Source 1]"
    )
    assert as_printed(two, [passage], question) == two  # it may be said of the other one


def test_a_table_of_sales_by_customer_is_money() -> None:
    passage = "Revenue by channel (in thousands) | 2025 | 2024\nDirect customers | 6,265 | 5,100"
    assert shown("Direct customers", "$6,265 thousand", passage) == "$6,265 thousand"


def test_shares_can_have_a_unit_of_their_own() -> None:
    heading = "(Dollars in millions, shares in thousands) | 2025 | 2024"
    passage = f"{heading}\nShares outstanding | 1,958 | 1,900\nEquity | 9,609 | 9,100"
    assert shown("Shares outstanding", "$1,958 million", passage) == "1,958 thousand"
    assert shown("Equity", "$9,609 thousand", passage) == "$9,609 million"


def test_a_heading_that_cannot_be_meant_is_not_used() -> None:
    passage = "$ in billions\n2025\n2024\nAsset value\n$\n66.0\nPurchases\n237,000\n133,000"
    assert shown("Asset value", "$66.0 million", passage) == "$66.0 billion"
    assert shown("Purchases", "$237,000 thousand", passage) == "237,000"


def test_the_heading_of_the_table_before_is_not_used() -> None:
    passage = f"{PASSAGE}\n2025 | 2024\nEmployees | 612 | 598"
    assert shown("Employees", "$612 million", passage) == "612"


def test_a_count_whose_heading_is_cut_off_is_shown_with_a_note() -> None:
    assert shown("Customer visits and stores", "$51 million", "Stores | 51 | 46") == (
        f"51\n\n{NO_UNIT}"
    )


@pytest.mark.parametrize(
    "answer",
    [
        "Insufficient verified data in the provided sources.",
        "Rental car days, 2025: $88 million [Source 7]",
        "Inputs:\nA = Rental car days, 2025: $88 million [Source 1]\nFormula: A / 2\nAnswer: 44",
        "Rental car days, 2025: $88 million",
        "",
    ],
)
def test_other_answers_stay_as_they_are(answer: str) -> None:
    assert as_printed(answer, [PASSAGE]) == answer


# ---- the scale of the report ---------------------------------------------------------------

CHINA = "In millions | 2025 | 2024\nChina | $ | 680.0 | $ | 573.1\nGrowth | 18.7% | 2.9"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("$573,100 thousand", "$573.1 million"),
        ("$680,000 thousand", "$680.0 million"),
        ("$-573,100 thousand", "$-573.1 million"),
        ("$573.1 million", "$573.1 million"),
        ("$573,106 thousand", "$573,106 thousand"),  # not the same amount
        ("$18,700 thousand", "$18,700 thousand"),  # a percentage
        ("$2,900 thousand", "$2,900 thousand"),  # "2.9" can be anything
        ("$0.5731 billion", "$0.5731 billion"),  # only to a larger unit
    ],
)
def test_the_same_amount_is_written_as_the_report_prints_it(value: str, expected: str) -> None:
    line = "Revenue in China, fiscal 2024: {} [Source 1]"
    assert in_printed_scale(line.format(value), [CHINA]) == line.format(expected)


@pytest.mark.parametrize(
    "answer",
    [
        "Revenue in China, 2024: $573,100 thousand [Source 4]",  # no such source
        "Revenue in China, 2024: $573,100 thousand",
        "Inputs:\nA = Revenue, 2024: $573,100 thousand [Source 1]\nFormula: A / 2\nAnswer: 5",
        "",
    ],
)
def test_the_scale_stays_without_a_source_and_in_a_calculation(answer: str) -> None:
    assert in_printed_scale(answer, [CHINA]) == answer


def test_income_of_stores_is_money_and_not_a_count() -> None:
    passage = "$ in millions | 2025 | 2024\nNet income of the retail stores | 1,250.5 | 1,100.4"
    item = "Net income of the retail stores"
    assert shown(item, "$1,250.5 million", passage) == "$1,250.5 million"


SALES = "(In millions)\n2025 | 2024"


@pytest.mark.parametrize(
    ("label", "printed", "rest", "shown"),
    [
        ("Net sales", "1,144", f"{SALES}\nNet sales | $ | 1,144 | 9", "$1,144 million"),
        ("Net sales", "-1,144", f"{SALES}\nNet sales | $ | (1,144) | 9", "-$1,144 million"),
        ("Tax rate", "18.9%", "", "18.9%"),
        ("Operating ratio (%)", "59.8", "", "59.8%"),
        ("Tax rate", "18.9", "2025 | 2024\nTax rate | 18.9 | 9", None),  # "%" is only a guess
        ("Debt / net income", "4.6", "(In millions)\nDebt / net income | 4.6 | 9", "4.6"),
        ("Leverage ratio", "1.92", "", "1.92"),
        ("Average fee per card (dollars)", "82", "", "$82"),
        ("Business days", "254", "2025 | 2024\nBusiness days | 254 | 253", "254"),
        ("Free cash flow", "3,990", "2025 | 2024\nFree cash flow | 3,990 | 9", None),
        ("Client assets", "130,000", "($ in billions)\nClient assets | 130,000 | 9", None),
        ("Net sales", "1,144", "Another table", None),
        # Ulta Beauty: "Dollars in millions" stands over a row of shares, each one counted.
        (
            "Shares repurchased",
            "2,192,556",
            "(Dollars in millions)\n2025 | 2024\nShares repurchased | 2,192,556 | 9",
            None,
        ),
        # Boeing means dollars with this name and other companies shares, so it is not certain.
        (
            "Common shares repurchased",
            "9,000",
            "(Dollars in millions)\n2025 | 2024\nCommon shares repurchased | 9,000 | 9",
            None,
        ),
        (
            "Shares repurchased",
            "2,193",
            "(In thousands)\n2025 | 2024\nShares repurchased | 2,193 | 9",
            "2,193 thousand",
        ),
        ("Days sales outstanding", "45", "(in millions)\n2025 | 2024\nDays | 45 | 44", "45"),
        # The heading is about the rows beside it.
        ("Payments volume (in trillions)", "7.0", "(in billions)\n2025 | 2024\nx | 7 | 6", None),
        # Walmart: only its dollars and square feet are in millions.
        (
            "Retail unit counts",
            "10,955",
            "(Dollars and square feet in millions)\n2025 | 2024\nRetail unit counts | 10,955 | 9",
            None,
        ),
    ],
)
def test_a_figure_of_a_table_gets_a_unit_only_when_it_is_certain(
    label: str, printed: str, rest: str, shown: str | None
) -> None:
    assert with_unit(label, printed, rest) == shown
