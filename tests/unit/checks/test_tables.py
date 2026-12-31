"""Figures that stand under another year, or in another row, than the answer says."""

from __future__ import annotations

import pytest

from finsight.checks.tables import Claim, claims, misplaced, rows

SOURCE = "XYZ 10-K FY2025, Item 7"
STORES = """Store data | 2025 | 2024 | 2023
Domestic store count | 6,447 | 6,265 | 6,095
Sales per store ($000) | $ | 2,610 | $ | 2,560 | $ | 2,512
Total | $ | 9,000 | $ | 8,000 | $ | 7,000"""


def fault(line: str, passage: str = STORES, source: str = SOURCE) -> str | None:
    found = misplaced(f"{line} [Source 1]", [passage], [source])
    return found[0] if found else None


# ---- the lines of an answer -------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "label", "year", "value"),
    [
        ("Net sales, fiscal year 2024: $5,123 million [Source 1]", "Net sales", 2024, "5,123"),
        ("A = Net sales, 2024: $(5.1) million [Source 1]", "Net sales", 2024, "5.1"),
        ("Answer: Net sales in fiscal 2024: 17% [Source 1]", "Net sales", 2024, "17"),
        ("Sales, Asia segment, FY2024: $7 million [Source 1]", "Sales, Asia segment", 2024, "7"),
    ],
)
def test_the_item_the_year_and_the_figure_of_a_line(
    line: str, label: str, year: int, value: str
) -> None:
    assert claims(line) == [Claim(label, year, value, (1,))]


@pytest.mark.parametrize(
    "text", ["", "The company sells drinks [Source 1].", "Formula: A / B", "2024: a good year"]
)
def test_other_lines_name_no_figure(text: str) -> None:
    assert claims(text) == []


# ---- the start of a year ----------------------------------------------------------------

OPENED = """January 28, 2023 | January 29, 2022 | January 30, 2021
Total stores beginning of period | 1,308 | 1,264 | 1,254
Stores opened | 47 | 48 | 30
Total stores end of period | 1,355 | 1,308 | 1,264"""


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Total stores, fiscal year 2022: 1,308", "year"),
        ("Total stores, fiscal year 2022: 1,355", None),
        ("Total stores, fiscal year 2021: 1,308", None),
        ("Total stores beginning of period, fiscal year 2022: 1,308", None),
    ],
)
def test_the_figure_at_the_start_of_a_year_is_the_one_of_the_year_before(
    line: str, expected: str | None
) -> None:
    assert fault(line, OPENED, "ULTA 10-K FY2022, Item 1") == expected


@pytest.mark.parametrize(
    ("answer", "question", "expected"),
    [
        ("1,308 [Source 1]", "How many stores at the end of fiscal 2022?", "year"),
        ("Answer: 1,308 stores [Source 1].", "How many stores at the end of 2022?", "year"),
        ("1,355 [Source 1]", "How many stores at the end of fiscal 2022?", None),
        ("1,308 [Source 1]", "How many stores at the beginning of fiscal 2022?", None),
        ("1,308 [Source 1]", "How many stores in 2021?", None),
        ("1,308 [Source 1]", "How many stores in 2021 and 2022?", None),  # not clear which
        ("1,308 [Source 1]", "How many stores are there?", None),
        ("1,308", "How many stores in 2022?", None),  # without a source
        ("There were 1,308 of them [Source 1]", "How many stores in 2022?", None),
    ],
)
def test_a_figure_alone_is_for_the_year_of_the_question(
    answer: str, question: str, expected: str | None
) -> None:
    found = misplaced(answer, [OPENED], ["ULTA 10-K FY2022, Item 1"], question)
    assert (found[0] if found else None) == expected


# ---- a report older than the year -------------------------------------------------------

DEBT = """At December 31, | Maturities | Interest Rates % | 2021 | 2020
Verizon Communications | < 5 Years | 0.75 - 5.82 | $ | 23,929 | $ | 18,406
Total debt | 150,868 | 129,062
Maturities of long-term debt
Years | (dollars in millions)
2023 | 6,133
2024 | 10,014"""


