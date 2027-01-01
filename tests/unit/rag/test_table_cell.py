from __future__ import annotations

import pytest

from finsight.rag.table_cell import (
    Cell,
    SameName,
    amount_of,
    find_cell,
    may_have_cell,
    net_sales_apart,
)
from finsight.service import Passage

HEAD = "(In millions)\n2025 | 2024 | 2023\n"
ROOMS = (
    f"{HEAD}Room nights | 1,235 | 1,144 | 1,049\nRental car days | 88 | 83 | 74\n"
    "Operating expense | 900 | 850 | 800\nOperating expense ratio4 | 10.6% | 11.4% | 12.0%\n"
    "Loss on foreign currency (3) | (299) | — | 12"
)


def passage(text: str, year: int = 2025, item: str = "7") -> Passage:
    return Passage(text, f"ABC 10-K FY{year}, Item {item}")


def printed(question: str, *texts: str, year: int = 2025, report: tuple[str, ...] = ()) -> str:
    found = find_cell(question, year, [passage(t) for t in texts], [passage(t) for t in report])
    return found.printed if isinstance(found, Cell) else "asks" if found else ""


@pytest.mark.parametrize(
    ("question", "year", "figure"),
    [
        ('What does report for "Room nights" in 2025?', 2025, "1,235"),
        ("how many room nights in 2024", 2024, "1,144"),
        ("RENTAL CAR DAYS fy2023", 2023, "74"),
        ("operating expense ratio 2024", 2024, "11.4%"),  # the longer name, without its note
        ("operating expense in 2024", 2024, "850"),
        ("loss on foreign currency 2025", 2025, "-299"),  # a figure in brackets is negative
        # Not sure, so the model reads on.
        ("loss on foreign currency 2024", 2024, ""),  # a dash
        ("room nights in 2019", 2019, ""),  # no such column
        ("room nights growth 2025", 2025, ""),  # another figure of the same item
        ("change in rental car days 2025", 2025, ""),
        ("Why did room nights rise in 2025?", 2025, ""),
        ("room nights in the fourth quarter of 2025", 2025, ""),
        ("highest room nights 2025", 2025, ""),
        ("room nights and rental car days 2025", 2025, ""),  # two rows
        ("rooms 2025", 2025, ""),  # one word names too many rows
        ("", 2025, ""),
        ("room nights " * 400, 2025, "1,235"),
    ],
)
def test_the_row_by_its_name_and_the_column_by_its_year(
    question: str, year: int, figure: str
) -> None:
    assert printed(question, ROOMS, year=year) == figure


@pytest.mark.parametrize(
    "table",
    [
        "Room nights | 1,235 | 1,144",  # no years above
        "2025 | 2024\nRoom nights | 1,235",  # a cell is missing
        "2025 | 2025\nRoom nights | 1,235 | 1,144",  # tables side by side
        "2025 | 2024\nRoom nights | 1,235 | 1,144 | 3 | 4",  # two groups of columns
        "2025 | 2024\nRoom nights | 1,235 | 38.2% | 1,144",  # a share between the amounts
        "2025 | 2024\nRoom nights |",
        "2025 | 2024\nRoom nights",
        "",
    ],
)
def test_a_table_that_leaves_a_doubt_is_not_read(table: str) -> None:
    assert printed("room nights 2025", table) == ""


def test_a_change_after_the_years_is_no_doubt() -> None:
    table = "2025 | 2024 | Change\nRoom nights | 1,235 | 1,144 | 8%"
    assert printed("room nights 2025", table) == "1,235"


def test_a_year_that_ends_in_january_has_the_companys_name() -> None:
    table = "January 31, 2026 | February 1, 2025\nStores at year end | 1,500 | 1,451"
    assert printed("stores at year end 2025", table) in ("", "1,500")
    assert printed("stores at year end 2026", table) == ""


CARDS, SMALL, ABROAD = (
    f"{title}\n(Billions)\n2025 | 2024 | 2023\nBilled business | {figure} | 90.0 | 80.0"
    for title, figure in (("CONSUMER", "553.0"), ("BUSINESS", "499.5"), ("INTERNATIONAL", "281.6"))
)
WHOLE = "2025 | 2024 | 2023\nBilled business | 1,334.1 | 270.0 | 240.0"


def test_of_rows_with_one_name_the_one_of_the_whole_company_is_read() -> None:
    report = (CARDS, SMALL, ABROAD, WHOLE)
    for found in report:  # whichever of them the search brings
        assert printed("billed business 2025", found, report=report) == "1,334.1"


