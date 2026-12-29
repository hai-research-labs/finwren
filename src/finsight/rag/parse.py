"""10-K HTML -> clean text -> sections (Item 1, 1A, 7, ...) -> word chunks.

Why sections: questions map to sections (risks -> Item 1A, results -> Item 7,
numbers -> Item 8), and the section name in a citation helps the user verify.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag

SECTION_TITLES = {
    "1": "Business",
    "1A": "Risk Factors",
    "1B": "Unresolved Staff Comments",
    "1C": "Cybersecurity",
    "2": "Properties",
    "3": "Legal Proceedings",
    "4": "Mine Safety Disclosures",
    "5": "Market for Common Equity",
    "6": "Reserved",
    "7": "Management's Discussion and Analysis",
    "7A": "Market Risk",
    "8": "Financial Statements",
    "9": "Changes in Accountants",
    "9A": "Controls and Procedures",
    "9B": "Other Information",
    "9C": "Foreign Jurisdictions",
    "10": "Directors and Governance",
    "11": "Executive Compensation",
    "12": "Security Ownership",
    "13": "Relationships and Transactions",
    "14": "Accountant Fees",
    "15": "Exhibits",
    "16": "Form 10-K Summary",
}

_ITEM = re.compile(
    r"^\s*item\s*(1[0-6]|[1-9][a-c]?)\s*[\.:\-\u2014\u2013]?",
    re.IGNORECASE | re.MULTILINE,
)


# Lines that html_to_text puts around a table of figures, and the character it puts before a
# row of column names. chunk_text reads them and leaves them out.
TABLE_START, TABLE_END, COLUMN_NAMES = "\ue000", "\ue001", "\ue002"
_CELL_WORDS = 40  # a longer cell holds text, not a label or a figure
_NUMBER_CELL = re.compile(r"[-($\s]*\d[\d,]*(?:\.\d+)?[)%\s]*")
_YEAR = r"(?:19|20)\d{2}"
_NAME_CELL = re.compile(rf"(?:FY\s?)?{_YEAR}|\(?\w\)|\d(?:st|nd|rd|th).*", re.IGNORECASE)


def html_to_text(html: str, mark_tables: bool = False) -> str:
    """Visible text with paragraph breaks. Drops scripts, styles and hidden XBRL headers.

    With mark_tables, a row of a table is always one line, and the marks above
    tell chunk_text where a table begins and ends and which rows name its columns. The
    training data was made without that."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "title", "meta"]):
        tag.decompose()
    for tag in soup.find_all(style=re.compile(r"display:\s*none", re.IGNORECASE)):
        tag.decompose()
    for tag in soup.find_all(re.compile(r"^ix:header$", re.IGNORECASE)):
        tag.decompose()

    if mark_tables:
        for table in soup.find_all("table"):
            if not table.find("table"):  # an outer table only arranges the page
                _mark(soup, table)

    # Block elements end a paragraph; table cells are separated by " | ".
    for cell in soup.find_all(["td", "th"]):
        cell.append(" | ")
    for block in soup.find_all(["p", "div", "tr", "br", "li", "h1", "h2", "h3", "h4", "table"]):
        block.append("\n")

    text = soup.get_text()
    text = text.replace("\xa0", " ")
    lines = [
        re.sub(r"[ \t|]+\|", " |", re.sub(r"[ \t]+", " ", ln)).strip(" |")
        for ln in text.split("\n")
    ]
    out: list[str] = []
    for ln in lines:
        if ln:
            out.append(ln)
        elif out and out[-1] != "":
            out.append("")
    return "\n".join(out).strip()


def _mark(soup: BeautifulSoup, table: Tag) -> None:
    """Put each row on one line, and mark the table when it is one of figures."""
    lines: list[tuple[Tag, list[str]]] = []
    for row in table.find_all("tr"):
        texts = []
        for between in row.find_all(string=True, recursive=False):
            between.replace_with(" ")  # line breaks of the file between the cells
        for cell in row.find_all(["td", "th"]):
            for block in cell.find_all(["p", "div", "br", "li"]):
                block.insert_after(" ")
            text = " ".join(cell.get_text().replace("\u200b", "").split())
            if len(text.split()) > _CELL_WORDS:
                continue
            cell.clear()
            cell.append(text)
            if text:
                texts.append(text)
        lines.append((row, texts))
    with_figures = [_has_figures(texts) for _, texts in lines]
    if sum(with_figures) < 2:
        return
    top = [texts for _, texts in lines[: with_figures.index(True)]]
    while top and not (len(top[-1]) > 1 or _names_columns(top[-1])):
        top.pop()  # "Current assets:" names the rows below it, not the columns
    for i, (row, texts) in enumerate(lines):
        # Later rows of years start a second part of the table with columns of its own.
        if texts and (i < len(top) or (not with_figures[i] and _names_years(texts))):
            row.insert(0, soup.new_string(COLUMN_NAMES))
    table.insert_before(soup.new_string(f"\n{TABLE_START}\n"))
    table.insert_after(soup.new_string(f"\n{TABLE_END}\n"))


