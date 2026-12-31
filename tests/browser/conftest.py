"""The real app with a stand-in for the model, the library and the SEC, and a browser.

Runs with `uv run --group browser pytest tests/browser` and in CI. It uses the installed
Chrome, or the browser that BROWSER_PATH names. Without Playwright these tests are left out.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from importlib.util import find_spec
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
import uvicorn

from finsight.api import create_app
from finsight.config import Settings
from finsight.llm import FakeLLM
from finsight.prompts import Message
from finsight.rag.directory import ListedCompanies
from finsight.rag.index import Chunk
from finsight.rag.live import LoadStatus
from finsight.schemas import Filters
from finsight.sec.documents import Documents
from finsight.sec.edgar import FilingRef
from finsight.sec.parts import Found, PartFigure, Reading, find
from finsight.sec.series import SeriesLookup
from finsight.service import Passage

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

if find_spec("playwright") is None:  # not installed by default
    collect_ignore_glob = ["test_*.py"]

PASSAGE = (
    "Total net sales were $383,285 million in fiscal 2023 and $394,328 million in fiscal 2022. "
    "Research and development expense was $29,915 million in fiscal 2023."
)
TABLE = "Store count | 2023 | 2022\nRetail stores in China | 54 | 51"
# As in a real report: the figure stands far down, in a row whose "$" and "%" are cells.
LONG_PASSAGE = (
    "Net cash used in investing activities was approximately $819 million in fiscal 2023, "
    "primarily related to our capital expenditures. " + "Costs to open new stores. " * 40 + "\n"
    "Our capital expenditures are set forth in the table below:\n"
    "($ millions) | 2023 | 2022 | 2021\n"
    "Distribution and transportation | $ | 297 | $ | 260 | $ | 306\n"
    "New stores | 232 | 193 | 297\n"
    "Change | (5 | %) | 2 | % | \u2014 | %\n"
    "2023 | 2022\n"
    "Total capital expenditures | $ | 819 | $ | 720"
)
# The company's own free cash flow, which is not the filed 99,584 (see `Sec`).
FREE = (
    "Free cash flow\n2023 | 2022\nCash from operations | $ 110,543 | $ 122,151\n"
    "Free cash flow | $ 98,000 | $ 111,443"
)
SALES = {2021: 365_817, 2022: 394_328, 2023: 383_285}  # USD millions


# The SEC's list. Tesla is missing in it, so its ticker has to be typed.
LISTED = [
    ("AAPL", 320193, "Apple Inc."),
    ("MSFT", 789019, "MICROSOFT CORP"),
    ("SBUX", 829224, "STARBUCKS CORP"),
    ("TGT", 27419, "TARGET CORP"),
    ("CBDY", 1586554, "Target Group Inc."),
]


class Library:
    """Apple and Microsoft, one passage; `added` holds the companies a visitor loads."""

    def __init__(self) -> None:
        self.names = {"AAPL": "Apple Inc.", "MSFT": "MICROSOFT CORP"}
        self.index = SimpleNamespace(
            companies=self.names,
            catalog=self.catalog,
            size=1,
            report=lambda ticker, year: [
                Chunk("c", ticker, "Apple Inc.", year, "Item 7", text)
                for text in (PASSAGE, TABLE, LONG_PASSAGE, FREE)
            ],
        )

    def catalog(self) -> dict[str, tuple[str, set[int]]]:
        return {ticker: (name, {2022, 2023}) for ticker, name in self.names.items()}

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
        found = [Passage(PASSAGE, "Apple 10-K FY2023, Item 8")]
        if "stores" in question:
            found = [Passage(TABLE, "Apple 10-K FY2023, Item 7")]
        if "transportation" in question:
            found = [Passage(LONG_PASSAGE, "Apple 10-K FY2023, Item 7")]
        known = "|".join(name.split()[0] for t, name in self.names.items() if t != "MSFT")
        return found if re.search(known, question, re.IGNORECASE) else []


class Loader:
    """Adds a company at once; "FAIL" is a ticker the SEC does not know."""

    def __init__(self, library: Library) -> None:
        self.library = library
        self.done: dict[str, LoadStatus] = {}

    def would_start(self, ticker: str, year: int | None) -> bool:
        return ticker not in self.done

    def status(self, ticker: str, year: int | None) -> LoadStatus | None:
        return self.done.get(ticker)

    def request(
        self, ticker: str, year: int | None, on_done: Callable[[LoadStatus], None]
    ) -> LoadStatus:
        if ticker == "FAIL":
            status = LoadStatus(ticker, "failed", "The SEC lists no company with this ticker.")
        else:
            name = next((name for t, _, name in LISTED if t == ticker), "Tesla, Inc.")
            self.library.names[ticker] = name
            status = LoadStatus(ticker, "ready", "", year, name, year or 2025)
        self.done[ticker] = status
        on_done(status)
        # The page then asks for the state, as it does while a report is loading.
        return LoadStatus(ticker, "reading", "Reading the report", year)


class Sec:
    def lookup(self, ticker: str) -> tuple[int, str]:
        return 320193, "Apple Inc."

    def company_facts(self, cik: int) -> dict[str, Any]:
        def row(year: int, millions: float) -> dict[str, Any]:
            return {
                "val": millions * 1e6,
                "start": f"{year - 1}-10-01",
                "end": f"{year}-09-30",
                "filed": f"{year}-11-03",
                "accn": f"0000320193-{year % 100}-000106",
                "form": "10-K",
            }

        # With two amounts for 2023, the model has to read the report of that year.
        filed = {
            "Revenues": [row(year, millions) for year, millions in SALES.items()],
            "SalesRevenueNet": [row(2023, 383_000)],
            "NetCashProvidedByUsedInOperatingActivities": [row(2023, 110_543)],
            "PaymentsToAcquirePropertyPlantAndEquipment": [row(2023, 10_959)],
        }
        facts = {tag: {"units": {"USD": rows}} for tag, rows in filed.items()}
        return {"cik": cik, "facts": {"us-gaap": facts}}


class Filings:
    def reports(self, ticker: str) -> list[FilingRef]:
        """The 10-Ks behind the figures of `Sec`; "Apple" is the name in the passages here."""
        return [
            FilingRef(
                ticker, "Apple Inc.", 320193, f"0000320193-{year % 100}-000106",
                f"aapl-{year}.htm", f"{year}-09-30", year, f"{year}-11-03",
            )
            for year in sorted(SALES, reverse=True)
        ]  # fmt: skip


class Parts:
    """Apple's Americas segment of 2023, which the report gives in two ways."""

    figures = tuple(
        PartFigure("revenue", "Americas", "Americas", "segment", 2023, "2023-09-30", v, True, name)
        for v, name in ((162_560e6, "Net sales"), (170_000e6, "Total revenues"))
    )

    def find(
        self, reading: Reading, companies: Mapping[str, str]
    ) -> tuple[Found, FilingRef] | None:
        ref = FilingRef(
            "AAPL", "Apple Inc.", 320193, "0000320193-23-000106", "a.htm", "", 2023, "2023-11-03"
        )
        hit = find(reading, self.figures, 2023, companies)
        return (hit, ref) if hit and reading.year == 2023 else None