def test_of_rows_with_one_name_none_is_picked_when_they_do_not_add_up() -> None:
    texts = [passage(CARDS), passage(SMALL)]
    found = find_cell("billed business 2025", 2025, texts[:1], texts)
    assert found == SameName("Billed business", 2025, ("553.0", "499.5"))


def rows_of(name: str, *tables: str) -> tuple[str, ...]:
    """One passage for each row, its heading before the "/"."""
    return tuple(
        f"({head})\n2025 | 2024 | 2023\n{name} | {row}"
        for head, _, row in (table.partition("/") for table in tables)
    )


@pytest.mark.parametrize(
    ("tables", "figure"),
    [
        # Every year adds up, though a small part is missing: American Express.
        (
            (
                "In billions/90.0 | 80 | 70",
                "In billions/60.0 | 50 | 40",
                "In billions/150.8 | 131 | 111",
            ),
            "150.8",
        ),
        # Seven tables on North America at one bank: 2025 adds up by chance, 2024 does not.
        (
            ("In millions/39 | 80 | 70", "In millions/406 | 50 | 40", "In millions/446 | 90 | 90"),
            "asks",
        ),
        # Net earnings with and without a part of them, and earnings per share.
        (
            ("In millions/2,693 | 9 | 8", "In millions/2,691 | 7 | 6", "In millions/4.81 | 1 | 1"),
            "asks",
        ),
        # Only one year, and it adds up within the rounding, or not.
        (("In millions/90 | — | —", "In millions/61 | — | —", "In millions/152 | — | —"), "152"),
        (
            ("In millions/900 | — | —", "In millions/600 | — | —", "In millions/1,507 | — | —"),
            "asks",
        ),
        # Two parts and no total; a loss among the parts.
        (("In millions/90 | 80 | 70", "In millions/90.1 | 81 | 71"), "asks"),
        (
            ("In millions/90 | 80 | 70", "In millions/(10) | 5 | 5", "In millions/80 | 85 | 75"),
            "asks",
        ),
    ],
)
def test_a_sum_that_happens_to_fit_does_not_make_a_total(
    tables: tuple[str, ...], figure: str
) -> None:
    report = rows_of("Billed business", *tables)
    for found in report:
        assert printed("billed business 2025", found, report=report) == figure


@pytest.mark.parametrize(
    ("tables", "figure"),
    [
        (("In millions/3,027 | 1 | 1", "In thousands/3,026,883 | 1 | 1"), "3,027"),
        (("In millions/76.5 | 1 | 1", "In thousands/76,562 | 1 | 1"), "76.5"),  # cut, not rounded
        (("In billions/0.4 | 1 | 1", "In millions/364 | 1 | 1"), "0.4"),
        (
            ("In millions/22,595 | 1 | 1", "In millions/22.6% | 1 | 1"),
            "",
        ),  # nobody asked for a share
        (("In millions/10 | 1 | 1", "In millions/9,974 | 1 | 1"), "asks"),
        (("In millions/2 | 1 | 1", "In thousands/1 | 1 | 1"), "asks"),
        # Nothing names the unit, and "63" is too short to know that it is 63,310: the model reads.
        (("Audited/63 | 1 | 1", "Audited/63,310 | 1 | 1"), ""),
        (("Audited/3,027 | 1 | 1", "Audited/3,026,883 | 1 | 1"), "3,027"),
    ],
)
def test_two_figures_are_one_only_when_their_units_allow_it(
    tables: tuple[str, ...], figure: str
) -> None:
    report = rows_of("Operating expenses", *tables)
    assert printed("operating expenses 2025", report[0], report=report) == figure


def test_a_part_that_the_visitor_names_is_not_answered_with_the_company() -> None:
    report = (CARDS, SMALL, ABROAD, WHOLE)
    assert printed("international billed business 2025", WHOLE, report=report) == ""
    assert printed("international billed business 2025", CARDS, report=report) == ""


def test_the_same_figure_in_another_unit_is_no_other_figure() -> None:
    thousands = "2025 | 2024 | 2023\nRoom nights | 1,234,883 | 1,144,021 | 1,049,002"
    assert printed("room nights 2025", ROOMS, report=(ROOMS, thousands)) == "1,235"


def test_a_part_of_an_amount_is_not_taken_for_all_of_it() -> None:
    part = "2025 | 2024\nProjected benefit obligation | 380 | 402"
    all_of_it = "2025 | 2024\nProjected benefit obligation at end of year | 3,275 | 3,513"
    question = "projected benefit obligation 2025"
    assert printed(question, part, report=(part, all_of_it)) == "asks"
    assert printed(question, all_of_it, report=(all_of_it,)) == "3,275"


