"""Does a figure of an answer stand in the row and under the year that the answer names?

The number check finds a figure somewhere in the passage it cites. That lets a real figure of
the neighbouring column or row through: "store count, 2024: 6,447" where 6,447 is under 2025.
Tables arrive as text, one row per line with " | " between the cells, and some as one cell per
line. A fault is reported only when the table itself contradicts the answer; whatever cannot
be read for certain counts as fine.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from finsight.rag.parse import is_statement_title
from finsight.sec.years import printed, report_year, years_in

# "report": every report cited is older than the year, and gives no such figure for it.
Fault = Literal["year", "row", "report"]


@dataclass(frozen=True)
class Row:
    label: str
    values: tuple[str, ...]  # as printed, without $, % and brackets: "1,333"; "" for a dash
    years: tuple[int, ...]  # the heading above the columns; () when there is none in the passage
    dates: bool  # the heading gives the last days of the years: "January 31, 2026"
    printed: tuple[str, ...] = ()  # the same values with their sign and "%": "-299", "11.4%"
    # "2025" above "KFC Division | Taco Bell Division | Consolidated": one year for the table.
    columns: tuple[str, ...] = ()
    table_year: int | None = None


@dataclass(frozen=True)
class Claim:
    """ "A = Net sales, fiscal year 2024: $5 million [Source 1]"."""

    label: str
    year: int
    value: str
    sources: tuple[int, ...]


_VALUE = re.compile(r"(?!\(\$?000)\(?-?\$?\s*\(?-?(\d[\d,]*(?:\.\d+)?)\)?\s*%?\)?")
_EMPTY = re.compile(r"\$? ?(?:[\u2014\u2013-]+|n/?[am]) ?%?", re.IGNORECASE)
_NO_VALUE = re.compile(r"[\s\u200b$%()\u2014\u2013-]*|pts|n/?[am]|bps", re.IGNORECASE)
_YEAR_CELL = re.compile(r"(?:fiscal |FY ?)?((?:19|20)\d{2})(?: ?\([a-z\d]\)|\*)?", re.IGNORECASE)
_DATE_CELL = re.compile(r"[A-Z][a-z]{2,8}\.? \d{1,2}, ?((?:19|20)\d{2})")
_ENDS_IN_DATE = re.compile(r"[A-Z][a-z]{2,8}\.? \d{1,2}, ?((?:19|20)\d{2})$")
# "June 28,\n2026 | June 29,\n2025": the line breaks inside each date of a heading.
_DAY = r"[A-Z][a-z]{2,8}\.? \d{1,2},"
_BROKEN_DATE = re.compile(
    rf"({_DAY})\s*\n\s*((?:19|20)\d{{2}})(?= *\| *{_DAY})"
    rf"|(?<=\| )({_DAY})\s*\n\s*((?:19|20)\d{{2}})\b"
)
# "January 28, | January 29,\n(In millions) | 2023 | 2022": the days on one line, the years below.
_DAYS_ABOVE_YEARS = re.compile(
    rf"^(?:\| *)?({_DAY}(?: *\| *{_DAY})*)[ \t]*\n((?:[^|\n]*\| *)??)"
    r"((?:19|20)\d{2}(?: *\| *(?:19|20)\d{2})*)[ \t]*$",
    re.MULTILINE,
)
_CLAIM = re.compile(
    r"^[ \t]*(?:(?:Answer:|[A-Z]\w? ?=)[ \t]*)?(?P<label>[^\n:=]*?),?[ \t]*"
    r"(?:in |for |at the end of )?(?:the )?(?:fiscal(?: year)?|FY)?[ ]?(?P<year>(?:19|20)\d{2})"
    r"[ \t]*:[ \t]*(?P<value>[-(]*\$?[ \t]*[-(]*\d[\d,]*(?:\.\d+)?)(?P<rest>[^\n]*)$",
    re.MULTILINE,
)
_SOURCE = re.compile(r"Source (\d+)")


def claims(answer: str) -> list[Claim]:
    """The lines of an answer that give one figure for one item and year."""
    return [
        Claim(
            m["label"],
            int(m["year"]),
            re.sub(r"[^\d.,]", "", m["value"]),
            tuple(int(n) for n in _SOURCE.findall(m["rest"])),
        )
        for m in _CLAIM.finditer(answer)
    ]


# "1,308 [Source 1]": the model left out the item and the year.
_BARE = re.compile(
    r"\s*(?:Answer:\s*)?(?P<value>[-(]*\$?[ \t]*[-(]*\d[\d,]*(?:\.\d+)?)\)?(?:[ \t]*[a-z%]+){0,2}"
    r"(?P<rest>(?:\s*\[Source[^\]]*\])+)\W*",
    re.IGNORECASE,
)


def _bare_claim(answer: str, question: str) -> list[Claim]:
    """An answer that is a figure and nothing more is for the item and year of the question."""
    m, years = _BARE.fullmatch(answer), years_in(question)
    if m is None or len(years) != 1:
        return []
    value = re.sub(r"[^\d.,]", "", m["value"])
    return [Claim(question, max(years), value, tuple(int(n) for n in _SOURCE.findall(m["rest"])))]


def _whole_dates(passage: str) -> str:
    """The dates of a heading, each with its year in one cell."""

    def joined(m: re.Match[str]) -> str:
        days, years = m[1].split("|"), m[3].split("|")
        if len(days) != len(years):
            return m[0]
        dates = (f"{d.strip()} {y.strip()}" for d, y in zip(days, years, strict=True))
        return (m[2] if m[2].strip(" |") else "") + " | ".join(dates)

    return _BROKEN_DATE.sub(r"\1\3 \2\4", _DAYS_ABOVE_YEARS.sub(joined, passage))


def rows(passage: str) -> list[Row]:
    """The rows of the tables in a passage, each with the last heading of years above it."""
    out: list[Row] = []
    years: tuple[int, ...] = ()
    dates = heading = False  # heading: the line before belonged to a heading of years
    first = True  # no line but headings so far
    ended: int | None = None  # the line before ended in a date of this year
    label = ""
    values: list[tuple[str, str]] = []  # and as printed
    columns: tuple[str, ...] = ()
    above: tuple[str, ...] = ()  # the names on the line before, when they fill two lines
    named_columns = False  # no row since the names of the columns
    table_year: int | None = None

    def close() -> None:
        nonlocal label, values, named_columns
        if any(value for value, _ in values):
            plain, printed = zip(*values, strict=True)
            names = above + columns if len(above + columns) == len(plain) else columns
            out.append(Row(label, plain, years, dates, printed, names, table_year))
            named_columns = False
        label, values = "", []

    for line in _whole_dates(passage).split("\n"):
        cells = [c.strip() for c in line.split(" | ")]
        named = [c for c in cells if not _NO_VALUE.fullmatch(c)]
        if not named:
            values += [("", "") for c in cells if _EMPTY.fullmatch(c)]
            continue
        found = [_YEAR_CELL.fullmatch(c) or _DATE_CELL.fullmatch(c) for c in named]
        in_heading = [m for m in found if m]
        # "(In millions) | 2025 | 2024 | Change", or a year on a line of its own. Not a row that
        # begins with a date: "July 23, 2024 | 2,688 | 191.29".
        others = [c for c, m in zip(named, found, strict=True) if not m]
        if (
            in_heading
            and not any(_VALUE.fullmatch(c) for c in others)
            and not any(_EMPTY.fullmatch(c) for c in cells)
            and (found[0] or len(cells) > 1)
        ):
            if not (heading and len(named) == 1):
                close()
                # "Year Ended December 31, 2025", and "2024" and "2023" on the next lines
                # A year alone is that of the whole table, before or after the names.
                alone = len(cells) == 1
                table_year, columns = (int(in_heading[0][1]), columns) if alone else (None, ())
                if _DATE_CELL.fullmatch(named[0]):
                    table_year = None  # "January 31, 2026" can be the last day of fiscal 2025
                years = (
                    (ended,) if ended and len(named) == 1 and ended != int(in_heading[0][1]) else ()
                )
            else:
                table_year = None  # several years below each other
            years += tuple(int(m[1]) for m in in_heading)
            if any(m is None for m in found[1 : found.index(in_heading[0])]):
                years = ()  # "| Total | 2027 | 2028": another column stands before the years
            dates = any(_DATE_CELL.fullmatch(c) for c in named)
            # A passage that begins with a year on its own line can lack the first of them.
            heading = not (first and len(named) == 1)
            years = years if heading else ()
            first, ended = heading and first, None
            continue
        heading = first = False
        date = _ENDS_IN_DATE.search(line)
        ended = int(date[1]) if date and len(line) < 60 else None
        numbers = [m[1] for c in named if (m := _VALUE.fullmatch(c))]
        if len(numbers) == len(named):
            if len(cells) > 1 and values:
                close()  # a total without a label
            values += _cells(cells)  # or the cells of the label on the line above
            continue
        begun = "" if values or len(label) > 60 else label
        close()
        if not numbers and (len(named) > 1 or len(line) > 90):
            years = ()  # names of other columns, or a sentence: a new table begins
            above = columns if named_columns else ()
            columns, named_columns = tuple(named) if len(named) > 1 else (), len(named) > 1
            table_year = table_year if columns else None
        label = named[0]
        if begun and numbers and label[0].islower():  # "Railway", then "operating ratio | 65.8"
            label = f"{begun} {label}"
        if len(cells) > 1:
            values = _cells(cells[cells.index(named[0]) + 1 :])
    close()
    # The splitter repeats the title and years of a statement on the passages after it, and
    # can go on doing so into the notes: a row with more cells than years belongs to another table.
    title = passage.lstrip().split("\n", 1)[0].strip()
    if (
        out
        and is_statement_title(title)
        and any(len(r.values) > len(r.years) for r in out if r.years == out[0].years)
    ):
        repeated = out[0].years
        out = [replace(r, years=()) if r.years == repeated else r for r in out]
    return out


def _cells(cells: Sequence[str]) -> list[tuple[str, str]]:
    out = []
    for cell, after in zip(cells, [*cells[1:], ""], strict=False):
        if m := _VALUE.fullmatch(cell):
            sign = "-" if re.match(r"\$?\s*[-(]", cell) else ""
            share = "%" if "%" in cell or re.fullmatch(r"\)?\s*%\s*\)?", after) else ""
            out.append((m[1], f"{sign}{m[1]}{share}"))
        elif _EMPTY.fullmatch(cell):
            out.append(("", ""))
    return out


def fiscal_years(row: Row, report_year: int | None) -> tuple[int, ...]:
    """The years above the columns, as the company counts them."""
    if row.dates and report_year is not None and row.years:
        latest = max(row.years)
        return tuple(y - (latest - report_year) for y in row.years)  # "January 31, 2026": 2025
    return row.years


def _column_years(row: Row, value: str, report_year: int | None) -> set[int]:
    """The years the figure can belong to; empty when the table does not tell."""
    years = fiscal_years(row, report_year)
    if report_year is not None and years and max(years) > report_year:
        return set()  # payments due in later years, often with a total in front
    count = len(years)
    if count < 2 or len(row.values) < count:  # fewer cells than years: one of them is empty
        return set()
    if len(row.values) == count:
        return {year for year, cell in zip(years, row.values, strict=True) if cell == value}
    if len(set(years)) != count:
        return set()  # tables side by side
    out: set[int] = set()
    for i, cell in enumerate(row.values):
        if cell != value:
            continue
        # More cells than years: the years repeat (one group of columns after the other), or
        # each year has several cells (an amount and its share).
        for width in range(1, -(-len(row.values) // count) + 1):
            if i // width < count:
                out.add(years[i // width])
        out.add(years[i % count])
    return out


_FILLER = frozenset(
    re.findall(
        r"\w+",
        "the a an and of in from to for by on at its s total net fiscal year segment revenue"
        " sale amount reported loss income",
    )
)


# A note's sign, a unit or the other sign of a result: "[a]", "(billions)", "(loss)".
_ASIDE = re.compile(
    r"[\[(](?:[^\])]{0,3}|(?:in )?(?:thousands|millions|billions)|percent"
    r"|loss|losses|decrease)[\])]"
)


# "Total stores beginning of period | 1,308 | 1,264"
_AT_THE_START = re.compile(r"\b(?:beginning|start|opening)\b", re.IGNORECASE)


def _larger(row: str, item: str) -> bool:
    """The row "Subscription and support" is not the item "Support", but more than it."""
    parts = re.split(r"\band\b|&|,", row.lower())
    return len(parts) > 1 and _words(item) in [_words(part) for part in parts if part.strip()]


def _same_start(row: str, item: str) -> bool:
    """ "Net income" is also said for "Net income attributable to Medtronic", and "Long-term
    debt" for "Long-term debt, less current portion"."""
    return row.lower().startswith(item.strip().lower())


