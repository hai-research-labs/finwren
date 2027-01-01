"""Multi-year questions ("Walmart's total revenue from 2018 to 2026", "in 2018 and 2022") answered
from the SEC's XBRL data instead of the language model.

A question about several years asks for one figure per year, and for no other
year. Answered from report text, that needs one model answer per year (about
20 s each on the server) and every report loaded, and the model is tempted to
add the years up, or to give the years its page happens to show. Companies also
file each figure in machine-readable form (XBRL), and the SEC publishes all of a
company's figures in one JSON document ("company facts"). For standard items
(revenue, net income, total assets, ...) that gives all the years in one request,
each value tied to the 10-K it was filed in, which the answer links to.

For each fiscal year the value from the earliest 10-K that reports it is used:
the figure as originally published in that year's report, not a later
restatement. Fiscal years are labelled as in the rest of the app (finsight.sec.fiscal).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from finsight.rag.retriever import detect_tickers
from finsight.schemas import SeriesInfo, SeriesPoint
from finsight.sec import totals
from finsight.sec.asked import asked_item
from finsight.sec.facts import METRICS, Metric
from finsight.sec.fiscal import year_end_note
from finsight.sec.formulas import Query, read
from finsight.sec.judgments import Judgment, judge, starts_at
from finsight.sec.ratios import Result, calculate, filing_url
from finsight.sec.years import listed, several_years, since, up_to, years_in

log = logging.getLogger(__name__)

FACTS_SOURCE = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

_FIRST_YEAR = 2009  # about when companies began to file their figures as data
# Words that ask for a table or for a look over time, not for another item.
_PRESENTATION = re.compile(
    r"\bhow(?=\b.*\b(?:develop|evolve))|\b(?:u|pls|plot|chart|graph|draw|list|table|trend|history"
    r"|explain|develop(?:ed)?|evolved?|compare|each|every|per year|yearly|annually|over time"
    r"|over the years)\b",
    re.IGNORECASE,
)
_DIVIDENDS = re.compile(r"\bdividends\b(?!\s+paid)", re.IGNORECASE)


@dataclass(frozen=True)
class SeriesQuery:
    ticker: str
    company: str
    metric_key: str
    years: tuple[int, ...]  # in order
    held: bool = False  # a report with this year is in the library and can be read instead

    @property
    def metric(self) -> Metric:
        return METRICS[self.metric_key]


def item_over_years(text: str, ticker: str, companies: Mapping[str, str]) -> str | None:
    """The standard item that a question, given without its years, asks for. It is read as
    strictly as for the cross-check: "casino revenue" or "revenue in China" is not the
    company's total revenue."""
    text = _DIVIDENDS.sub("dividends paid", _PRESENTATION.sub(" ", text))
    asked = asked_item(text, ticker, companies)
    return asked.key if asked is not None and asked.key in METRICS else None


def annual_values(facts: dict[str, Any], metric: Metric, years: Iterable[int]) -> list[SeriesPoint]:
    """One point for each of `years`: the value as first reported in a 10-K."""
    cik = int(facts.get("cik", 0))
    first: dict[int, totals.Reported] = {}
    for r in totals.annual(facts, metric.tags, metric.kind):
        if r.year not in first or r.filed < first[r.year].filed:
            first[r.year] = r
    points = []
    for year in years:
        best = first.get(year)
        if best is None:
            points.append(SeriesPoint(fiscal_year=year, value_usd=None))
            continue
        points.append(
            SeriesPoint(
                fiscal_year=year,
                value_usd=best.value,
                period_end=best.period_end,
                filed=best.filed,
                filing_url=filing_url(cik, best.accession),
            )
        )
    return points


def certain_value(facts: dict[str, Any], metric: Metric, year: int) -> bool:
    """Whether the reports hold one amount for the item and year. Some file two, such as net
    sales beside a total with membership fees, or an amount that has a wider name, such as all
    receivables; then the report has to be read."""
    found = [r for r in totals.annual(facts, metric.tags, metric.kind) if r.year == year]
    return bool(found) and all(
        len(set(r.accepted)) == 1 and r.tag not in totals.OTHER_NAMES for r in found
    )


