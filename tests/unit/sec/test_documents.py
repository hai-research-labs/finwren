"""Links that open the 10-K itself. The answer must never wait long, or fail, for a link."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pytest

from finsight.schemas import AskResponse, CalculationInfo, Citation, Filing, SeriesInfo, SeriesPoint
from finsight.sec.documents import Documents
from finsight.sec.edgar import EdgarError, FilingRef

FOLDER = "https://www.sec.gov/Archives/edgar/data/320187/{}/"
OF_2022, OF_2021 = FOLDER.format("000032018722000038"), FOLDER.format("000032018721000028")
UNKNOWN = FOLDER.format("000032018799000001")


def ref(year: int, accession: str, document: str = "nke.htm", ticker: str = "NKE") -> FilingRef:
    return FilingRef(ticker, "NIKE, Inc.", 320187, accession, document, f"{year}-05-31", year)


class Sec:
    def __init__(self, wait: Callable[[], object] = lambda: None) -> None:
        self.asked: list[str] = []
        self.wait = wait
        self.down = False

    def reports(self, ticker: str) -> list[FilingRef]:
        self.asked.append(ticker)
        self.wait()
        if self.down:
            raise EdgarError("HTTP 503")
        return [
            ref(2022, "0000320187-22-000038", ticker=ticker),
            ref(2021, "0000320187-21-000028", "old.htm", ticker=ticker),
            ref(2009, "0000320187-09-000001", "", ticker=ticker),  # a list without the name
        ]


def answer(**more: object) -> AskResponse:
    return AskResponse(
        answer="", citations=[], refused=False, reason=None, model="", request_id="", latency_ms=0
    ).model_copy(update=more)


def series(*urls: str | None) -> SeriesInfo:
    points = [SeriesPoint(fiscal_year=2022, value_usd=1.0, filing_url=u) for u in urls]
    return SeriesInfo(ticker="NKE", company="NIKE", metric="revenue", points=points, source_url="")


def links(result: AskResponse) -> list[str | None]:
    assert result.series is not None
    return [p.filing_url for p in result.series.points]


def test_the_links_of_a_table_open_the_reports() -> None:
    document = "https://www.sec.gov/a/b.htm"  # already the report
    given = answer(series=series(OF_2022, OF_2021, UNKNOWN, None, document))
    result = Documents(Sec).link(given, ["NKE"])
    assert links(result) == [OF_2022 + "nke.htm", OF_2021 + "old.htm", UNKNOWN, None, document]
    assert links(given)[0] == OF_2022  # a stored answer stays as it is


def test_the_links_of_a_calculation_open_the_reports() -> None:
    calculation = CalculationInfo(
        inputs={}, formula="A", result="1", model_answer=None, model_was_right=True,
        filings=[Filing(filed="2022-07-21", url=OF_2022), Filing(filed="", url=None)],
    )  # fmt: skip
    result = Documents(Sec).link(answer(calculation=calculation), ["NKE"]).calculation
    assert result and [f.url for f in result.filings] == [OF_2022 + "nke.htm", None]


@pytest.mark.parametrize(
    ("source", "url"),
    [
        ("NKE 10-K FY2022, Item 7. Discussion", OF_2022 + "nke.htm"),
        ("NKE 10-K FY2021, Item 8", OF_2021 + "old.htm"),
        ("NKE 10-K FY2015, Item 8", None),  # not in the list
        ("NKE 10-K FY2009, Item 8", None),  # in the list without its name
        ("pasted context", None),
    ],
)
def test_a_passage_links_to_its_report(source: str, url: str | None) -> None:
    passage = Citation(tag="Source 1", text="", source=source)
    result = Documents(Sec).link(answer(citations=[passage], passages=[passage]), [])
    assert [c.url for c in (*result.citations, *result.passages)] == [url, url]


def test_an_answer_does_not_wait_for_a_slow_list() -> None:
    late = threading.Event()
    documents = Documents(lambda: Sec(late.wait), wait_s=0.05)
    given = answer(series=series(OF_2022))
    start = time.monotonic()
    assert links(documents.link(given, ["NKE", "AAPL", "BA"])) == [OF_2022]
    assert time.monotonic() - start < 1
    late.set()
    documents.wait_s = 10
    assert links(documents.link(given, ["NKE"])) == [OF_2022 + "nke.htm"]


def test_a_failure_leaves_the_folder_and_is_tried_again_later() -> None:
    sec = Sec()
    sec.down = True
    documents = Documents(lambda: sec)
    given = answer(series=series(OF_2022))
    for _ in range(3):
        assert links(documents.link(given, ["NKE"])) == [OF_2022]
    assert sec.asked == ["NKE"]  # not asked again at once
    sec.down, documents.retry_s = False, -1
    assert links(documents.link(given, ["NKE"])) == [OF_2022 + "nke.htm"]


def test_a_list_is_fetched_once_and_not_without_a_link() -> None:
    sec = Sec()
    documents = Documents(lambda: sec, most=2)
    assert not documents.link(answer(), ["NKE"]).citations and not sec.asked
    for ticker in ("NKE", "NKE", "BA", "AAPL", "AAPL"):
        documents.link(answer(series=series(OF_2022)), [ticker])
    assert sec.asked == ["NKE", "BA", "AAPL"]
    documents.link(answer(series=series(OF_2022)), ["NKE"])  # the oldest one was dropped
    assert sec.asked[-1] == "NKE"
