"""The app as it starts on the server, with stand-ins only at its edges: the SEC's site, the
language model's text and the embedding model. Everything between them is the real code."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from finsight.api import create_app
from finsight.config import Settings
from finsight.llm import FakeLLM
from finsight.prompts import Message
from finsight.rag import index as index_module
from finsight.rag import store as store_module
from finsight.rag.index import Chunk, HybridIndex
from tests.helpers import HashEmbedder
from tests.integration.sec_site import FIGURES, SecSite

SALES = FIGURES["AAPL"]["Revenues"]
PASSAGES = [
    Chunk(
        "a1",
        "AAPL",
        "Apple Inc.",
        2023,
        "Item 7. MD&A",
        f"Total net sales were ${SALES[2023]:,} million in fiscal 2023 and "
        f"${SALES[2022]:,} million in fiscal 2022.",
    ),
    Chunk(
        "b1",
        "BA",
        "BOEING CO",
        2022,
        "Item 7. MD&A",
        "Total net sales were $66,608 million in fiscal 2022.",
    ),
    Chunk(
        "a3",
        "AAPL",
        "Apple Inc.",
        2023,
        "Item 7. MD&A",
        "Store count | 2023 | 2022\n"
        "Retail stores in China | 54 | 51\nRetail stores in Japan | 12 | 10",
    ),
    Chunk(
        "a4",
        "AAPL",
        "Apple Inc.",
        2023,
        "Item 7. MD&A",
        "$ in millions | 2023 | 2022\nNet income of the retail stores | 1,250.5 | 1,100.4",
    ),
    *(
        Chunk(f"b{n}", "BA", "BOEING CO", 2022, "Item 7. MD&A", f"{part}\n2022 | 2021\n{rows}")
        for n, (part, rows) in enumerate(
            (
                ("Civil", "Simulator hours | 700 | 600\nCrew days booked | 30 | 20"),
                ("Military", "Simulator hours | 200 | 100\nCrew days booked | 50 | 40"),
                ("Company", "Crew days booked | 90 | 70"),
                ("Services", "Crew days booked | 10 | 10"),
            ),
            start=2,
        )
    ),
    Chunk(
        "b9",
        "BA",
        "BOEING CO",
        2022,
        "Item 7. MD&A",
        "Commercial Airplanes\nTotal revenue increased 33% in 2022 due to higher deliveries.\n"
        "Boeing\nTotal revenue increased by $4,322 million, or 7%, due to higher deliveries.",
    ),
    Chunk(
        "b10",
        "BA",
        "BOEING CO",
        2021,
        "Item 7. MD&A",
        "Commercial Airplanes\nTotal revenue increased 20.5% to $19,493 million in 2021 due to "
        "higher deliveries of the smaller models.",
    ),
    # One row name for a division, without the years above it, and for every division and the whole.
    Chunk(
        "b11",
        "BA",
        "BOEING CO",
        2022,
        "Item 7. MD&A",
        "Flight training center profit | 12 | 11 | 9\nFlight training center margin % | 12.1 | % "
        "| 12.2 | % | 13.7 | % | (0.1) | ppts.",
    ),
    Chunk(
        "b12",
        "BA",
        "BOEING CO",
        2022,
        "Item 7. MD&A",
        "The margins are reconciled below.\n2022\nCommercial Division | Defense Division | "
        "Consolidated\nHours sold | 57 | 81 | 138\n"
        "Flight training center margin % | 12.1 | % | 24.2 | % | 15.7 | %",
    ),
    Chunk(
        "o1",
        "ORLY",
        "O REILLY AUTOMOTIVE INC",
        2022,
        "Item 7. MD&A",
        "2022 | 2021\nMexico store count | 42 | 25",
    ),
    Chunk("a2", "AAPL", "Apple Inc.", 2023, "Item 1A. Risk Factors", "Supply chain risk in Asia."),
    Chunk(
        "a5",
        "AAPL",
        "Apple Inc.",
        2023,
        "Item 7. MD&A",
        "The gross margin percentage increased during 2023 compared to 2022, primarily due to "
        "cost savings and a different mix of products.",
    ),
]


def read_the_passage(messages: Sequence[Message]) -> str:
    """What a careful model does: the figure of the asked year, from the source that has it."""
    prompt = messages[-1]["content"]
    asked = prompt.lower().rsplit("question", 1)[-1]
    if not re.search("sales|total revenue", asked):
        return "Insufficient verified data in the provided sources."
    year = next(iter(re.findall(r"20\d\d", asked)), "2023")
    for number, text in re.findall(r"\[Source (\d+)\]\n(.*?)(?=\n\n|\Z)", prompt, re.DOTALL):
        if m := re.search(rf"sales were [^.]*?\$([\d,]+)\s+million in\s+fiscal {year}", text):
            return f"Total net sales, {year}: ${m[1]} million [Source {number}]"
    return "Insufficient verified data in the provided sources."


@pytest.fixture
def sec(monkeypatch: pytest.MonkeyPatch) -> SecSite:
    site = SecSite()
    client = httpx.Client
    monkeypatch.setattr(
        "finsight.sec.edgar.httpx.Client",
        # The module is httpx's own, so this also reaches the clients of the models' servers.
        lambda **kw: (
            client(**kw) if "base_url" in kw else client(transport=httpx.MockTransport(site), **kw)
        ),
    )
    return site


@pytest.fixture(params=["memory", "qdrant"])
def settings(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Settings:
    """The server's settings, once with the passages in memory and once in Qdrant."""
    HybridIndex.build(PASSAGES, HashEmbedder()).save(tmp_path / "index")
    monkeypatch.setattr(index_module, "FastEmbedder", HashEmbedder)
    database = store_module.connect(":memory:")  # outlives a restart of the app, as on the server
    monkeypatch.setattr(store_module, "connect", lambda url: database)
    return Settings(
        backend="fake",
        answer_format="show_work",
        library_dir=tmp_path / "index",
        qdrant_url="http://qdrant:6333" if request.param == "qdrant" else "",
        min_similarity=0.0,
        sec_edgar_user_agent="FinWren tests tests@example.com",
        rate_limit_per_minute=1000,
        company_loads_per_hour=100,
        database_file=tmp_path / "state" / "finsight.db",
        metrics_file=tmp_path / "state" / "metrics.json",
    )


Start = Callable[..., TestClient]


@pytest.fixture
def only_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """No figure comes from filed data or a table by itself, so the checks of what the model
    writes are reached."""
    monkeypatch.setattr("finsight.sec.series.SeriesLookup.match_year", lambda *_: None)
    monkeypatch.setattr("finsight.rag.table_cell.find_cell", lambda *_, **__: None)


@pytest.fixture
def start(settings: Settings, sec: SecSite) -> Iterator[Start]:
    """Starts the app; a second call starts it again with the same files."""
    running: list[TestClient] = []

    def stop() -> None:
        while running:
            running.pop().__exit__(None, None, None)

    def begin(reply: Callable[[Sequence[Message]], str] = read_the_passage) -> TestClient:
        stop()
        client = TestClient(create_app(settings, llm=FakeLLM(reply)))
        running.append(client.__enter__())
        return client

    yield begin
    stop()