def money(value: float) -> str:
    return f"{'-' if value < 0 else ''}${abs(value) / 1e6:,.0f} million"


def _years_text(points: Sequence[SeriesPoint]) -> str:
    """ "2018\u20132022" without a gap, else "2018, 2020 and 2022"."""
    years = list(dict.fromkeys(p.fiscal_year for p in points))
    if len(years) > 1 and years[-1] - years[0] == len(years) - 1:
        return f"{years[0]}\u2013{years[-1]}"
    return listed(years)


def _why_missing(year: int, unit: str) -> str:
    if year < _FIRST_YEAR:
        return f"not available: the SEC's figure data starts around {_FIRST_YEAR}"
    # A growth rate from a loss, for example, has no meaning.
    also = "" if unit == "usd" else ", or no meaningful result"
    return f"not reported in a 10-K{also}"


def _point_text(point: SeriesPoint, unit: str) -> str:
    if point.ratio is not None:
        return f"{point.ratio:,.1f}%" if unit == "pct" else f"{point.ratio:,.2f}"
    if point.value_usd is None:
        return _why_missing(point.fiscal_year, unit)
    return money(point.value_usd)


def _first_upper(name: str) -> str:
    """A name at the start of a sentence; "iPhone" keeps its own capitals."""
    return name if name[1:2].isupper() else name[0].upper() + name[1:]


def series_text(info: SeriesInfo) -> str:
    """Plain-text answer (MCP clients, logs); the chat page shows a table."""
    lines = [
        f"{_first_upper(info.metric)} of {info.company}, fiscal {_years_text(info.points)}, "
        "as first reported in each year's 10-K (SEC XBRL data):"
    ]
    for p in info.points:
        note = f" ({p.note})" if p.note else ""
        year = f"FY{p.fiscal_year}{year_end_note(p.period_end)}"
        lines.append(f"{year}: {_point_text(p, info.unit)}{note}")
    return "\n".join(lines)


class Edgar(Protocol):
    def lookup(self, ticker: str) -> tuple[int, str]: ...
    def company_facts(self, cik: int) -> dict[str, Any]: ...


