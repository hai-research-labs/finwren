"""finsight.rag.row_names: the passage whose table has the row that the question names."""

from __future__ import annotations

import pytest

from finsight.rag.index import Chunk
from finsight.rag.row_names import name_words, passages_with_row, row_names

SHIPMENTS = """Year Ended December 31,
2025 | 2024 | % Change
Outside steel shipments | 19,848 | 18,480 | 7 | %
Inside steel shipments | 5,423 | 4,646 | 17 | %
Net sales for the steel mills segment increased 7% in 2025."""
SALES = """2025 | 2024
Net sales | $ | 32,494 | $ | 30,734
Net sales to outside customers | 30,100 | 28,400
Company restaurant margin % (a) | 15.7 | % | 16.9 | %"""
CONTENTS = "Risk factors | 12\nLegal proceedings | 20"
PROSE = "Steel shipments rose. Steel shipments inside and outside the company grew."


def report(*texts: str) -> list[Chunk]:
    return [
        Chunk(id=str(n), ticker="NUE", company="NUCOR", fiscal_year=2025, section="7", text=text)
        for n, text in enumerate(texts)
    ]


REPORT = report(PROSE, SHIPMENTS, SALES, CONTENTS)


def test_a_name_is_read_without_notes_units_and_plurals() -> None:
    assert name_words("Room nights (in millions) (2)") == {"room", "night"}
    assert name_words("Inventories, net") == {"inventory", "net"}
    assert name_words("What was the total for fiscal 2025?") == frozenset()


def test_only_rows_with_two_figures_have_a_name() -> None:
    assert {"inside", "steel", "shipment"} in row_names(SHIPMENTS)
    assert not row_names(CONTENTS) and not row_names(PROSE) and not row_names("")
    assert not row_names(" | 5 | 6\n— | 7 | 8")


@pytest.mark.parametrize(
    ("question", "found"),
    [
        ('What does it report for "Inside steel shipments" in fiscal 2025?', ["1"]),
        ("inside steel shipment 2025", ["1"]),
        ("how much were net sales to outside customers in 2024", ["2"]),  # the longer name wins
        ("net sales 2024", ["2"]),
        ("restaurant margin 2025", ["2"]),  # a part of the name
        ("What are the risk factors?", []),  # a table of contents
        ("sales 2025", []),  # one word names too many rows
        ("how much steel did it recycle", []),
        ("", []),
    ],
)
def test_the_row_asked_for(question: str, found: list[str]) -> None:
    assert [chunk.id for chunk in passages_with_row(question, REPORT)] == found


def test_every_passage_with_the_row_is_found() -> None:
    twice = report(SHIPMENTS, PROSE, SHIPMENTS)
    assert [c.id for c in passages_with_row("inside steel shipments", twice)] == ["0", "2"]
    assert passages_with_row("inside steel shipments", []) == []
