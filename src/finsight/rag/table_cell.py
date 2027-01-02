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
# A shorter question means a longer name only when these are the words it leaves out: "restaurant
# margin" is "Company restaurant margin", but "net debt" is not "Proceeds from debt, net".
_LEFT_OUT = frozenset(
    ("&", "cash", "certain", "common", "company", "consolidated", "declared", "instrument")
)
# A share is given only to a question that asks for one: "Goodwill impairment | 9.3%" is a line
# of a table of tax rates.
_ASKS_SHARE = re.compile(
    r"%|\b(?:percent(?:age)?|rate|ratio|margin|yield|return)s?\b", re.IGNORECASE
)
# The notes to the statements have tables on taxes, plans and subsidiaries, where "Depreciation
# and amortization" is a deferred tax. The other parts of a report, and the consolidated
# statements themselves, are about the company. Some reports have their notes in Item 15 or 16.
_NOTES = re.compile(r", Item (?:8|15|16)\b")
_STATEMENT = re.compile(
    r"^(?!.*\b(?:the|with|on|in|notes?) consolidated)(?:.{0,40} )?"
    r"consolidated (?:balance sheets?|statements? of [a-z])",
    re.IGNORECASE | re.MULTILINE,
)
_EARNED = re.compile(r"\binterest (?:and dividend )?income\b(?!.*expense)", re.IGNORECASE)
_CHANGES = re.compile(
    r"^(?:net )?(?:changes?|\(?increase|\(?decrease)[^|\n]*\b(?:assets|liabilities|capital)\b.*?"
    r"(?=^(?:net )?cash |\Z)",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)
# On a balance sheet a debt named after "Total current liabilities" is only what is due later.
_DEBT_OF_LEASES = re.compile(r"\blease (?:liabilit|obligation)", re.IGNORECASE)
_SAYS_WHEN = re.compile(r"\b(?:non-?current|current|long-term|due|total)\b", re.IGNORECASE)
_CURRENT_ENDS = re.compile(r"^total current liabilities\b", re.IGNORECASE | re.MULTILINE)
_LOOK_FOR_TITLE = 200  # characters at the top of a passage
_TITLE_LENGTH = 120
_FEWEST_WORDS = 2  # "Total" and "Sales" alone name rows in many tables
_NET_SALES, _TOTAL_REVENUE = name_words("Net sales"), name_words("Total revenue")
_CONSOLIDATED = frozenset({"consolidated", "total consolidated", "consolidated total"})
# These name a column in many tables and alone say no more than that.
_ANY_PART = name_words("other total corporate parent division segment business eliminations")
# A part of the company, also in a report whose tables never use the word.
_ABROAD = frozenset({"us", "domestic", "international", "foreign", "overseas"})
_DIGITS = 3  # "3,027" is 3,026,883 rounded; "10" can be anything


def _without_note(label: str) -> str:
    return _NOTE_NUMBER.sub("", _FOOTNOTES.sub("", label.strip()))


def _with_part(label: str, passage: str) -> str:
    """ "Operating lease liabilities" of Alphabet's balance sheet are the long-term part."""
    if _DEBT_OF_LEASES.search(label) and not _SAYS_WHEN.search(label):
        ends = _CURRENT_ENDS.search(passage)
        if ends and passage.find(f"\n{label}", ends.end()) >= 0:
            return f"{label}, long-term part"
    return label


def _kinds(text: str) -> frozenset[str]:
    found = (m[0].lower() for m in _KIND.finditer(text))
    singular = (w[:-2] if w in ("taxes", "losses") else w for w in found)
    stems = (re.sub(r"(chang|increas|decreas)\w*", r"\1", w) for w in singular)
    return frozenset(_SAME_KIND.get(w, w.removesuffix("s")) for w in stems)


def _changes(passage: str) -> frozenset[str]:
    """The rows of a statement of cash flows that say by how much an item changed: "Deferred
    revenue" under "Changes in operating assets and liabilities"."""
    block = _CHANGES.search(passage)
    return (
        frozenset(x.split("|")[0].strip() for x in block[0].split("\n")) if block else frozenset()
    )