_TOTAL = re.compile(r"\btotal\b", re.IGNORECASE)


def _total_of(total: Row, table: Sequence[Row], item: str) -> bool:
    """A row without a name is the total of the rows above it. When the item asked for is one
    of these, the total is not its figure: "Casino | 5,734", "Rooms | 3,057", "8,791"."""
    if _TOTAL.search(item) or _words(item) <= _FILLER:
        return False  # "Net sales" can be a row and also what the whole group is called
    above = table[: next(i for i, r in enumerate(table) if r is total)]
    for row in reversed(above):
        if not row.label or row.years != total.years or _TOTAL.search(row.label):
            return False
        if _words(row.label) == _words(item):
            return True
    return False


def _words(label: str) -> frozenset[str]:
    text = _ASIDE.sub(" ", label.lower())
    words = {re.sub(r"(?<!s)s$", "", w) for w in re.findall(r"[a-z\d&]+", text)}
    return frozenset(words - _FILLER or words)


# "Fiscal 2023 | $ 117.8", "2027", "Thereafter": what has to be paid in each later year.
_LATER = re.compile(
    r"(?:(?:in |fiscal(?: year)? |FY ?|years? ending )?((?:19|20)\d{2})(?: and thereafter)?"
    r"|(?:there)?after(?: (?:fiscal )?\d{4})?|later years?):?",
    re.IGNORECASE,
)
_ASKS_PAYMENTS = re.compile(
    r"\b(?:due|matur\w*|pay|payments?|next|future|later|schedule[ds]?)\b", re.IGNORECASE
)
_FEWEST_LATER = 2  # one later year can be a date of something else


