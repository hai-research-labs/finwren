from __future__ import annotations

import pytest

from finsight.rag.table_cell import Cell, SameName, find_cell
from finsight.service import Passage

HEAD = "(In millions)\n2025 | 2024 | 2023\n"
ROOMS = (
    f"{HEAD}Room nights | 1,235 | 1,144 | 1,049\nRental car days | 88 | 83 | 74\n"
    "Operating expense | 900 | 850 | 800\nOperating expense ratio4 | 10.6% | 11.4% | 12.0%\n"
    "Loss on foreign currency (3) | (299) | — | 12"
)


def passage(text: str, year: int = 2025) -> Passage:
    return Passage(text, f"ABC 10-K FY{year}, Item 7")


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
        (("In millions/22,595 | 1 | 1", "In millions/22.6% | 1 | 1"), "asks"),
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