def test_a_table_that_the_question_names_has_to_be_the_one_that_is_read() -> None:
    question = 'What does report for "Room nights" under "Bookings by brand" in 2025?'
    assert printed(question, ROOMS) == ""
    assert printed(question, f"Bookings by brand\n{ROOMS}") == "1,235"


def test_average_shares_are_read_with_or_without_weighted() -> None:
    table = "2025 | 2024\nAverage shares outstanding, diluted | 4,350 | 4,340"
    assert printed("weighted average diluted shares outstanding 2025", table) == "4,350"


@pytest.mark.parametrize(
    ("question", "row", "figure"),
    [
        # What the question leaves out does not change the item.
        ("restaurant margin 2025", "Company restaurant margin", "1,235"),
        ("dividends per share 2025", "Cash dividends declared per common share", "1,235"),
        # It is another item, found with real reports.
        ("operating lease liabilities 2025", "Current portion of operating lease liabilities", ""),
        ("net debt 2025", "Proceeds from issuance of debt, net", ""),
        ("net debt 2025", "Net amortization of debt discount", ""),
        ("short-term investments 2025", "Purchases of short-term investments", ""),
    ],
)
def test_a_longer_name_is_the_item_only_when_the_rest_says_nothing(
    question: str, row: str, figure: str
) -> None:
    assert printed(question, f"{HEAD}{row} | 1,235 | 1,144 | 1,049") == figure


def test_a_row_may_have_the_name_of_the_company_that_the_question_lost() -> None:
    table = [passage(f"{HEAD}Regeneron share of profits | 1,347 | 1,144 | 1,049")]
    found = find_cell("share of profits 2025", 2025, table, company="REGENERON PHARMACEUTICALS")
    assert isinstance(found, Cell) and found.printed == "1,347"
    assert find_cell("share of profits 2025", 2025, table, company="ABC INC") is None


@pytest.mark.parametrize(
    ("item", "title", "figure"),
    [
        ("7", "", "67"),
        ("1", "", "67"),
        ("8", "Note 9. Income taxes", ""),
        ("8", "The following is included in the consolidated statements of income:", ""),
        ("15", "Deferred tax assets", ""),  # some reports have their statements and notes here
        ("16", "Deferred tax assets", ""),
        ("8", "ABC INC\nCONSOLIDATED STATEMENTS OF CASH FLOWS", "67"),
        ("15", "Consolidated Balance Sheets", "67"),
    ],
)
def test_a_table_of_the_notes_is_left_to_the_model(item: str, title: str, figure: str) -> None:
    text = f"{title}\n{HEAD}Depreciation and amortization | 67 | 65 | 60"
    found = find_cell("depreciation and amortization 2025", 2025, [passage(text, item=item)])
    assert (found.printed if isinstance(found, Cell) else "") == figure


def test_another_figure_in_the_statement_leaves_a_doubt() -> None:
    discussion = passage(f"{HEAD}Depreciation and amortization | 67 | 65 | 60")
    statement = "Consolidated Statements of Cash Flows\n" + HEAD
    row = "Depreciation and amortization expense"
    for figure, answer in (("856", ""), ("67", "67")):
        report = [discussion, passage(f"{statement}{row} | {figure} | 815 | 786", item="8")]
        found = find_cell("depreciation and amortization 2025", 2025, [discussion], report)
        assert (found.printed if isinstance(found, Cell) else "") == answer


def test_a_share_is_given_only_to_a_question_that_asks_for_one() -> None:
    table = f"{HEAD}Goodwill impairment | 9.3% | 1.0% | 2.0%\nTax rate, reported | 14% | 15% | 16%"
    assert printed("goodwill impairment 2025", table) == ""
    assert printed("goodwill impairment percent 2025", table) == ""  # the row does not say it
    assert printed("reported tax rate 2025", table) == "14%"


def test_how_much_an_item_changed_is_not_the_item() -> None:
    flows = (
        f"Consolidated Statements of Cash Flows\n{HEAD}Net income | 9,000 | 8,000 | 7,000\n"
        "Changes in operating assets and liabilities:\nDeferred revenue | 1,202 | 900 | 800\n"
        "Net cash provided by operating activities | 9,500 | 8,500 | 7,500\n"
        "Purchases of marketable securities | 100 | 200 | 300"
    )
    assert printed("deferred revenue 2025", flows) == ""
    assert printed("purchases of marketable securities 2025", flows) == "100"  # after the changes