def _payments(passage: str, report: int | None) -> dict[int, set[str]]:
    """The figures of a schedule, by the later year in which they are due; under 0 those of
    "Thereafter". Empty when a figure could also be one of the year of the report."""
    if report is None:
        return {}
    due: dict[int, set[str]] = {}
    others: set[str] = set()
    now: set[str] = others
    for line in passage.split("\n"):
        cells = [c.strip() for c in line.split(" | ")]
        named = [c for c in cells if not _NO_VALUE.fullmatch(c)]
        if not named:
            continue
        later = _LATER.fullmatch(named[0])
        heads_columns = later and len(named) > 1 and _LATER.fullmatch(named[1])
        if later and not heads_columns and int(later[1] or report + 1) > report:
            now = due.setdefault(int(later[1] or 0), set())
            named = named[1:]
        elif not _VALUE.fullmatch(named[0]) or heads_columns:
            now = others
        now |= {m[1] for c in named if (m := _VALUE.fullmatch(c))}
    if len(due.keys() - {0}) < _FEWEST_LATER:
        return {}
    return {year: figures - others for year, figures in due.items()}


def _is_payment(claim: Claim, passages: Sequence[str], reports: Sequence[int | None]) -> bool:
    """The figure is what has to be paid in another year than the answer says: "Operating lease
    liabilities, 2022: $117.8 million", which General Mills pays in fiscal 2023."""
    found = [_payments(p, r) for p, r in zip(passages, reports, strict=True)]
    with_it = [p for p in passages if claim.value in p]
    due = [{y for y, figures in f.items() if claim.value in figures} for f in found]
    holds = [years for years in due if years]
    return bool(holds) and len(holds) == len(with_it) and all(claim.year not in y for y in holds)


