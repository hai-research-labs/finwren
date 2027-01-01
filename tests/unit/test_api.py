from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from finsight import __version__
from finsight.api import build_retriever, create_app, disk_ok
from finsight.config import Settings
from finsight.llm import DecodingParams, FakeLLM, Generation
from finsight.prompts import Message
from finsight.schemas import Filters
from finsight.service import NoRetriever, Passage

CTX = "Total net sales were $383,285 million in 2023."


@pytest.fixture
def client() -> Iterator[TestClient]:
    # An explicit retriever keeps the tests independent of any library built in data/.
    settings = Settings(backend="fake", rate_limit_per_minute=3)
    app = create_app(settings, llm=FakeLLM(), retriever=NoRetriever())
    with TestClient(app) as c:
        yield c


def test_health_tells_the_public_only_what_the_checks_need(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "model": "fake",
        "version": __version__,
        "commit": "dev",
        "disk_ok": disk_ok(),
    }


@pytest.mark.parametrize(
    ("used", "total", "ok"), [(40, 100, True), (85, 100, True), (86, 100, False), (0, 0, True)]
)
def test_the_disk_has_room_up_to_a_limit(
    monkeypatch: pytest.MonkeyPatch, used: int, total: int, ok: bool
) -> None:
    usage = SimpleNamespace(used=used, total=total)
    monkeypatch.setattr("finsight.api.shutil.disk_usage", lambda _: usage)
    assert disk_ok() is ok