@pytest.mark.parametrize(
    ("row", "label"),
    [
        ("Operating lease liabilities", "Operating lease liabilities, long-term part"),
        ("Long-term operating lease liabilities", "Long-term operating lease liabilities"),
        ("Deferred income taxes", "Deferred income taxes"),
    ],
)
def test_a_row_of_long_term_leases_is_named_as_a_part(row: str, label: str) -> None:
    """Alphabet's "Operating lease liabilities" leave out what is due within a year."""
    head = f"Consolidated Balance Sheets\n{HEAD}"
    total = "Total current liabilities | 100 | 90 | 80\n"
    year, asked = 2025, f"{row} 2025"
    after = find_cell(asked, year, [passage(f"{head}{total}{row} | 12 | 11 | 10", item="8")])
    assert isinstance(after, Cell) and (after.label, after.printed) == (label, "12")
    before = find_cell(asked, year, [passage(f"{head}{row} | 12 | 11 | 10\n{total}", item="8")])
    assert isinstance(before, Cell) and before.label == row


@pytest.mark.parametrize(
    ("row", "known", "amount"),
    [
        ("Free cash flow | 8,376 | 1 | 1", (18_434e6,), (8_376e6, 1e6)),
        ("Free cash flow | 8,376 | 1 | 1", (18_434e3,), (8_376e3, 1e3)),
        ("Free cash flow | 837.6 | 1 | 1", (18_434e6,), (837.6e6, 0.1e6)),
        ("Free cash flow | (8,376) | 1 | 1", (18_434e6,), (-8_376e6, 1e6)),
        ("Free cash flow | 8,376 | 1 | 1", (77e6,), None),  # an amount that is not there
        ("Free cash flow | 8,376 | 1 | 1", (), None),
    ],
)
def test_a_known_amount_in_the_table_tells_its_unit(
    row: str, known: tuple[float, ...], amount: tuple[float, float] | None
) -> None:
    table = passage(f"2025 | 2024 | 2023\nCash from operations | 18,434 | 9 | 9\n{row}")
    cell = find_cell("free cash flow 2025", 2025, [table])
    assert isinstance(cell, Cell)
    found = amount_of(cell, known)
    assert found == (pytest.approx(amount) if amount else None)


@pytest.mark.parametrize(
    ("near", "amount"),
    [
        (6_410e6, 8_376e6),  # Amazon 2017: a later report changed the cash flow it starts from
        (6_410e3, 8_376e3),
        (-6_410e6, 8_376e6),
        (50e6, None),  # neither thousands nor millions come close
        (0.0, None),
        (None, None),
    ],
)
def test_the_calculated_amount_tells_the_unit_when_no_known_one_is_printed(
    near: float | None, amount: float | None
) -> None:
    table = passage("2017 | 2016\nCash from operations | 18,434 | 9\nFree cash flow | 8,376 | 1")
    cell = find_cell("free cash flow 2017", 2017, [table])
    assert isinstance(cell, Cell)
    found = amount_of(cell, (18_365e6, 11_955e6), near=near)
    assert (found and found[0]) == (pytest.approx(amount) if amount else None)


def test_interest_income_as_a_deduction_is_not_read_as_a_loss() -> None:
    deducted, earned = (f"{HEAD}Interest income | {x} | 1 | 1" for x in ("(490)", "490"))
    assert printed("interest income 2025", deducted) == ""
    assert printed("interest income 2025", earned) == "490"
    assert printed("interest income 2025", earned, report=(earned, deducted)) == ""


@pytest.mark.parametrize(
    ("rows", "figure"),
    [
        (
            "Net sales | 192 | 163 | 149\nFees | 4 | 3 | 3\nTotal revenue | 196 | 166 | 152",
            "192",
        ),
        ("Net sales | 706 | 674 | 642\nTotal revenues | 713 | 680 | 648", "706"),
        ("Net sales | 192 | 163 | 149", ""),  # the total itself
        ("Net sales | 192 | 163 | 149\nTotal revenue | 192 | 163 | 149", ""),
        ("Net sales | 192 | 163 | 149\nTotal revenue | 96 | 83 | 72", ""),  # not its total
        (
            "Net sales | 192 | 163 | 9\nNet sales | 19 | 16 | 1\nTotal revenue | 196 | 166 | 152",
            "",
        ),
        ("Total revenue | 196 | 166 | 152", ""),
    ],
)
def test_net_sales_beside_a_larger_total(rows: str, figure: str) -> None:
    statement = f"Consolidated Statements of Income\n{HEAD}{rows}"
    found = net_sales_apart([passage(statement, item="8")], 2025)
    assert (found.printed if found else "") == figure
    assert net_sales_apart([passage(f"Segments\n{HEAD}{rows}")], 2025) is None
    assert net_sales_apart([passage(statement, item="8")], 2019) is None