@pytest.mark.parametrize(
    ("line", "source", "expected"),
    [
        ("Total debt, 2023: $150,868 million", "VZ 10-K FY2021, Item 8", "report"),
        ("A = Total debt, FY2024: $150,868 million", "VZ 10-K FY2021, Item 8", "report"),
        ("Total debt, 2021: $150,868 million", "VZ 10-K FY2021, Item 8", None),
        ("Total debt, 2020: $129,062 million", "VZ 10-K FY2021, Item 8", None),
        ("Long-term debt due, 2023: $6,133 million", "VZ 10-K FY2021, Item 8", None),
        ("Long-term debt due, 2023: $10,014 million", "VZ 10-K FY2021, Item 8", "report"),
        # Text without the name of a report can be of any year.
        ("Total debt, 2023: $150,868 million", "Provided context", None),
    ],
)
def test_an_older_report_gives_no_figure_for_a_later_year(
    line: str, source: str, expected: str | None
) -> None:
    assert fault(line, DEBT, source) == expected


@pytest.mark.parametrize(
    "passage",
    [
        "Years | Amount\n2025 | 12,500\n2026 | 9,100",
        "We expect capital expenditures of between $12,500 million and $13,000 million in 2025.",
    ],
)
def test_a_later_year_that_the_older_report_prints_is_fine(passage: str) -> None:
    line = "Debt due, 2025: $12,500 million"
    assert fault(line, passage, "VZ 10-K FY2021, Item 8") is None
    assert fault(line, passage.replace("2025", "2024"), "VZ 10-K FY2021, Item 8") == "report"


def test_a_newer_report_among_those_cited_decides() -> None:
    sources = ["VZ 10-K FY2021, Item 8", "VZ 10-K FY2023, Item 8"]
    answer = "Total debt, 2023: $150,868 million [Source 1] [Source 2]"
    found = misplaced(answer, [DEBT, "Total debt | 150,868"], sources)
    assert found is None or found[0] != "report"


# ---- another year -----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "| ", "(Dollars in thousands) | "])
@pytest.mark.parametrize("label", ["Number of stores end of year, 2022: ", ""])
def test_days_on_one_line_and_years_on_the_next(name: str, label: str) -> None:
    """Ulta Beauty prints its headings so. The year ending in January 2023 is its fiscal 2022."""
    passage = (
        "Fiscal year ended\nJanuary 28, | January 29, | January 30,\n"
        f"{name}2023 | 2022 | 2021\nNumber of stores end of year | 1,355 | 1,308 | 1,264"
    )
    question = "How many stores did Ulta Beauty have at the end of fiscal 2022?"
    source = ["ULTA 10-K FY2022, Item 7"]
    found = misplaced(f"{label}1,308 [Source 1]", [passage], source, question)
    assert found is not None and found[0] == "year"
    assert misplaced(f"{label}1,355 [Source 1]", [passage], source, question) is None


def test_fewer_years_than_days_are_left_as_they_are() -> None:
    table = "January 28, | January 29, | January 30,\n2023 | 2022\nStores | 1,355 | 1,308"
    assert misplaced("Stores, 2022: 1,308 [Source 1]", [table], ["ULTA 10-K FY2022"]) is None


def test_a_figure_of_the_next_column_is_another_year() -> None:
    assert fault("Domestic store count, fiscal year 2024: 6,265") is None
    assert fault("Domestic store count, fiscal year 2024: 6,447") == "year"
    assert fault("A = Sales per store, 2023: $2,560") == "year"


def test_one_wrong_line_of_several_is_found() -> None:
    answer = (
        "Domestic store count, 2025: 6,447 [Source 1]\nDomestic store count, 2024: 6,095 [Source 1]"
    )
    found = misplaced(answer, [STORES], [SOURCE])
    assert found is not None and (found[0], found[1].year) == ("year", 2024)


def test_a_table_with_one_cell_on_each_line() -> None:
    table = "Year Ended December 31,\n2025\n2024\nNet revenue\n$\n5,100\n$\n4,900\nCosts\n(12\n)\n—"
    assert fault("Net revenue, 2024: $4,900 million", table) is None
    assert fault("Net revenue, 2025: $4,900 million", table) == "year"


@pytest.mark.parametrize(
    "heading",
    [
        "Years ended | June 28, 2025 | June 29, 2024",
        "Years ended | June 28,\n2025 | June 29,\n2024",
        "Year ended June 28, 2025\n2024",
        "fiscal 2025 | fiscal 2024",
    ],
)
def test_the_years_of_a_heading(heading: str) -> None:
    table = f"{heading}\nNet revenue | 5,100 | 4,900"
    assert fault("Net revenue, 2025: $5,100 million", table) is None
    assert fault("Net revenue, 2025: $4,900 million", table) == "year"