def test_index_serves_chat_page_with_security_headers(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "FinWren" in r.text
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_info_pages_and_stylesheet_are_served(client: TestClient) -> None:
    for path in (
        "/design",
        "/design/how-it-works",
        "/design/parts",
        "/design/help",
        "/design/decisions",
        "/design/development",
        "/integrations",
        "/performance",
    ):
        r = client.get(path)
        assert r.status_code == 200
        assert 'href="/site.css"' in r.text
    for old, new in [
        ("/how-it-works", "/design/how-it-works"),
        ("/architecture", "/design"),
        ("/architecture/help", "/design/help"),
        ("/development", "/design/development"),
        ("/story", "/design/development"),
        ("/connect", "/integrations"),
        ("/use-from-claude", "/integrations"),
        ("/status", "/performance"),
    ]:
        r = client.get(old, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, new)
    css = client.get("/site.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")


class StuckLLM(FakeLLM):
    """Answers only when told to, and records how many answers run at once."""

    def __init__(self) -> None:
        super().__init__()
        self.finish = threading.Event()
        self.entered = 0
        self.running = 0
        self.most_at_once = 0

    def __enter__(self) -> StuckLLM:
        return self

    def __exit__(self, *failure: object) -> None:
        """Lets the open questions end; a failed test would wait for them for ever."""
        self.finish.set()

    def generate(self, messages: Sequence[Message], params: DecodingParams) -> Generation:
        self.entered += 1
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            assert self.finish.wait(timeout=30)
            return super().generate(messages, params)
        finally:
            self.running -= 1


def test_a_timed_out_answer_keeps_its_slot_until_the_model_is_done() -> None:
    llm = StuckLLM()
    settings = Settings(
        backend="fake", request_timeout_s=0.5, max_concurrent_generations=1, max_queued_requests=1
    )
    app = create_app(settings, llm=llm, retriever=NoRetriever())
    first = {"question": "What were net sales in 2023?", "context": CTX}
    second = {"question": "What were total net sales in 2023?", "context": CTX}
    replies: list[int] = []
    with TestClient(app) as c:
        assert c.post("/ask", json=first).status_code == 504
        # The model still works on the first question, so the second one must wait.
        waiting = threading.Thread(
            target=lambda: replies.append(c.post("/ask", json=second).status_code)
        )
        waiting.start()
        waiting.join(timeout=0.5)
        assert waiting.is_alive() and llm.entered == 1
        # Both count towards the queue: a third question is turned away.
        assert c.post("/ask", json={**second, "question": "Sales in 2023?"}).status_code == 503
        llm.finish.set()
        waiting.join(timeout=10)
        assert replies == [200] and llm.most_at_once == 1
        # The slot is free again, and the late answer was stored.
        late = c.post("/ask", json=first)
        assert late.status_code == 200 and late.json()["cached"]


ONE, TWO = "1" * 32, "2" * 32  # ids of two requests


def wait_until(ready: Callable[[], bool]) -> None:
    end = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_stop_ends_a_question_that_waits_in_line() -> None:
    llm = StuckLLM()
    app = create_app(Settings(backend="fake", max_queued_requests=1), llm=llm)
    at_model = {"question": "What were net sales in 2023?", "context": CTX}
    in_line = {**at_model, "question": "What were total net sales in 2023?"}
    with TestClient(app) as c, ThreadPoolExecutor(3) as visitors, llm:
        first = visitors.submit(c.post, "/ask", json=at_model)
        wait_until(lambda: llm.entered == 1)
        url, headers = "/ask/stream", {"X-Ask-Id": TWO}
        second = visitors.submit(c.post, url, json=in_line, headers=headers)
        time.sleep(0.3)
        assert c.delete(f"/ask/{TWO}").json() == {"stopped": True}
        assert "result" not in second.result(5).text  # at once, with the model still busy
        assert c.delete(f"/ask/{TWO}").json() == {"stopped": False}
        # Its place in the line is free again.
        third = visitors.submit(c.post, "/ask", json={**in_line, "question": "Sales in 2023?"})
        time.sleep(0.3)
        assert not third.done()
        llm.finish.set()
        assert first.result(10).status_code == third.result(10).status_code == 200
        assert llm.entered == 2 and llm.most_at_once == 1
        stats = c.get("/stats").json()
        assert (stats["questions"], stats["answered"], stats["stopped"]) == (3, 2, 1)


def test_the_model_takes_the_next_question_only_after_the_stopped_one_has_ended() -> None:
    """This stand-in cannot be interrupted, like a model that is in the middle of its reading."""
    llm = StuckLLM()
    app = create_app(Settings(backend="fake"), llm=llm)
    body = {"question": "What were net sales in 2023?", "context": CTX}
    with TestClient(app) as c, ThreadPoolExecutor(2) as visitors, llm:
        stopped = visitors.submit(c.post, "/ask/stream", json=body, headers={"X-Ask-Id": ONE})
        wait_until(lambda: llm.entered == 1)
        assert c.delete(f"/ask/{ONE}").json() == {"stopped": True}
        assert "result" not in stopped.result(5).text
        again = visitors.submit(c.post, "/ask", json=body)  # starts anew, does not join it
        time.sleep(0.3)
        assert not again.done() and llm.entered == 1
        llm.finish.set()
        assert again.result(10).status_code == 200 and llm.most_at_once == 1


def test_stop_knows_only_its_own_question() -> None:
    llm = StuckLLM()
    app = create_app(Settings(backend="fake"), llm=llm)
    body = {"question": "What were net sales in 2023?", "context": CTX}
    with TestClient(app) as c, ThreadPoolExecutor(1) as visitors, llm:
        for bad in ("short", "x" * 65):  # an id that others could guess, or a very long one
            assert c.post("/ask/stream", json=body, headers={"X-Ask-Id": bad}).status_code == 422
        asked = visitors.submit(c.post, "/ask/stream", json=body)  # sent without an id
        wait_until(lambda: llm.entered == 1)
        for other in (ONE, "x", "None"):
            assert c.delete(f"/ask/{other}").json() == {"stopped": False}
        llm.finish.set()
        assert "result" in asked.result(10).text


def test_only_a_question_that_needs_the_model_waits_for_it() -> None:
    llm = StuckLLM()
    settings = Settings(backend="fake", max_queued_requests=1, rate_limit_per_minute=100)
    app = create_app(settings, llm=llm, retriever=NoRetriever())
    replies: list[int] = []
    with TestClient(app) as c, ThreadPoolExecutor(3) as visitors, llm:

        def ask(question: str) -> None:
            replies.append(c.post("/ask", json={"question": question, "context": CTX}).status_code)

        def until(ready: Callable[[], bool]) -> None:
            end = time.monotonic() + 15
            while not ready() and time.monotonic() < end:
                time.sleep(0.01)
            assert ready(), f"replies {replies}, {llm.entered} questions at the model"

        # One is being answered. Of the next two one waits, and the other finds the line full.
        asked = (
            "What were net sales in 2023?",
            "What were total net sales in 2023?",
            "How high were net sales in 2023?",
        )
        visitors.submit(ask, asked[0])
        until(lambda: llm.entered == 1)
        visitors.map(ask, asked[1:])
        until(lambda: replies == [503])
        # Ten visitors whose questions need no model are answered all the same.
        quick = ["????", "Should I buy Apple stock?", "What was Oracle's revenue in 2022?"] * 3
        began = time.perf_counter()
        with ThreadPoolExecutor(10) as pool:
            done = list(pool.map(lambda q: c.post("/ask", json={"question": q}), quick))
        assert time.perf_counter() - began < 5
        assert [r.status_code for r in done] == [200] * 9
        assert {r.json()["reason"] for r in done} == {"no_sources", "investment_advice"}
        # The page's own way to ask tells in its last line that the line is full.
        text = c.post("/ask/stream", json={"question": "Sales, 2023?", "context": CTX}).text
        busy = json.loads(text.splitlines()[-1])
        assert busy["status"] == 503 and busy["error"].startswith("Busy")
        assert c.get("/stats").json()["busy"] >= 2
        assert replies == [503] and llm.entered == 1
        llm.finish.set()
        until(lambda: len(replies) == 3)
        assert replies == [503, 200, 200] and llm.most_at_once == 1


def test_the_work_before_the_model_has_a_limit_too() -> None:
    searching, hold = threading.Event(), threading.Event()

    class SlowSearch(NoRetriever):
        def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
            searching.set()
            assert hold.wait(timeout=30)
            return []

    settings = Settings(
        backend="fake", max_concurrent_lookups=1, max_queued_lookups=0, rate_limit_per_minute=1000
    )
    app = create_app(settings, llm=FakeLLM(), retriever=SlowSearch())
    with TestClient(app) as c, ThreadPoolExecutor(1) as pool:
        first = pool.submit(lambda: c.post("/ask", json={"question": "Net sales?"}))
        assert searching.wait(timeout=10)
        advice = {"question": "Should I buy Apple stock?"}
        assert c.post("/ask", json=advice).status_code == 503
        hold.set()
        assert first.result(timeout=10).status_code == 200
        assert c.post("/ask", json=advice).status_code == 200


class FailsLate(StuckLLM):
    """Fails the first time, after the request has timed out, then answers."""

    def generate(self, messages: Sequence[Message], params: DecodingParams) -> Generation:
        answer = super().generate(messages, params)
        if self.entered == 1:
            raise ConnectionError("model server down")
        return answer


def test_work_that_fails_after_the_timeout_frees_the_slot() -> None:
    llm = FailsLate()
    settings = Settings(
        backend="fake",
        request_timeout_s=0.5,
        max_concurrent_generations=1,
        max_queued_requests=0,
        rate_limit_per_minute=200,
    )
    app = create_app(settings, llm=llm, retriever=NoRetriever())
    ask = {"question": "What were net sales in 2023?", "context": CTX}
    with TestClient(app) as c:
        assert c.post("/ask", json=ask).status_code == 504
        assert c.post("/ask", json=ask).status_code == 503  # the only place is still taken
        llm.finish.set()
        for _ in range(100):
            if (status := c.post("/ask", json=ask).status_code) != 503:
                break
            time.sleep(0.02)
        assert status == 200


def test_ask_returns_contract(client: TestClient) -> None:
    r = client.post("/ask", json={"question": "What were net sales in 2023?", "context": CTX})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "answer",
        "citations",
        "passages",
        "missing_report",
        "refused",
        "reason",
        "from_sec",
        "verification",
        "model",
        "request_id",
        "latency_ms",
        "calculation",
        "cached",
        "trace",
        "series",
        "interpreted",
        "carried",
        "suggestions",
        "companies",
        "verdict",
    }
    assert body["refused"] is False
    # The trace says what happened, in order, without span-only attributes.
    names = [s["name"] for s in body["trace"]["steps"]]
    assert names == [
        "input checks",
        "search",
        "topic check",
        "model",
        "answer checks",
        "table check",
    ]
    assert all("attributes" not in s for s in body["trace"]["steps"])


