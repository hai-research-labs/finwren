"""The address of each 10-K itself on sec.gov, so that a link opens the report.

The figures filed as data name a report only by its number, which gives the address of a
folder with a hundred files. The name of the report in it stands in the SEC's list of the
company's filings. That list is fetched beside the answer. When it does not come in time, the
link to the folder stays, and an answer never waits long for a link.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from finsight.schemas import AskResponse, Citation
from finsight.sec.edgar import FilingRef

log = logging.getLogger(__name__)

_FOLDER = re.compile(r"/(\d{18})/$")  # an address that ends with the number of the filing
_REPORT = re.compile(r"^(\S+) 10-K FY(\d{4})\b")  # the source of a passage


class Edgar(Protocol):
    def reports(self, ticker: str) -> list[FilingRef]: ...


@dataclass
class _Fetch:
    started: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)
    reports: list[FilingRef] | None = None  # None: not there yet, or not to be had


@dataclass
class Documents:
    """The 10-Ks of each company asked about, kept for a day."""

    edgar: Callable[[], Edgar]
    wait_s: float = 1.0  # at most, for all companies of an answer together
    kept_s: float = 24 * 3600
    retry_s: float = 600.0  # after a failure
    most: int = 200  # companies
    _client: Edgar | None = field(default=None, init=False, repr=False)
    _fetches: dict[str, _Fetch] = field(default_factory=dict, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _one: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def prepare(self, ticker: str) -> _Fetch:
        """Starts to fetch the company's list, unless it is there or on its way."""
        with self._lock:
            hit = self._fetches.get(ticker)
            if hit is not None:
                failed = hit.done.is_set() and hit.reports is None
                if time.monotonic() - hit.started <= (self.retry_s if failed else self.kept_s):
                    return hit
            fetch = self._fetches[ticker] = _Fetch()
            while len(self._fetches) > self.most:
                del self._fetches[next(iter(self._fetches))]
        threading.Thread(target=self._run, args=(ticker, fetch), daemon=True).start()
        return fetch

    def _run(self, ticker: str, fetch: _Fetch) -> None:
        try:
            with self._one:  # the client keeps to the SEC's limit for one request after another
                if self._client is None:
                    self._client = self.edgar()
                fetch.reports = self._client.reports(ticker)
        except Exception as e:  # the links to the folders stay
            log.warning("list of the filings of %s failed: %s", ticker, e)
        finally:
            fetch.done.set()

    def link(self, result: AskResponse, tickers: Iterable[str]) -> AskResponse:
        """The answer with links to the reports of these companies and of its sources."""
        sources = [*result.citations, *result.passages]
        named = {m[1] for c in sources if (m := _REPORT.match(c.source))}
        if not (sources or result.series or result.calculation):
            return result
        fetches = {t: self.prepare(t) for t in {*tickers, *named}}
        end = time.monotonic() + self.wait_s
        reports = [
            r
            for f in fetches.values()
            if f.done.wait(max(0.0, end - time.monotonic()))
            for r in f.reports or []
        ]
        by_number = {r.accession.replace("-", ""): r.url for r in reports if r.primary_document}
        by_year: dict[tuple[str, int], str] = {}
        for r in reports:  # the newest first
            if r.primary_document:
                by_year.setdefault((r.ticker, r.fiscal_year), r.url)

        def document(url: str | None) -> str | None:
            folder = _FOLDER.search(url or "")
            return by_number.get(folder[1], url) if folder else url

        def cited(citations: list[Citation]) -> list[Citation]:
            out = []
            for c in citations:
                m = _REPORT.match(c.source)
                url = by_year.get((m[1], int(m[2]))) if m else None
                out.append(c.model_copy(update={"url": url}))
            return out

        update: dict[str, object] = {
            "citations": cited(result.citations),
            "passages": cited(result.passages),
        }
        if result.series:
            points = [
                p.model_copy(update={"filing_url": document(p.filing_url)})
                for p in result.series.points
            ]
            update["series"] = result.series.model_copy(update={"points": points})
        if result.calculation:
            filings = [
                f.model_copy(update={"url": document(f.url)}) for f in result.calculation.filings
            ]
            update["calculation"] = result.calculation.model_copy(update={"filings": filings})
        return result.model_copy(update=update)