class Model:
    """Answers with a figure of the passage. `wait` holds every answer back until it is set."""

    def __init__(self) -> None:
        self.wait = threading.Event()
        self.wait.set()

    def reply(self, messages: Sequence[Message]) -> str:
        assert self.wait.wait(20)
        prompt = messages[-1]["content"]
        question = prompt.lower().rsplit("question", 1)[-1]
        if "pasted" in prompt:
            return "Total revenue: $777 million [Source 1]"
        if "share" in question:
            return (
                "Inputs:\nA = Research and development, 2023: $29,915 million [Source 1]\n"
                "B = Total net sales, 2023: $383,285 million [Source 1]\n"
                "Formula: A / B * 100\nAnswer: 7.8% [Source 1]"
            )
        if "transportation" in question:
            return "Distribution and transportation, 2023: $297 million [Source 1]"
        if "made up" in question:
            return "Total net sales were $999,999 million [Source 1]"
        if "stores" in question:  # always the figure of 2023
            return f"Retail stores in China, {2022 if '2022' in question else 2023}: 54 [Source 1]"
        year = 2022 if "2022" in question else 2023
        return f"Total net sales, {year}: ${SALES[year]:,} million [Source 1]"


class Site:
    def __init__(self) -> None:
        self.model = Model()
        library = Library()
        settings = Settings(
            backend="fake",
            answer_format="show_work",
            rate_limit_per_minute=10_000,
            company_loads_per_hour=10_000,
            answer_cache_size=0,
        )
        app = create_app(settings, llm=FakeLLM(self.model.reply), retriever=library)
        self.server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        end = time.monotonic() + 20
        while not self.server.started:
            assert time.monotonic() < end, "the app did not start"
            time.sleep(0.02)
        app.state.loader = Loader(library)
        app.state.service.series = SeriesLookup(
            Sec,
            lambda: dict(library.names),
            lambda: {ticker: years for ticker, (_, years) in library.catalog().items()},
        )
        app.state.service.parts = Parts()
        app.state.service.documents = Documents(Filings, wait_s=20)
        app.state.service.listed = ListedCompanies(lambda: SimpleNamespace(listed=lambda: LISTED))
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"

    def close(self) -> None:
        self.model.wait.set()
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture
def site() -> Iterator[Site]:
    running = Site()
    yield running
    running.close()


@pytest.fixture(scope="package")  # an open browser would stop the async tests that follow
def browser() -> Iterator[Browser]:
    from playwright.sync_api import sync_playwright

    path = os.environ.get("BROWSER_PATH")
    with sync_playwright() as p:
        started = (
            p.chromium.launch(executable_path=path) if path else p.chromium.launch(channel="chrome")
        )
        yield started
        started.close()


# A laptop, a small laptop and a phone.
SIZES = {"laptop": (1440, 900), "small laptop": (1280, 640), "phone": (390, 664)}


@pytest.fixture(params=SIZES)
def page(request: pytest.FixtureRequest, site: Site, browser: Browser) -> Iterator[Page]:
    """The chat page in a new browser. An error in the page's script fails the test."""
    width, height = SIZES[request.param]
    context = browser.new_context(viewport={"width": width, "height": height}, base_url=site.url)
    context.set_default_timeout(8000)
    opened = context.new_page()
    errors: list[str] = []
    opened.on("pageerror", lambda e: errors.append(str(e)))
    opened.goto("/")
    yield opened
    context.close()
    assert not errors