@pytest.mark.parametrize(
    "payload",
    [
        {"question": "Hi"},  # too short
        {"question": "x" * 1001},  # too long
        {"question": "What was revenue?", "context": "x" * 12_001},
        {"question": "What was revenue?", "filters": {"ticker": "AAPL; DROP"}},
        {},
    ],
)
def test_invalid_requests_are_422(client: TestClient, payload: dict[str, object]) -> None:
    assert client.post("/ask", json=payload).status_code == 422


def test_rate_limit(client: TestClient) -> None:
    payload = {"question": "What were net sales in 2023?", "context": CTX}
    codes = [client.post("/ask", json=payload).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_build_retriever_without_library_uses_pasted_context_only(tmp_path: Path) -> None:
    assert isinstance(build_retriever(Settings(library_dir=tmp_path)), NoRetriever)


def test_backend_failure_is_a_503_not_a_500() -> None:
    class DownLLM(FakeLLM):
        def generate(self, messages: Sequence[Message], params: DecodingParams) -> Generation:
            raise ConnectionError("model server down")

    settings = Settings(backend="fake")
    app = create_app(settings, llm=DownLLM(), retriever=NoRetriever())
    with TestClient(app) as c:
        r = c.post("/ask", json={"question": "What were total net sales?", "context": CTX})
    assert r.status_code == 503
    assert "unavailable" in r.json()["detail"]


def test_ask_stream_reports_steps_then_the_checked_answer(client: TestClient) -> None:
    import json

    r = client.post(
        "/ask/stream", json={"question": "What were net sales in 2023?", "context": CTX}
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in r.text.splitlines() if line]
    assert [m["step"] for m in lines[:-1]] == ["search", "generate", "verify"]
    result = lines[-1]["result"]
    assert result["refused"] is False and "[Source 1]" in result["answer"]


def test_ask_stream_is_rate_limited_like_ask(client: TestClient) -> None:
    body = {"question": "What were net sales in 2023?", "context": CTX}
    codes = [client.post("/ask/stream", json=body).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_ask_stream_reports_model_failure() -> None:
    import json

    class Broken(FakeLLM):
        def generate(self, messages: Sequence[Message], params: DecodingParams) -> Generation:
            raise RuntimeError("llama server down")

    app = create_app(Settings(backend="fake"), llm=Broken(), retriever=NoRetriever())
    with TestClient(app) as c:
        r = c.post("/ask/stream", json={"question": "What were net sales?", "context": CTX})
    last = json.loads(r.text.splitlines()[-1])
    assert last["status"] == 503 and "unavailable" in last["error"]


def test_stats_count_answers(client: TestClient) -> None:
    before = client.get("/stats").json()
    client.post("/ask", json={"question": "Should I buy Apple stock?"})
    after = client.get("/stats").json()
    assert after["questions"] == before["questions"] + 1
    assert after["declined_by_reason"].get("investment_advice", 0) == (
        before["declined_by_reason"].get("investment_advice", 0) + 1
    )
    assert "latency_ms" in after


def test_our_own_tests_are_not_in_the_public_counts(client: TestClient) -> None:
    body = {"question": "Should I buy Apple stock?"}
    mark = {"X-Release-Check": "1"}
    before = client.get("/stats").json()
    for _ in range(5):  # the last ones are over the limit of a visitor
        client.post("/ask", json=body, headers=mark)
    after = client.get("/stats").json()
    assert after["questions"] == before["questions"]
    assert after["rate_limited"] == before["rate_limited"]
    assert after["visitors"]["questions"] == before["visitors"]["questions"]


def test_the_page_works_when_the_database_cannot_be_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(_: object) -> dict[str, object]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("finsight.api.visitor_results", locked)
    stats = client.get("/stats").json()
    assert stats["visitors"] is None and "latency_ms" in stats