def _has_figures(cells: Sequence[str]) -> bool:
    """A row of the table's body: something else than a year stands beside its label."""
    return any(_NUMBER_CELL.fullmatch(c) and not _NAME_CELL.fullmatch(c) for c in cells[1:])


def _names_columns(cells: Sequence[str]) -> bool:
    """A line of its own that belongs to the columns: "(In millions)", "December 31, 2022"."""
    return any(re.search(r"^\(|\d|\b(?:thousands|millions|billions)\b", c, re.I) for c in cells)


def _names_years(cells: Sequence[str]) -> bool:
    return any(re.search(rf"\b{_YEAR}$", c) and len(c.split()) <= 8 for c in cells)


@dataclass(frozen=True)
class Section:
    item: str  # "1A"
    title: str  # "Risk Factors"
    text: str


# Running page headers and footers: "PART I", "Item 1A" (no title), "Item 1B, 1C", "42".
_PAGE_NOISE = re.compile(
    r"^\s*(?:part\s+[ivx]+|(?:part\s+[ivx]+\s*)?item\s*[0-9]{1,2}[a-c]?(?:\s*,\s*[0-9]{1,2}[a-c]?)*|\d{1,3})\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def split_sections(text: str) -> list[Section]:
    """Split on 'Item N.' headings.

    Two things make this harder than it looks:
    - The table of contents repeats every heading, so for each item the longest
      span wins (the real section, not the TOC line).
    - Some filers (Microsoft, for example) repeat "Item 1A" as a running header on
      every page. Consecutive headings of the same item are therefore merged into
      one span, and the header lines themselves are removed from the text.
    """
    matches = list(_ITEM.finditer(text))
    if not matches:
        return [Section(item="", title="Full document", text=text)]

    # Runs of consecutive matches with the same item: (item, start, end).
    runs: list[tuple[str, int, int]] = []
    for m, nxt in zip(matches, [*matches[1:], None], strict=True):
        item = m.group(1).upper()
        end = nxt.start() if nxt else len(text)
        if runs and runs[-1][0] == item:
            runs[-1] = (item, runs[-1][1], end)
        else:
            runs.append((item, m.start(), end))

    best: dict[str, str] = {}
    for item, start, end in runs:
        body = _clean_body(text[start:end])
        if len(body) > len(best.get(item, "")):
            best[item] = body

    order = list(SECTION_TITLES)
    items = sorted(best, key=lambda i: order.index(i) if i in order else len(order))
    return [Section(item=i, title=SECTION_TITLES.get(i, f"Item {i}"), text=best[i]) for i in items]


def _clean_body(body: str) -> str:
    body = _PAGE_NOISE.sub("", body)
    return re.sub(r"\n{3,}", "\n\n", body).strip()


# A financial statement's title line: "CONSOLIDATED STATEMENTS OF INCOME",
# "Apple Inc. CONSOLIDATED BALANCE SHEETS" (no page number, so not a contents line).
_STATEMENT_TITLE = re.compile(
    r"^(?:[A-Za-z.,&' ]+\s)?consolidated\s+"
    r"(?:balance\s+sheets?|statements?\s+of\s+[A-Za-z ,'\u2019()-]+)$",
    re.IGNORECASE,
)
# The row naming a table's columns by year: "2023 | 2024 | 2025".
_YEAR_ROW = re.compile(r"(?:19|20)\d{2}.*\|.*(?:19|20)\d{2}")
_MAX_HEADER_LINES = 5


def is_statement_title(line: str) -> bool:
    """Upper-case with an optional company name before it, or starting with
    "Consolidated": not a row label such as "Total amounts included on the
    Consolidated Statements of Income"."""
    if len(line.split()) > 12 or not _STATEMENT_TITLE.match(line):
        return False
    return line.isupper() or line.lower().startswith("consolidated")


def chunk_text(
    text: str, max_words: int = 300, overlap_words: int = 50, table_headers: bool = False
) -> list[str]:
    """Pack whole paragraphs into chunks of about max_words. A paragraph longer than
    max_words is cut into windows with overlap, so no sentence is lost at a boundary.

    With table_headers, a financial statement starts a new chunk, and a chunk that
    continues a table begins with the table's title and column names. Otherwise the line
    "Revenues | 307,394 | 350,018" has no years to tell its columns apart. Text from
    html_to_text(mark_tables=True) says where each table begins and ends. Without those
    marks only the financial statements are known, by their titles."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    marked = TABLE_START in paragraphs
    header = _MarkedHeader() if marked else _StatementHeader()
    chunks: list[str] = []
    current: list[str] = []
    count = 0

    def flush() -> None:
        nonlocal current, count
        if current:
            chunks.append("\n".join(current))
        current, count = [], 0

    for line in paragraphs:
        if line in (TABLE_START, TABLE_END):
            header.read(line)
            continue
        para = line.replace(COLUMN_NAMES, "").strip(" |")
        words = para.split()
        if not words:
            continue
        # A list of statement titles stays in one chunk.
        if table_headers and is_statement_title(para) and current != header.lines:
            flush()
        elif len(words) > max_words:
            flush()
            header.read(line)
            step = max_words - overlap_words
            for start in range(0, len(words), step):
                chunks.append(" ".join(words[start : start + max_words]))
                if start + max_words >= len(words):
                    break
            continue
        # A chunk holding only a table's header never stands alone.
        elif count + len(words) > max_words and (not table_headers or current != header.lines):
            flush()
            if table_headers and header.complete and "|" in para:
                above = header.above(line)
                if len(words) <= max_words // 2:  # a cell full of text is no row of figures
                    current, count = above, _words(above)
        current.append(para)
        count += len(words)
        header.read(line)
    flush()
    return chunks


class _StatementHeader:
    """The title and column lines of the financial statement being read, found by its title."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.complete = False

    def above(self, line: str) -> list[str]:
        """What a chunk that starts with this line of the table repeats."""
        return list(self.lines)

    def read(self, line: str) -> None:
        if is_statement_title(line):
            self.lines, self.complete = [line], False
        elif len(line.split()) > 300 or line.lower().startswith("see accompanying notes"):
            self.lines, self.complete = [], False
        elif self.lines and not self.complete:
            self.lines.append(line)
            if _YEAR_ROW.search(line):
                self.complete = True
            elif len(self.lines) >= _MAX_HEADER_LINES:  # a contents list, not a table
                self.lines = []


class _MarkedHeader:
    """The same for every table, from the marks of html_to_text."""

    def __init__(self) -> None:
        self.title: list[str] = []  # the short lines right above the table
        self.columns: list[str] = []
        self.complete = False  # inside a table
        self._body = False

    @property
    def lines(self) -> list[str]:
        return self.title + self.columns

    def above(self, line: str) -> list[str]:
        return list(self.title) if line.startswith(COLUMN_NAMES) else self.lines

    def read(self, line: str) -> None:
        if line == TABLE_START:
            self.columns, self.complete, self._body = [], True, False
        elif line == TABLE_END:
            self.title, self.columns, self.complete = [], [], False
        elif line.startswith(COLUMN_NAMES):
            if self._body:  # a second part of the table, with columns of its own
                self.columns, self._body = [], False
            self.columns.append(line.removeprefix(COLUMN_NAMES).strip(" |"))
            while _words(self.columns) > _MAX_HEADER_WORDS:
                del self.columns[0]
        elif self.complete:
            self._body = True
        elif _PAGE_LINE.fullmatch(line):
            pass
        elif is_statement_title(line):
            self.title = [line]
        elif len(line.split()) > _MAX_TITLE_WORDS:
            self.title = []
        else:
            self.title = [*self.title, line][-_MAX_TITLE_LINES:]


_PAGE_LINE = re.compile(r"(?:F-)?\d{1,3}|table of contents|\u200b*", re.IGNORECASE)
_MAX_TITLE_LINES, _MAX_TITLE_WORDS, _MAX_HEADER_WORDS = 3, 14, 60


def _words(lines: Sequence[str]) -> int:
    return sum(len(line.split()) for line in lines)
