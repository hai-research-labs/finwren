"""Live metrics: outcome counts and step latencies, without question text."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from finsight.checks.guardrails import Reason
from finsight.ops.identity import Tenant
from finsight.ops.metrics import CHART_DAYS, DECLINED, Metrics, percentile, visitor_results
from finsight.ops.storage import RequestRow, Store
from finsight.schemas import AskResponse, CalculationInfo, Trace, TraceStep


def response(
    *,
    refused: bool = False,
    reason: str | None = None,
    cached: bool = False,
    ms: int = 20_000,
    model_ms: int = 18_000,
    calculation: CalculationInfo | None = None,
) -> AskResponse:
    model = TraceStep(name="model", ms=model_ms, detail="")
    model.attributes["llm.token_count.prompt"] = 2_700
    steps = [TraceStep(name="search", ms=30, detail=""), model]
    return AskResponse(
        answer="secret question text never counted",
        citations=[],
        refused=refused,
        reason=reason,
        model="fake",
        request_id="x",
        latency_ms=ms,
        cached=cached,
        calculation=calculation,
        trace=Trace(steps=[] if cached else steps, total_ms=ms),
    )


def test_percentile_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95


def test_summary_counts_and_latencies() -> None:
    m = Metrics()
    m.record(response(ms=10_000, model_ms=9_000))
    m.record(response(ms=30_000, model_ms=27_000))
    m.record(response(cached=True, ms=4))
    m.record(response(refused=True, reason="no_sources", ms=200))
    m.record(response(refused=True, reason="ungrounded_numbers"))
    m.record_failure("failed")
    m.record_failure("rate_limited")
    s = m.summary()
    assert (s["questions"], s["answered"], s["declined"]) == (7, 3, 2)
    assert (s["failed"], s["rate_limited"], s["busy"]) == (1, 1, 0)
    assert s["stored_answers"] == 1
    assert s["declined_by_reason"] == {"no_sources": 1, "ungrounded_numbers": 1}
    assert s["blocked_by_checks"] == 1
    lat = s["latency_ms"]
    assert lat["stored_answer"] == {"n": 1, "p50": 4, "p95": 4}
    assert lat["new_answer"]["n"] == 4  # stored answers are kept apart
    assert lat["model"]["p95"] == 27_000
    assert s["model_reading_tokens_per_s"] == 150  # 2,700 tokens / 18 s
    assert "secret" not in str(s)


def test_corrected_calculations_are_counted() -> None:
    m = Metrics()
    calc = CalculationInfo(
        inputs={"A": "$10 million [Source 1]"},
        formula="A * 2",
        result="$20 million",
        model_answer="$21 million",
        model_was_right=False,
    )
    m.record(response(calculation=calc))
    s = m.summary()
    assert (s["calculations"], s["calculations_corrected"]) == (1, 1)


def test_latency_window_keeps_the_most_recent() -> None:
    m = Metrics(window=2)
    for ms in (100, 200, 300):
        m.record(response(ms=ms))
    assert m.summary()["latency_ms"]["new_answer"] == {"n": 2, "p50": 200, "p95": 300}
    assert m.summary()["answered"] == 3


def test_unknown_failure_kind_is_rejected() -> None:
    with pytest.raises(ValueError):
        Metrics().record_failure("weird")


def test_all_visitor_totals_survive_a_restart(tmp_path) -> None:  # type: ignore[no-untyped-def]
    state = tmp_path / "metrics.json"
    first = Metrics(state_file=state)
    first.record(response())
    first.record(response(refused=True, reason="model_refused"))
    first.record_failure("busy")
    since = first.summary()["all_visitors"]["since"]

    second = Metrics(state_file=state)  # e.g. a new release
    second.record(response())
    s = second.summary()
    assert s["questions"] == 1  # since this start
    total = s["all_visitors"]
    assert (total["questions"], total["answered"], total["declined"], total["busy"]) == (4, 2, 1, 1)
    assert total["declined_by_reason"] == {"model_refused": 1}
    assert total["since"] == since


def test_unreadable_state_starts_new_totals(tmp_path) -> None:  # type: ignore[no-untyped-def]
    state = tmp_path / "metrics.json"
    state.write_text("not json", encoding="utf-8")
    m = Metrics(state_file=state)
    m.record(response())
    assert m.summary()["all_visitors"]["questions"] == 1


# ---- what visitors got ------------------------------------------------------------------

NOW = datetime(2026, 12, 31, 0, 30, tzinfo=UTC).timestamp()  # half an hour into the day
DAY = 86_400
READ = RequestRow(
    channel="web", action="question", outcome="answered", source="new", total_ms=21_000,
    release="dev", run_id="r1", small_model="m", small_model_ms=20_000,
)  # fmt: skip
FILED = replace(READ, run_id="r2", total_ms=400, small_model=None, small_model_ms=0)


def results(*rows: tuple[RequestRow, float]) -> dict[str, Any]:
    store = Store()
    for row, at in rows:
        store.add_request(Tenant("a", "a"), row, at)
    return visitor_results(store, NOW)


def test_every_reason_for_not_answering_has_one_group() -> None:
    grouped = [reason for reasons in DECLINED.values() for reason in reasons]
    assert sorted(grouped) == sorted(Reason)


def test_only_the_questions_of_visitors_count() -> None:
    found = results(
        (READ, NOW),
        (replace(READ, channel="mcp"), NOW),
        (replace(READ, channel="check"), NOW),  # our own test
        (replace(READ, channel="admin"), NOW),
        (replace(READ, action="help"), NOW),
        (replace(READ, action="add_company"), NOW),
        (replace(READ, outcome="running"), NOW),
        (replace(READ, outcome="busy"), NOW),
        (replace(READ, outcome="stopped"), NOW),
    )
    assert (found["questions"], found["answered"]) == (2, 2)
    assert (found["busy"], found["stopped"], found["failed"]) == (1, 1, 0)
    assert found["days"][-1] == {"day": "2026-12-31", "code": 0, "model": 2, "declined": 0}


def test_deleted_data_stays_in_the_counts_without_its_ids() -> None:
    store = Store()
    store.add_request(Tenant("a", "a"), READ, NOW)
    store.delete_tenant(Tenant("a", "a"))
    assert visitor_results(store, NOW)["questions"] == 1


def test_a_declined_question_is_counted_by_what_it_means() -> None:
    declined = [replace(FILED, outcome="declined", reason=r.value) for r in Reason]
    unknown = replace(FILED, outcome="declined", reason="a reason of an older release")
    found = results(*((row, NOW) for row in [*declined, unknown]))
    assert found["questions"] == len(Reason) + 1 and found["answered"] == 0
    assert found["not_found"] == len(DECLINED["not_found"]) + 1
    for group in ("asked_back", "outside", "checked"):
        assert found[group] == len(DECLINED[group])
    assert found["declined_by_reason"]["share_price"] == 1


def test_each_day_and_the_typical_wait_of_each_way() -> None:
    joined = replace(READ, source="shared", small_model=None, small_model_ms=0, total_ms=9_000)
    stored = replace(FILED, source="stored", run_id="r3", total_ms=2)
    found = results(
        (READ, NOW),
        (joined, NOW),  # waited for the same run of the model
        (FILED, NOW - 3_600),  # the day before, in UTC
        (replace(FILED, total_ms=600), NOW - 3_600),
        (stored, NOW - 3_600),
        (READ, NOW - (CHART_DAYS - 1) * DAY),  # the first day of the chart
        (READ, NOW - CHART_DAYS * DAY),  # before it: only in the totals
    )
    assert found["questions"] == 7 and len(found["days"]) == CHART_DAYS
    assert found["days"][0] == {"day": "2026-12-18", "code": 0, "model": 1, "declined": 0}
    assert found["days"][-2:] == [
        {"day": "2026-12-30", "code": 3, "model": 0, "declined": 0},
        {"day": "2026-12-31", "code": 0, "model": 2, "declined": 0},
    ]
    assert found["median_wait_ms"] == {"code": 400, "model": 21_000, "declined": None}
    assert found["since"].startswith("2026-12-17")
    took = found["answer_ms"]
    assert took["answered"] == {"n": 6, "p50": 600, "p95": 21_000}
    assert took["model"] == {"n": 3, "p50": 21_000, "p95": 21_000}
    assert took["read"] == {"n": 2, "p50": 20_000, "p95": 20_000}  # one joined
    assert took["code"] == {"n": 2, "p50": 400, "p95": 600}
    assert took["stored"] == {"n": 1, "p50": 2, "p95": 2}


def test_before_the_first_question_everything_is_zero() -> None:
    found = results()
    assert found["since"] is None and found["questions"] == 0
    assert set(found["median_wait_ms"].values()) == {None}
    assert found["answer_ms"]["model"] == {"n": 0, "p50": None, "p95": None}