@lru_cache(maxsize=8192)
def _named_rows(passage: str) -> tuple[tuple[Words, frozenset[str], Row], ...]:
    found, changes = [], _changes(passage)
    for row in rows(passage):
        label = _without_note(row.label)
        if words := name_words(label) - _SAID_OR_NOT:
            kinds = _kinds(label) | ({"chang"} if row.label in changes else frozenset())
            found.append((words, kinds, row))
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
        label = _with_part(_without_note(self.row.label), self.source.text)
        return Cell(label, year, printed, self.source)


def _is_statement(text: Text) -> bool:
    return _STATEMENT.search(text.text[:_LOOK_FOR_TITLE]) is not None


def _of_the_company(text: Text) -> bool:
    return _NOTES.search(text.source) is None or _is_statement(text)


def _found(texts: Iterable[Text]) -> list[_Found]:
    return [_Found(*named, source=text) for text in texts for named in _named_rows(text.text)]


def may_have_cell(question: str, year: int, passages: Sequence[Text], company: str = "") -> bool:
    """Whether the whole report is worth reading, which takes longer: a passage gives the figure,
    or has a row with the name asked for and no heading that tells the year of its columns."""
    if _NOT_A_CELL.search(question):
        return False
    if find_cell(question, year, passages, company=company) is not None:
        return True
    item = YEAR.sub(" ", question)
    asked, kinds, harmless = name_words(item), _kinds(item) - {"%"}, _LEFT_OUT | name_words(company)
    return any(
        len(r.words & asked) >= _FEWEST_WORDS
        and not r.words - asked - harmless
        and r.kinds - {"%"} == kinds
        and not r.cell(year).printed
        for r in _found(passages)
    )


def find_cell(
    question: str,
    year: int,
    passages: Sequence[Text],
    report: Sequence[Text] = (),
    company: str = "",
) -> Cell | SameName | None:
    """The one figure that the tables give for the item and year asked; None when in doubt.

    `question` without the name of the `company`, which a row can have: "Agency gross bookings"
    of Booking. `passages`: what the search found. `report`: every passage of the report, where
    other rows can have the same name."""
    if _NOT_A_CELL.search(question):
        return None
    found = _in_years(question, year, passages, report, company)
    if _TABLE.search(YEAR.sub(" ", question)):
        return found
    return _in_columns(question, year, report, company) or found


def _in_columns(question: str, year: int, report: Sequence[Text], company: str) -> Cell | None:
    """From a table with a column for each part of the company and one for the whole: "KFC
    Division | Taco Bell Division | Consolidated". It tells which of several rows with the same
    name is the company's, and gives the figure of a part that the question names."""
    item = YEAR.sub(" ", question)
    asked, kinds = name_words(item) - _SAID_OR_NOT, _kinds(item) - {"%"}
    harmless = _LEFT_OUT | name_words(company)
    tables = [
        r
        for r in _found(report)
        if r.row.table_year == year
        and len(set(r.row.columns)) == len(r.row.columns) == len(r.row.printed)
        and r.row.columns[-1].lower() in _CONSOLIDATED
        and len(r.words & asked) >= _FEWEST_WORDS
        and not r.words - asked - harmless
        and r.kinds - {"%"} == kinds
    ]
    size = max((len(r.words & asked) for r in tables), default=0)
    cells: list[Cell] = []
    for r in tables:
        if len(r.words & asked) < size:
            continue
        rest = asked - r.words - harmless
        parts = [c for c in r.row.columns[:-1] if rest - _ANY_PART and rest <= name_words(c)]
        if len(parts) > 1 or (rest and not parts):
            return None
        column = parts[0] if parts else r.row.columns[-1]
        label = _without_note(r.row.label) + (f", {column}" if parts else "")
        if printed := r.row.printed[r.row.columns.index(column)]:
            cells.append(Cell(label, year, printed, r.source))
    if not cells or any(_same_amount(cells[0], c) is not True for c in cells[1:]):
        return None
    share = cells[0].printed.endswith("%")
    return None if share and not _ASKS_SHARE.search(item) else cells[0]


