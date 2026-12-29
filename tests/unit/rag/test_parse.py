"""finsight.rag.parse: 10-K HTML to sections and passages."""

from __future__ import annotations

import pytest

from finsight.rag.parse import (
    COLUMN_NAMES,
    TABLE_END,
    TABLE_START,
    chunk_text,
    html_to_text,
    split_sections,
)

HTML = """
<html><head><style>.x{}</style><title>t</title></head><body>
<div style="display:none"><ix:header>hidden xbrl</ix:header></div>
<p>Table of Contents</p>
<p>Item 1. Business</p><p>Item 1A. Risk Factors</p><p>Item 7. MD&amp;A</p>
<p>Item 1. Business</p>
<p>We design phones.</p><p>We also sell services.</p>
<p>Item 1A. Risk Factors</p>
<p>Supply chain risk is significant.</p>
<p>ITEM 7. Management's Discussion</p>
<table><tr><td>Revenue</td><td>$383,285</td></tr></table>
<script>evil()</script>
</body></html>
"""


def test_html_to_text_drops_hidden_and_scripts() -> None:
    text = html_to_text(HTML)
    assert "hidden xbrl" not in text and "evil" not in text and ".x{}" not in text
    assert "Revenue | $383,285" in text


def test_split_sections_skips_table_of_contents() -> None:
    sections = {s.item: s for s in split_sections(html_to_text(HTML))}
    assert set(sections) == {"1", "1A", "7"}
    assert "We design phones." in sections["1"].text
    assert "Supply chain" in sections["1A"].text
    assert sections["7"].title == "Management's Discussion and Analysis"


def test_split_sections_merges_running_page_headers() -> None:
    # Microsoft-style filing: the TOC, then "PART I / Item 1A" repeated on every page.
    text = (
        "Item 1.\nBusiness\n3\nItem 1A.\nRisk Factors\n10\nItem 7.\nMD&A\n30\n"
        "PART I\nItem 1\nITEM 1. BUSINESS\nWe make software.\n3\n"
        "PART I\nItem 1A\nITEM 1A. RISK FACTORS\nCyberattacks could hurt us.\n10\n"
        "PART I\nItem 1A\nCompetition is intense.\n11\n"
        "PART I\nItem 1A\nRegulation may change.\n12\n"
        "PART II\nItem 7\nITEM 7. MD&A\nRevenue grew 15%.\n30\n"
    )
    sections = {s.item: s for s in split_sections(text)}
    risk = sections["1A"].text
    assert "Cyberattacks" in risk and "Competition" in risk and "Regulation" in risk
    assert "PART I" not in risk and "\n11\n" not in risk
    assert "We make software." in sections["1"].text
    assert "Revenue grew 15%." in sections["7"].text


def test_split_sections_without_items() -> None:
    (only,) = split_sections("just some text")
    assert only.title == "Full document"


STATEMENTS = """Total liabilities and stockholders' equity | $ | 450,256 | $ | 595,281
See accompanying notes.
Alphabet Inc.
CONSOLIDATED STATEMENTS OF INCOME
(in millions, except per share amounts)
Year Ended December 31,
2023 | 2024 | 2025
Revenues | $ | 307,394 | $ | 350,018 | $ | 402,836
Cost of revenues | 133,332 | 146,306 | 162,535
Research and development | 45,427 | 49,326 | 61,087
Net income | $ | 73,795 | $ | 100,118 | $ | 132,170
See accompanying notes.
Our revenue grew because of advertising."""