def test_a_year_named_after_the_year_it_starts_in() -> None:
    table = "($000) | January 31, 2026 | February 1, 2025\nInventory | 2,700 | 2,400"
    assert fault("Inventory, 2025: $2,700 thousand", table) is None
    assert fault("Inventory, 2025: $2,400 thousand", table) == "year"
    later = "XYZ 10-K FY2026, Item 8"  # a company that names it after the year it ends in
    assert fault("Inventory, 2026: $2,700 thousand", table, later) is None


def test_columns_with_shares_and_changes() -> None:
    table = (
        "(in millions) | 2025 | 2024 | Change\nCloud | 3,817 | 3,554 | 7%\n"
        "Device | 210 | 40% | 190 | 38%"
    )
    assert fault("Cloud, 2024: $3,554 million", table) is None
    assert fault("Cloud, 2024: $3,817 million", table) == "year"
    assert fault("Device, 2024: $190 million", table) is None
    assert fault("Device, 2025: $210 million", table) is None


def test_a_dash_keeps_its_column() -> None:
    table = "2025 | 2024 | 2023\nRepurchases | — | (1,167) | (1,000)"
    assert fault("Repurchases, 2024: $1,167 million", table) is None
    assert fault("Repurchases, 2025: $1,167 million", table) == "year"


# ---- another row ------------------------------------------------------------------------


def test_a_figure_of_the_row_below_is_another_item() -> None:
    assert fault("Domestic store count, 2025: 2,610") == "row"


def test_a_row_for_two_items_together_is_not_one_of_them() -> None:
    table = "2025 | 2024\nSubscription and support | 7,419 | 6,427"
    assert fault("Revenue from support, 2025: $7,419 million", table) == "row"
    assert fault("Subscription and support, 2025: $7,419 million", table) is None


def test_the_companys_share_of_net_income_may_be_called_net_income() -> None:
    table = (
        "2025 | 2024\nNet income | 4,837 | 4,691\nNet income attributable to XYZ | 4,801 | 4,662"
    )
    assert fault("Net income, 2025: $4,801 million", table) is None


def test_another_name_for_the_row_is_no_fault() -> None:
    table = "2025 | 2024\nEurope, Middle East and Africa (“EMEA”) | 1,917 | 1,822"
    assert fault("Revenue, EMEA, 2025: $1,917 million", table) is None
    assert fault("Revenue, EMEA, 2025: $1,822 million", table) == "year"


# ---- tables that cannot be read for certain: no fault -------------------------------------


@pytest.mark.parametrize(
    "passage",
    [
        "",
        "Domestic store count | 6,447 | 6,265 | 6,095",  # the heading is in another passage
        "2024\n2023\nDomestic store count\n6,447\n6,265\n6,095",  # begins inside the heading
        "2025 | 2024 | 2023\nDomestic store count | 6,447",  # one cell for three years
        "Store count | Opened | Closed | Total\nDomestic store count | 90 | 8 | 6,447",
        "Total | 2025 | 2024\nRent | 1 | 1 | 1\nDomestic store count | 9 | 6,447 | 6,265",
        "At year end 2025 the domestic store count was 6,447, more than the year before.\n"
        + STORES,
    ],
)
def test_no_fault_without_a_readable_table(passage: str) -> None:
    assert fault("Domestic store count, 2024: 6,447", passage) is None


def test_payments_due_in_later_years_have_no_report_year() -> None:
    table = "Payments due | 2026 | 2027 | 2028\nPurchases | 138 | 67 | 22"
    assert fault("Purchases, 2025: $138 million", table) is None


def test_a_statement_title_repeated_over_another_table_is_not_its_heading() -> None:
    top = "CONSOLIDATED STATEMENTS OF CASH FLOWS\nYear Ended December 31 | 2025 | 2024 | 2023\n"
    segments = "Lease costs | 1,410 | 43 | 1\nOperating income | 9,516 | 124 | (37) | 9,603"
    assert fault("Lease costs, 2024: $1,410 million", top + segments) is None
    assert fault("Dividends, 2024: $1,410 million", top + "Dividends | 1,410 | 43 | 1") == "year"