def _in_years(
    question: str, year: int, passages: Sequence[Text], report: Sequence[Text], company: str
) -> Cell | SameName | None:
    """From a table with a column for each year."""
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
        harmless = _LEFT_OUT | name_words(company)
        named = [r for r in here if asked < r.words]
        size = min((len(r.words) for r in named), default=0)
        named = [r for r in named if len(r.words) == size]
        if any(r.words - asked - harmless for r in named):
            return None
    # A word of the question that names other rows of the report is part of the item.
    known = frozenset(w for r in (*here, *everywhere) for w in r.words)
    known |= frozenset(w for text in (*passages, *report) for w in _title_words(text.text))
    known |= _ABROAD
    named = [
        r
        for r in named
        if len(r.words) == size and r.kinds == kinds and not (asked - r.words) & known
    ]
    if len({r.words for r in named}) > 1:
        return None
    given = [r for r in named if r.cell(year).printed and _of_the_company(r.source)]
    if not given:
        return None
    printed = [r for r in everywhere if r.cell(year).printed and _of_the_company(r.source)]
    same = [r for r in printed if r.words == named[0].words and r.kinds == kinds]
    different = given[:1]
    for other in (*given[1:], *same):
        known_as = [_same_amount(other.cell(year), r.cell(year)) for r in different]
        if True in known_as:
            continue
        if None in known_as:
            return None
        different.append(other)
    cell = different[0].cell(year)
    if cell.printed.startswith("-") and _EARNED.search(cell.label):
        return None  # a deduction from the interest paid, not a loss
    if any(r.cell(year).printed.endswith("%") for r in different) and not _ASKS_SHARE.search(item):
        return None
    if len(different) == 1:
        # "Depreciation and amortization" of a reconciliation, while the statement of cash flows
        # has another figure for "Depreciation and amortization expense".
        longer = [r for r in printed if named[0].words < r.words and _is_statement(r.source)]
        fits = [_same_amount(r.cell(year), cell) for r in longer if asked <= r.words]
        return None if fits and all(fit is False for fit in fits) else cell
    if asked - named[0].words:  # more was said, perhaps the part of the company
        return None
    if whole := _whole(different, year):
        return whole
    return SameName(
        _without_note(different[0].row.label), year, tuple(r.cell(year).printed for r in different)
    )


def net_sales_apart(report: Iterable[Text], year: int) -> Cell | None:
    """Net sales in a statement of income that also has a larger total, with membership fees,
    say (Costco, Walmart). None for the other companies, whose net sales are the total."""
    rows_ = [r for r in _found(report) if _is_statement(r.source)]
    net, total = (
        {c.printed: c for r in rows_ if r.words == words and (c := r.cell(year)).printed}
        for words in (_NET_SALES, _TOTAL_REVENUE)
    )
    if len(net) != 1 or len(total) != 1:
        return None
    (cell,), (whole,) = net.values(), total.values()
    return cell if _amount(cell.printed) < _amount(whole.printed) else None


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


def amount_of(
    cell: Cell, known: Iterable[float], near: float | None = None
) -> tuple[float, float] | None:
    """The figure in full and how far rounding can move it: "2,317" in millions is 2.317e9,
    give or take 1e6. The `known` amounts, such as the operating cash flow filed with the SEC,
    show the unit of a table that prints them too. A later report can have changed those; then
    the unit is the one that brings the figure close to `near`, the same item calculated: units
    are a thousand apart, two definitions of an item are not. None when it stays unknown."""
    numbers = set(re.findall(r"(?<![\d,.])\d[\d,]*(?:\.\d+)?", cell.passage.text))
    printed_in = (
        scale
        for scale in (1e6, 1e3)
        for amount in known
        for digits in (0, 1)
        if abs(amount) >= 100 * scale and f"{abs(amount) / scale:,.{digits}f}" in numbers
    )
    scale = next(printed_in, None) or _scale(cell)
    if scale is None and near:
        printed = abs(_amount(cell.printed) / near)
        scale = next((s for s in (1e6, 1e3) if 0.2 < printed * s < 5), None)
    if scale is None:
        return None
    return _amount(cell.printed) * scale, _last_digit(cell.printed) * scale


def _same_amount(one: Cell, other: Cell) -> bool | None:
    """Also "3,027" in millions and "3,026,883" in thousands. None: perhaps."""
    a, b = sorted((one, other), key=lambda c: abs(_amount(c.printed)))
    small, large = _amount(a.printed), _amount(b.printed)
    if small == large:
        return True
    if small == -large:  # interest earned, and the same amount as a deduction from interest paid
        return None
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
