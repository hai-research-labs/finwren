"""Reads the cell of a table that a question asks for: the row by its name, the column by its year.

"What does Paychex report for the Federal Funds rate in 2025?" needs no language model when a
table has "Federal Funds rate | 3.75% | 4.50%" under "2026 | 2025". The model often declined such
questions, or took the column beside the right one. This reader answers only when the names
and the years leave no doubt; in every other case it says nothing and the model reads on.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Protocol

from finsight.checks.tables import Row, fiscal_years, rows
from finsight.checks.units import SCALES, with_unit
from finsight.rag.row_names import Words, name_words
from finsight.sec.years import YEAR, report_year


class Text(Protocol):
    """A passage and the name of its report: "PAYX 10-K FY2025, Item 7"."""

    @property
    def text(self) -> str: ...
    @property
    def source(self) -> str: ...


@dataclass(frozen=True)
class Cell:
    label: str
    year: int
    printed: str  # with its sign and "%": "-299", "4.50%"; "" when the table leaves a doubt
    passage: Text


# Words that make another figure of the same item: "Operating expense" and "Operating expense
# ratio". They have to stand in the question and in the name of the row, or in neither.
_KIND = re.compile(
    r"\b(ratio|percent(?:age)?|margin|average|per|chang\w*|growth|grow|grew|increas\w*|decreas\w*"
    r"|excluding|without|before|after|rate|adjusted|tax(?:es)?|costs?|expenses?|profits?|income"
    r"|loss(?:es)?|net|gross)\b|%",
    re.IGNORECASE,
)
_SAME_KIND = {
    "percentage": "%",
    "percent": "%",
    "without": "excluding",
    "grow": "growth",
    "grew": "growth",
}
# These ask for a reason, a comparison or a part of a year, which one cell does not give.
_NOT_A_CELL = re.compile(
    r"\b(?:why|explain|describe|reasons?|because|risks?|discuss|compared?|versus|vs|than|between"
    r"|quarter(?:ly)?|q[1-4]|month(?:ly|s)?|highest|lowest|largest|smallest|which|who|sum|times)\b",
    re.IGNORECASE,
)
# "Net debt" as part of "Components of Liquidity": the words after it name the table.
_TABLE = re.compile(r"[\"\u201d]\s+(?:as part of|under|in the)\b.*", re.IGNORECASE | re.DOTALL)
_NOTE_NUMBER = re.compile(r"(?<=[a-z)])\d{1,2}$")  # "Operating expense ratio4"
_FOOTNOTES = re.compile(r"(?:\s*(?:\(\w\)|\[\w\]))+$")  # "Free cash flow (3)", "speed [a]"
_SAID_OR_NOT = frozenset({"weighted"})  # "weighted average shares": some reports leave it out
_TITLE_LENGTH = 120
_FEWEST_WORDS = 2  # "Total" and "Sales" alone name rows in many tables
_DIGITS = 3  # "3,027" is 3,026,883 rounded; "10" can be anything


def _without_note(label: str) -> str:
    return _NOTE_NUMBER.sub("", _FOOTNOTES.sub("", label.strip()))


def _kinds(text: str) -> frozenset[str]:
    found = (m[0].lower() for m in _KIND.finditer(text))
    singular = (w[:-2] if w in ("taxes", "losses") else w for w in found)
    stems = (re.sub(r"(chang|increas|decreas)\w*", r"\1", w) for w in singular)
    return frozenset(_SAME_KIND.get(w, w.removesuffix("s")) for w in stems)


@lru_cache(maxsize=8192)
def _named_rows(passage: str) -> tuple[tuple[Words, frozenset[str], Row], ...]:
    found = []
    for row in rows(passage):
        label = _without_note(row.label)
        if words := name_words(label) - _SAID_OR_NOT:
            found.append((words, _kinds(label), row))
    return tuple(found)


@lru_cache(maxsize=8192)
def _title_words(passage: str) -> Words:
    """Of the lines above tables, which name the segment: "USCS SELECTED INFORMATION"."""
    short = (x for x in passage.split("\n") if len(x) < _TITLE_LENGTH and not x.endswith("."))
    return frozenset().union(*map(name_words, short))


def _in_year(row: Row, year: int, report: int | None) -> str:
    """What the row prints for the year; nothing when the columns leave a doubt."""
    years = fiscal_years(row, report)
    if len(set(years)) != len(years) or year not in years:
        return ""
    # "2025 | 2024 | Change": the figures come first. Twice as many cells are two groups of
    # columns, or an amount and its share for each year.
    if not len(years) <= len(row.printed) < 2 * len(years):
        return ""
    first = row.printed[: len(years)]
    if len(row.printed) > len(years) and len({p.endswith("%") for p in first if p}) > 1:
        return ""  # "9,503 | 38.2% | 8,433": a share between the amounts
    return row.printed[years.index(year)]


@dataclass(frozen=True)
class SameName:
    """Several rows of the report have the name asked for, with other figures: one for each
    segment, say, and nothing tells which one is meant."""

    label: str
    year: int
    printed: tuple[str, ...]


@dataclass(frozen=True)
class _Found:
    words: Words
    kinds: frozenset[str]
    row: Row
    source: Text

    def cell(self, year: int) -> Cell:
        printed = _in_year(self.row, year, report_year(self.source.source))
        return Cell(_without_note(self.row.label), year, printed, self.source)


def _found(texts: Iterable[Text]) -> list[_Found]:
    return [_Found(*named, source=text) for text in texts for named in _named_rows(text.text)]


def find_cell(
    question: str, year: int, passages: Sequence[Text], report: Sequence[Text] = ()
) -> Cell | SameName | None:
    """The one figure that the tables give for the item and year asked; None when in doubt.

    `question` without the name of the company. `passages`: what the search found. `report`:
    every passage of the report, where other rows can have the same name."""
    if _NOT_A_CELL.search(question):
        return None
    item = YEAR.sub(" ", _TABLE.sub("", question))
    asked, kinds = name_words(item) - _SAID_OR_NOT, _kinds(item)
    if len(asked) < _FEWEST_WORDS:
        return None
    here, everywhere = _found(passages), _found(report)
    if table := _TABLE.search(YEAR.sub(" ", question)):
        titled = name_words(table[0])
        here = [r for r in here if titled <= name_words(r.source.text)]
    # The longest name that stands in the question, else the shortest that holds all of it.
    named = [r for r in here if r.words <= asked and len(r.words) >= _FEWEST_WORDS]
    size = max((len(r.words) for r in named), default=0)
    if not named:
        named = [r for r in here if asked < r.words]
        size = min((len(r.words) for r in named), default=0)
    # A word of the question that names other rows of the report is part of the item.
    known = frozenset(w for r in (*here, *everywhere) for w in r.words)
    known |= frozenset(w for text in (*passages, *report) for w in _title_words(text.text))
    named = [
        r
        for r in named
        if len(r.words) == size and r.kinds == kinds and not (asked - r.words) & known
    ]
    given = [r for r in named if r.cell(year).printed]
    if not given or len({r.words for r in named}) > 1:
        return None
    same = [r for r in everywhere if r.words == named[0].words and r.kinds == kinds]
    different = given[:1]
    for other in (*given[1:], *(r for r in same if r.cell(year).printed)):
        known_as = [_same_amount(other.cell(year), r.cell(year)) for r in different]
        if True in known_as:
            continue
        if None in known_as:
            return None
        different.append(other)
    cell = different[0].cell(year)
    if len(different) == 1:
        return cell
    if asked - named[0].words:  # more was said, perhaps the part of the company
        return None
    if whole := _whole(different, year):
        return whole
    return SameName(cell.label, year, tuple(r.cell(year).printed for r in different))


def _whole(rows_: Sequence[_Found], year: int) -> Cell | None:
    """The figure of the company, when the others are its parts and add up to it.

    In one year seven figures of seven tables can happen to add up, so they have to do so in
    every year that all of the rows give; when there is only one, without any difference."""
    cells = [r.cell(year) for r in rows_]
    amounts = [_amount(c.printed) for c in cells]
    top = amounts.index(max(amounts))
    if len(cells) < 3 or any("%" in c.printed for c in cells) or min(amounts) <= 0:
        return None
    if len({scale for c in cells if (scale := _scale(c)) is not None}) > 1:
        return None  # earnings per share are no part of the earnings
    table = rows_[top]
    years = fiscal_years(table.row, report_year(table.source.source))
    given = [[r.cell(y).printed for r in rows_] for y in years]
    sums = [[_amount(p) for p in printed] for printed in given if all(printed)]
    if any(abs(sum(all_) - 2 * all_[top]) > 0.01 * abs(all_[top]) for all_ in sums):
        return None
    # Each figure is rounded, by half of a last digit at most.
    rounding = max(_last_digit(c.printed) for c in cells) * len(cells) * 0.501
    if len(sums) < 2 and abs(sum(amounts) - 2 * amounts[top]) > rounding:
        return None
    # The rows of the parts can name the unit: "Billed business (billions)".
    return replace(cells[top], label=max((c.label for c in cells), key=len))


def _amount(printed: str) -> float:
    return float(re.sub(r"[^\d.-]", "", printed))


def _last_digit(printed: str) -> float:
    """What the last digit stands for: 0.1 for "1,334.1", 1 for "553"."""
    return 10.0 ** -len(printed.rstrip("%").partition(".")[2])


def _scale(cell: Cell) -> float | None:
    """1e6 for a figure in millions, 1 for "$2.84", None when the passage does not say it."""
    amount = with_unit(cell.label, cell.printed, cell.passage.text)
    if amount is None or amount == cell.printed:
        return None
    return next((v for k, v in SCALES.items() if k in amount), 1.0)


def _same_amount(one: Cell, other: Cell) -> bool | None:
    """Also "3,027" in millions and "3,026,883" in thousands. None: perhaps."""
    a, b = sorted((one, other), key=lambda c: abs(_amount(c.printed)))
    small, large = _amount(a.printed), _amount(b.printed)
    if small == large:
        return True
    if ("%" in a.printed) != ("%" in b.printed):
        return False
    # Some reports cut the last digits off instead of rounding them: 76,562 and "76.5".
    long = len(re.sub(r"\D", "", a.printed).lstrip("0")) >= _DIGITS
    miss = _last_digit(a.printed) * (1.0 if long else 0.501)
    if not any(abs(small - large / s) <= miss for s in (1e3, 1e6)):
        return False
    scales = _scale(a), _scale(b)
    if scales[0] is None or scales[1] is None:
        return True if long else None
    # The digits were compared above. This compares only thousands with millions.
    return 0.2 < small * scales[0] / (large * scales[1]) < 5