def misplaced(
    answer: str, passages: Sequence[str], sources: Sequence[str], question: str = ""
) -> tuple[Fault, Claim] | None:
    """The first figure that its own table gives for another year or another row, or that an
    older report cannot give for the year of the answer. `sources`
    are the names of the passages, "KO 10-K FY2025, Item 8"."""
    tables = [rows(p) for p in passages]
    for claim in claims(answer) or _bare_claim(answer, question):
        cited = [i - 1 for i in claim.sources if 0 < i <= len(passages)]
        if not cited:
            continue
        reports = [report_year(sources[i]) for i in cited]
        older = all(year is not None and year < claim.year for year in reports)
        if older and not any(_given_for(claim, passages[i], tables[i]) for i in cited):
            return "report", claim
        if _in_text(claim.value, [passages[i] for i in cited]):
            continue
        if not _ASKS_PAYMENTS.search(question) and _is_payment(
            claim, [passages[i] for i in cited], reports
        ):
            return "year", claim
        hits = [(i, r) for i in cited for r in tables[i] if claim.value in r.values]
        if not hits:
            continue
        same = [(i, r) for i in cited for r in tables[i] if _words(r.label) == _words(claim.label)]
        right_row = [hit for hit in hits if hit in same]
        if not right_row and (same or all(_larger(r.label, claim.label) for _, r in hits)):
            if all(
                not _same_start(r.label, claim.label)
                if r.label
                else _total_of(r, tables[i], claim.label)
                for i, r in hits
            ):
                return "row", claim
            continue
        possible: set[int] = set()
        for i, row in right_row or hits:
            found = _column_years(row, claim.value, report_year(sources[i]))
            if not found:
                break
            if _AT_THE_START.search(row.label) and not _AT_THE_START.search(claim.label):
                found = {year - 1 for year in found}  # the figure at the end of the year before
            possible |= found
        else:
            if claim.year not in possible:
                return "year", claim
    return None


def _given_for(claim: Claim, passage: str, table: Iterable[Row]) -> bool:
    """The passage gives the figure for the year itself, as in "Notes due 2028 | 2,550"."""
    rows_with_it = [r for r in table if claim.value in r.values]
    if any(claim.year in r.years or printed(claim.year, [r.label]) for r in rows_with_it):
        return True
    return any(claim.value in line and printed(claim.year, [line]) for line in passage.split("\n"))


def _in_text(value: str, passages: Iterable[str]) -> bool:
    """The figure also stands in a sentence, which can name another year or item."""
    number = re.compile(rf"(?<![\d,.]){re.escape(value)}(?!\d|[,.]\d)")
    return any(
        number.search(line)
        for passage in passages
        for line in passage.split("\n")
        if " | " not in line and len(line) > 40
    )