@dataclass
class SeriesLookup:
    """Detects questions about several years and answers them from SEC company facts."""

    edgar: Callable[[], Edgar]
    companies: Callable[[], dict[str, str]]  # ticker -> name of companies in the library
    # ticker -> fiscal years of the 10-Ks held. A one-year question about a year no
    # held report covers is answered from XBRL too, instead of "not in the report".
    years: Callable[[], dict[str, set[int]]] | None = None
    cache_s: float = 24 * 3600
    cache_size: int = 64
    _client: Edgar | None = field(default=None, init=False, repr=False)
    _cache: OrderedDict[int, tuple[float, dict[str, Any]]] = field(
        default_factory=OrderedDict, init=False, repr=False
    )
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def match(self, question: str) -> SeriesQuery | None:
        """Cheap, no network: one standard item, exactly one company the app knows,
        and either a range or list of years, or one year that no 10-K held
        for that company covers (a 10-K reports its own year and the year before)."""
        several = several_years(question)
        years, text = several or (tuple(years_in(question)), question)
        if several is None and len(years) != 1:
            return None
        known = self.companies()
        tickers = detect_tickers(question, known)
        if len(tickers) != 1:
            return None
        if len(years) == 1 and (self.years is None or self._covered(tickers[0], years[0])):
            return None
        key = item_over_years(text, tickers[0], known)
        return SeriesQuery(tickers[0], known[tickers[0]], key, years) if key else None

    def up_to_last_filed(self, question: str, ticker: str | None = None) -> str:
        """ "Boeing revenue since 2018" with the last year that the company has filed. Any other
        question as it is, without the network."""
        start = since(question)
        company = self.company(question, ticker) if start else None
        if start is None or company is None:
            return question
        last = self.latest_filed(company[0])
        return up_to(question, last) if last and last >= start else question

    def match_year(
        self, question: str, ticker: str | None = None, year: int | None = None
    ) -> SeriesQuery | None:
        """One standard item of one company for one year, whose report is held. No network.
        Read exactly as for the label "SEC verified": any other word leaves it to the report.
        `ticker` and `year`: chosen beside the question."""
        company = self.company(question, ticker)
        if company is None:
            return None
        asked = asked_item(question, company[0], self.companies())
        year = (asked.year or year) if asked else None
        if asked is None or year is None or asked.key not in METRICS:
            return None
        return SeriesQuery(*company, asked.key, (year,), held=True)

    def match_formula(self, question: str, ticker: str | None = None) -> Query | None:
        """A ratio, growth rate or average of one company the app knows. No network."""
        company = self.company(question, ticker)
        return read(question, company[0], self.companies()) if company else None

    def match_judgment(
        self, question: str, ticker: str | None = None, year: int | None = None
    ) -> Judgment | None:
        """A yes/no question about a standard item of one company. Without a year it means
        `year`, chosen beside the question, or the last one filed: only that needs the SEC."""
        company = self.company(question, ticker)
        if company is None:
            return None
        known = self.companies()
        later = max(years_in(question), default=_FIRST_YEAR - 1) + 1
        found = judge(question, company[0], known, year or later)
        if found is None or year or (years_in(question) and starts_at(question) is None):
            return found
        return judge(question, company[0], known, self.latest_filed(company[0]))

    def calculate(self, query: Query) -> tuple[Result | None, int, str]:
        """The result, None when a figure is missing, with the CIK and the SEC document."""
        cik, facts = self.facts(query.ticker)
        return calculate(query, facts), cik, FACTS_SOURCE.format(cik=cik)

    def _covered(self, ticker: str, year: int) -> bool:
        held = self.years().get(ticker, set()) if self.years else set()
        return any(y - 1 <= year <= y for y in held)

    def facts(self, ticker: str) -> tuple[int, dict[str, Any]]:
        """The company's CIK and SEC company facts, cached for a day."""
        with self._lock:
            if self._client is None:
                self._client = self.edgar()
            cik, _ = self._client.lookup(ticker)
            hit = self._cache.get(cik)
            if hit is None or time.monotonic() - hit[0] > self.cache_s:
                hit = (time.monotonic(), self._client.company_facts(cik))
                self._cache[cik] = hit
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
            self._cache.move_to_end(cik)
            return cik, hit[1]

    def latest_filed(self, ticker: str) -> int | None:
        """The last fiscal year with a 10-K in the SEC data, by the items every company files."""
        _, facts = self.facts(ticker)
        items = (METRICS[key] for key in ("revenue", "net_income", "total_assets"))
        years = [r.year for m in items for r in totals.annual(facts, m.tags, m.kind)]
        return max(years, default=None)

    def company(self, question: str, ticker: str | None = None) -> tuple[str, str] | None:
        """(ticker, name) when the request picks a company the app knows (`ticker`), or the
        question names exactly one."""
        known = self.companies()
        if ticker is not None:
            return (ticker, known[ticker]) if ticker in known else None
        tickers = detect_tickers(question, known)
        return (tickers[0], known[tickers[0]]) if len(tickers) == 1 else None

    def fetch(self, query: SeriesQuery) -> SeriesInfo | None:
        """None when a report that is held can answer with more certainty."""
        cik, facts = self.facts(query.ticker)
        if query.held and not certain_value(facts, query.metric, query.years[0]):
            return None
        return SeriesInfo(
            ticker=query.ticker,
            company=query.company,
            metric=query.metric.label,
            points=annual_values(facts, query.metric, query.years),
            source_url=FACTS_SOURCE.format(cik=cik),
        )