def test_statements_start_a_chunk_and_keep_their_header() -> None:
    chunks = chunk_text(STATEMENTS, max_words=30, table_headers=True)
    revenue = next(c for c in chunks if "Revenues |" in c)
    assert revenue.startswith("CONSOLIDATED STATEMENTS OF INCOME")  # not in the balance sheet
    net = next(c for c in chunks if "Net income |" in c)
    assert net is not revenue
    assert all(
        "|" in c.splitlines()[-1] or "See accompanying" in c or "Our revenue" in c for c in chunks
    )
    # The continuation chunk repeats the title and the year row.
    assert net.startswith("CONSOLIDATED STATEMENTS OF INCOME") and "2023 | 2024 | 2025" in net
    # After "See accompanying notes." prose gets no table header.
    assert not chunks[-1].startswith("CONSOLIDATED") or "Our revenue" not in chunks[-1]
    # Off by default, so held-out corpora are unchanged.
    plain = chunk_text(STATEMENTS, max_words=30)
    assert not any(c.startswith("CONSOLIDATED") and "Net income |" in c for c in plain)


def test_chunk_text_packs_paragraphs_and_splits_long_ones() -> None:
    text = "a b c\n\nd e\n\n" + " ".join(f"w{i}" for i in range(25))
    chunks = chunk_text(text, max_words=10, overlap_words=2)
    assert chunks[0] == "a b c\nd e"
    long_parts = chunks[1:]
    assert long_parts[0].split()[0] == "w0" and long_parts[1].split()[0] == "w8"
    assert long_parts[-1].split()[-1] == "w24"


def _table(*rows: str) -> str:
    """ "a|b" gives a row of two cells, each with a paragraph inside, as reports have them."""
    cells = ("".join(f"<td><p>{c}</p></td>" for c in row.split("|")) for row in rows)
    return f"<table>{''.join(f'<tr>{c}</tr>' for c in cells)}</table>"


def _pieces(html: str, max_words: int = 40) -> list[str]:
    return chunk_text(html_to_text(html, mark_tables=True), max_words, 5, table_headers=True)


STATEMENT = (
    "<p>CONSOLIDATED STATEMENTS OF INCOME</p>"
    + _table("(In millions)|2023|2024|2025", "Revenue|$|1,111|$|1,222|$|1,333", "Cost|51|52|53")
    + "<p>See the notes.</p>"
)
FUEL = _table("|2025|2024", *(f"Fuel cost of plant number {i}|{i}01|{i}02" for i in range(1, 13)))


def test_each_part_of_a_split_table_keeps_the_title_and_years_of_that_table() -> None:
    pieces = _pieces(
        STATEMENT + "<p>The next table shows what the plants paid.</p><p>Fuel by plant</p>" + FUEL
    )
    split = [p for p in pieces if "plant number" in p]
    assert len(split) > 2
    for piece in split:
        assert piece.index("2025 | 2024") < piece.index("plant number")
        assert len(piece.split()) <= 40
    for piece in split[1:]:
        assert "Fuel by plant" in piece
        assert "STATEMENTS OF INCOME" not in piece and "2023 | 2024 | 2025" not in piece


def test_the_name_of_a_group_of_rows_is_not_repeated_over_other_groups() -> None:
    """The unit and the years stand above every part, "Operating activities:" only above its own."""
    operating = [f"Received from customer {i}|{i}01|{i}02" for i in range(1, 9)]
    investing = [f"Bought plant {i}|{i}03|{i}04" for i in range(1, 9)]
    pieces = _pieces(
        "<p>CONSOLIDATED STATEMENTS OF CASH FLOWS</p>"
        + _table("Years ended", "|2025|2024", "(In thousands)", "Operating activities:")[:-8]
        + _table(*operating, "Investing activities:", *investing)[7:]
    )
    assert sum("Operating activities:" in p for p in pieces) == 1
    bought = [p for p in pieces if "Bought" in p]
    assert len(bought) > 1
    assert all("Years ended\n2025 | 2024\n(In thousands)" in p for p in bought)


def test_a_table_without_columns_of_its_own_repeats_no_group() -> None:
    rows = [f"Balance of plant {i}|{i}01" for i in range(1, 20)]
    pieces = _pieces(_table("December 31, 2022", "Current assets:", *rows))
    assert sum("Current assets:" in p for p in pieces) == 1
    assert all("December 31, 2022" in p for p in pieces)