def test_sources_that_do_not_exist_or_are_missing() -> None:
    line = "Domestic store count, 2024: 6,447"
    assert misplaced(line, [STORES], [SOURCE]) is None  # no source named
    assert misplaced(f"{line} [Source 7]", [STORES], [SOURCE]) is None
    assert misplaced("", [], []) is None


def test_pasted_text_has_no_report_year() -> None:
    assert fault("Domestic store count, 2024: 6,447", source="pasted context") == "year"
    assert fault("Domestic store count, 2024: 6,265", source="pasted context") is None


def test_a_total_without_a_label_is_not_part_of_the_row_above() -> None:
    table = "2025 | 2024\nOther assets | 393 | 462\n$ | 10,529 | $ | 9,825"
    assert [(r.label, r.values) for r in rows(table)] == [
        ("Other assets", ("393", "462")),
        ("", ("10,529", "9,825")),
    ]
    assert fault("Total assets, 2024: $10,529 million", table) == "year"


MGM = """Year Ended December 31,
2022 | 2021 | 2020
Revenues
Casino | $ | 5,734,173 | $ | 5,362,912 | $ | 2,871,720
Rooms | 3,057,145 | 1,690,037 | 830,382
13,127,485 | 9,680,140 | 5,162,082
Expenses
Casino | 2,746,576 | 2,551,169 | 1,701,783
Rooms | 937,272 | 600,942 | 419,156
11,527,900 | 7,486,264 | 5,847,454
Operating income (loss) | 1,439,372 | 2,278,699 | (642,434)
Inventories
Raw materials | 40 | 30 | 20
Finished goods | 60 | 50 | 45
100 | 80 | 65"""
MGM_REPORT = "MGM 10-K FY2022, Item 8"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Casino revenue, 2022: $13,127,485 thousand [Source 1]", "row"),
        ("Casino revenue, 2020: $5,162,082 thousand [Source 1]", "row"),
        # A limit: no row is called "Casino expense", so the table does not contradict it.
        ("Casino expense, 2022: $11,527,900 thousand [Source 1]", None),
        ("Casino, 2022: $11,527,900 thousand [Source 1]", "row"),
        ("Casino revenue, 2022: $5,734,173 thousand [Source 1]", None),
        ("Casino revenue, 2022: $5,362,912 thousand [Source 1]", "year"),
        # The total under its own name, or under the name of the group.
        ("Total revenue, 2022: $13,127,485 thousand [Source 1]", None),
        ("Net revenues, 2022: $13,127,485 thousand [Source 1]", None),
        ("Total casino and rooms revenue, 2022: $13,127,485 thousand [Source 1]", None),
        ("Inventories, 2022: $100 thousand [Source 1]", None),
        ("Finished goods, 2022: $100 thousand [Source 1]", "row"),
        # The item stands in another group than the total.
        ("Operating income, 2022: $13,127,485 thousand [Source 1]", None),
    ],
)
def test_the_total_without_a_name_is_not_the_figure_of_one_part(
    line: str, expected: str | None
) -> None:
    assert fault(line, MGM, MGM_REPORT) == expected


def test_the_total_of_a_group_is_right_when_the_name_stands_in_another_table() -> None:
    cash_flow = "\nChanges in\nInventories | (20) | (15) | (5)"
    line = "Inventories, 2022: $100 thousand [Source 1]"
    assert fault(line, MGM + cash_flow, MGM_REPORT) is None


def test_the_rest_after_a_deduction_is_not_the_total_above_it() -> None:
    table = (
        "December 31,\n2025 | 2024\nLease liability | 207 | 171\nTotal deferred tax assets"
        " | 1,868 | 1,883\nLess: valuation allowance | (241) | (220)\n$ | 1,627 | $ | 1,663"
    )
    line = "Deferred tax assets, net, 2025: $1,627 million [Source 1]"
    assert fault(line, table, "NOW 10-K FY2025, Item 8") is None


def test_long_input_is_read_quickly() -> None:
    import time

    start = time.perf_counter()
    fault("Domestic store count, 2024: 6,447", STORES * 2_000 + " " * 50_000 + "1," * 50_000)
    assert time.perf_counter() - start < 5