# As in the report of Yum: the table of a division lost its years, another has every division.
OF_A_DIVISION = "Food profit | 128 | 120\nFood margin % | 12.1 | % | 12.2 | % | (0.1) | ppts."
DIVISIONS = (
    "The profit is reconciled below.\n{year}\nKFC Division | Taco Bell Division\n"
    "Pizza Hut Division | Corporate and Unallocated | Consolidated\n"
    "Food profit | $ | 128 | $ | 310 | $ | (1) | (22) | $ | {profit}\nAdd:\nFood costs "
    "| 9 | 8 | 7 | — | 24\nFood margin % | 12.1 | % | 24.2 | % | (1.4) | % | N/A | {margin} | %"
)
BY_DIVISION = (
    OF_A_DIVISION,
    DIVISIONS.format(year=2025, profit=415, margin=15.7),
    DIVISIONS.format(year=2024, profit=432, margin=16.9),
)


@pytest.mark.parametrize(
    ("question", "year", "figure"),
    [
        ("food margin % in 2025", 2025, "15.7%"),
        ("food margin 2024", 2024, "16.9%"),
        ("food costs 2025", 2025, "24"),
        ("KFC division food margin 2025", 2025, "12.1%"),
        ("taco bell food margin % 2025", 2025, "24.2%"),
        ("food profit of Pizza Hut in 2025", 2025, "-1"),
        # Not sure, so the model reads on.
        ("corporate food margin 2025", 2025, ""),  # not given, and a word of many tables
        ("food margin in the U.S. 2025", 2025, ""),  # no column of its own
        ("food margin in the US 2025", 2025, ""),
        ("KFC and Taco Bell food margin 2025", 2025, ""),
        ("Habit food margin 2025", 2025, ""),
        ("food margin 2023", 2023, ""),
        ("food margin growth 2025", 2025, ""),
        ("why did the food margin fall in 2025", 2025, ""),
    ],
)
def test_the_whole_company_and_its_parts_side_by_side(
    question: str, year: int, figure: str
) -> None:
    assert printed(question, OF_A_DIVISION, year=year, report=BY_DIVISION) == figure


def test_a_row_without_years_sends_the_reader_to_the_whole_report() -> None:
    here = [passage(OF_A_DIVISION)]
    assert may_have_cell("food margin 2025", 2025, here)
    assert may_have_cell("room nights 2025", 2025, [passage(ROOMS)])
    for other in ("food 2025", "food margin growth 2025", "why food margin 2025", "drinks sold"):
        assert not may_have_cell(other, 2025, here), other


@pytest.mark.parametrize(
    "table",
    [
        "2025\nKFC Division | Consolidated\nFood margin % | 12.1 | % | 15.7 | % | 3 | %",
        "2025\nKFC Division | Total\nFood margin % | 12.1 | % | 15.7 | %",  # of what?
        "KFC Division | Consolidated\nFood margin % | 12.1 | % | 15.7 | %",  # which year?
        "December 31, 2025\nKFC Division | Consolidated\nFood margin % | 12.1 | % | 15.7 | %",
        "2025\n2024\nKFC Division | Consolidated\nFood margin % | 12.1 | % | 15.7 | %",
        "2025\nKFC Division | Consolidated\nFood margin % | 12.1 | % | N/A",
        # Two tables that do not agree.
        "2025\nKFC Division | Consolidated\nFood margin % | 12.1 | % | 15.7 | %\n"
        "2025\nKFC Division | Consolidated\nFood margin % | 12.1 | % | 16.7 | %",
    ],
)
def test_a_column_that_leaves_a_doubt_is_not_read(table: str) -> None:
    assert printed("food margin 2025", OF_A_DIVISION, report=(OF_A_DIVISION, table)) == ""


def test_the_year_may_stand_below_the_names_and_change_down_the_table() -> None:
    table = (
        "KFC Division | Consolidated\n2025\nFood margin % | 12.1 | % | 15.7 | %\n"
        "2024\nFood margin % | 12.2 | % | 16.9 | %"
    )
    for year, figure in ((2025, "15.7%"), (2024, "16.9%")):
        assert printed("food margin", OF_A_DIVISION, year=year, report=(table,)) == figure


def test_the_united_states_is_a_part_also_when_no_table_names_it() -> None:
    for place in ("in the US", "in the U.S.", "international"):
        assert printed(f"room nights {place} 2025", ROOMS) == "", place