def test_text_after_a_table_gets_none_of_its_heading() -> None:
    text = "<p>" + "Prices of diesel rose because of the storm. " * 4 + "</p>"
    after = [p for p in _pieces(FUEL + text * 3) if "plant number" not in p]
    assert after and not any("2025 | 2024" in p for p in after)


def test_a_second_part_of_a_table_has_the_years_of_its_own() -> None:
    rows = [f"Tons moved in region {i}|{i}1|{i}2" for i in range(1, 9)]
    later = [f"Cars owned in region {i}|{i}3|{i}4" for i in range(1, 9)]
    pieces = _pieces(_table("|2025|2024", *rows, "As of December 31,|2023|2022", *later))
    for piece in pieces:
        if "Cars owned" in piece and "Tons moved" not in piece:
            assert "2023 | 2022" in piece and "2025 | 2024" not in piece
    assert "2023 | 2022" not in next(p for p in pieces if "Tons moved" in p)


def test_each_row_stands_in_one_passage_only() -> None:
    rows = [f"Cars owned in region {i}|{i}3|{i}4" for i in range(10, 30)]
    parts = [row for year in ("2025|2024", "2023|2022") for row in (f"|{year}", *rows)]
    html = "<p>Cars by region</p>" + _table(*parts)
    for max_words in range(20, 80):  # a passage ends at each place of the table once
        text = "\n".join(_pieces(html, max_words))
        assert [text.count(f"region {i} |") for i in range(10, 30)] == [2] * 20


def test_a_row_is_one_line_and_loses_no_word() -> None:
    html = _table(
        "|2025|2024", "Days sales<br>outstanding|49|46", "Customers|(3)|\u200b", "Lost|5|7"
    )
    text = html_to_text(html, mark_tables=True)
    assert "Days sales outstanding | 49 | 46" in text
    assert html_to_text(html.replace("<td>", "\n    <td>"), mark_tables=True) == text
    plain = html_to_text(html)
    marks = str.maketrans("", "", f"{TABLE_START}{TABLE_END}{COLUMN_NAMES}|\u200b \n")
    assert text.translate(marks) == plain.translate(marks)


@pytest.mark.parametrize(
    "table",
    [
        _table("Item|Page", "Business|3"),
        _table("Risk|What it means", "Price|" + "It can fall at any time. " * 10),
        _table(""),
        "<table></table>",
        "<table><tr><td>" + _table("a|b") + "</td></tr></table>",
    ],
)
def test_a_table_without_figures_is_not_marked(table: str) -> None:
    marked = html_to_text(table, mark_tables=True)
    assert not {TABLE_START, TABLE_END, COLUMN_NAMES} & set(marked)
    assert marked.replace("|", " ").split() == html_to_text(table).split()


def test_no_mark_reaches_a_passage_and_the_training_text_has_none() -> None:
    marks = set(TABLE_START + TABLE_END + COLUMN_NAMES)
    assert not marks & set("".join(_pieces(STATEMENT + FUEL)))
    marked = html_to_text(STATEMENT + FUEL, mark_tables=True)
    assert not marks & set("".join(chunk_text(marked, 40, 5)))
    assert not marks & set(html_to_text(STATEMENT + FUEL))


def test_a_page_number_is_not_the_title_of_a_table() -> None:
    pieces = _pieces("<p>Fuel by plant</p><p>F-12</p><p>Table of Contents</p>" + FUEL)
    assert pieces[-1].startswith("Fuel by plant\n2025 | 2024")


def test_a_long_heading_never_makes_a_passage_too_long() -> None:
    names = "|".join(f"Plant {i} in the far north" for i in range(9))
    rows = [
        f"Tons of coal burnt in month {i}|" + "|".join("1,234" for _ in range(9)) for i in range(30)
    ]
    assert all(len(p.split()) <= 210 for p in _pieces(_table("|" + names, *rows), 210))