def test_a_long_label_with_figures_is_a_row_and_not_a_sentence() -> None:
    label = "Gains on mark-to-market financial commodity and derivative contracts, net of all taxes"
    found = rows(f"Year ended | 2025* | 2024*\n{label} | 13 | 204\nOther, net | 72 | 100")
    assert [r.years for r in found] == [(2025, 2024)] * 2
    assert found[1].values == ("72", "100")


def test_a_label_over_two_lines_is_one_row() -> None:
    passage = "($ in millions)\nRailway\noperating ratio | 66.4 | 3.6 | 65.8\n(percent)"
    assert [r.label for r in rows(passage)] == ["Railway operating ratio"]
    assert fault("Railway operating ratio (percent), 2025: 65.8%", passage) is None
    assert fault("Railway operating income, 2025: 65.8%", f"{passage}\n{passage}") is None


@pytest.mark.parametrize("above", ["Assets | 5 | 4", "Railway:\nTotal | 1 | 2", "A" * 61])
def test_other_lines_above_do_not_belong_to_the_label(above: str) -> None:
    assert rows(f"{above}\noperating ratio | 66.4 | 65.8")[-1].label == "operating ratio"


def test_percent_in_brackets_is_not_part_of_the_name() -> None:
    """Norfolk Southern prints the row of 2023 in one line and that of 2024 in two."""
    passage = (
        "Railway\noperating ratio | 66.4 | 65.8\nRailway operating ratio (percent) | 76.5 | 67.4"
    )
    assert fault("Railway operating ratio (percent), 2025: 65.8%", passage) is None
    assert (
        fault("Railway operating income, 2025: 65.8%", f"{passage}\nRailway operating income | 1")
        == "row"
    )


def test_a_cell_keeps_its_sign_and_percent() -> None:
    (rate, loss, empty) = rows(
        "2025 | 2024\nTax rate | 18.9 | % | 17.0 | %\nLoss | (299) | $ (1,020)\nOther | — | 12"
    )
    assert rate.printed == ("18.9%", "17.0%") and loss.printed == ("-299", "-1,020")
    assert loss.values == ("299", "1,020") and len(empty.printed) == len(empty.values)


# ---- payments of later years ------------------------------------------------------------

LEASES = """Maturities of our operating and finance lease obligations by fiscal year are
as follows:
In Millions
Operating Leases
Finance Leases
Fiscal 2023
$
117.8
$
0.8
Fiscal 2024
93.6
0.4
After fiscal 2024
174.4
-
Present value of lease obligations
$
355.0
$
1.2"""
BONDS = "2023 | $ | 1,767\n2024 | 1,699\nThereafter | 3,834\nTotal | $ | 7,300"


@pytest.mark.parametrize(
    ("line", "passage", "expected"),
    [
        ("Operating lease liabilities, 2022: $117.8 million", LEASES, "year"),
        ("Operating lease liabilities, 2022: $174.4 million", LEASES, "year"),
        ("Operating lease liabilities, 2022: $355.0 million", LEASES, None),
        ("Operating lease payments, 2023: $117.8 million", LEASES, None),  # its own year
        ("Long-term debt, 2022: $1,767 million", BONDS, "year"),
        ("Long-term debt, 2022: $7,300 million", BONDS, None),
        # The figure is also given as one of the year itself.
        ("Notes, 2022: $1,767 million", f"2022 | 2021\nNotes | 1,767 | 9\n{BONDS}", None),
        # One later year alone can be a date of something else, and these are the columns.
        ("Notes, 2022: $5,000 million", "Notes due\n2030 | $ | 5,000", None),
        ("Notes, 2022: $9 million", "2024 | 2023 | 2022\nNotes | 7 | 8 | 9", None),
    ],
)
def test_a_payment_of_a_later_year_is_not_the_figure_of_the_year(
    line: str, passage: str, expected: str | None
) -> None:
    assert fault(line, passage, "GIS 10-K FY2022, Item 8") == expected


def test_a_payment_is_shown_to_a_question_that_asks_for_payments() -> None:
    line = "Operating lease payments, 2022: $117.8 million [Source 1]"
    source = ["GIS 10-K FY2022, Item 8"]
    assert misplaced(line, [LEASES], source, "lease payments due next year") is None
    assert misplaced(line, [LEASES], ["pasted context"], "lease liabilities 2022") is None
