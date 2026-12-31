"""Check that a deployed URL serves a given commit and really answers.

Used by .github/workflows/deploy.yml after a release to the EC2 server.
Standard library only, so the runner needs no project install.

    python scripts/verify_release.py --url https://finwren.yogasuhas.com --commit <sha>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any


def _get(url: str, timeout: float = 10) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        data: dict[str, Any] = json.loads(r.read())
    return data


def _post(url: str, body: dict[str, Any], timeout: float = 300) -> dict[str, Any]:
    # The second header keeps these questions apart from the visitors' in the meter.
    headers = {"Content-Type": "application/json", "X-Release-Check": "1"}
    req = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data: dict[str, Any] = json.loads(r.read())
    return data


def wait_for_commit(url: str, commit: str, timeout_s: int, poll_s: float = 10) -> bool:
    """Poll /health until it reports `commit` (the app restarts during a release)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            health = _get(f"{url}/health")
            if health.get("commit") == commit:
                print(f"health ok: {health}")
                return True
            print(f"still serving {health.get('commit')}, waiting for {commit}")
        # OSError covers URLError, timeouts and a reset connection while the app starts.
        except (OSError, ValueError) as e:
            print(f"health not ready: {e}")
        time.sleep(poll_s)
    print(f"FAIL: not serving {commit} after {timeout_s}s")
    return False


# One question for each way to an answer, with its known figure. The release must answer
# it, name a source and give this figure: a refusal or a wrong number fails the release (issue #21).
REAL_QUESTIONS: tuple[tuple[dict[str, str], str], ...] = (
    # The SEC's data; without it the search and the model.
    ({"question": "What was Apple's total net sales in fiscal 2026?"}, "478,834"),
    # The search, and a table in the pinned 10-K index.
    ({"question": "American Express billed business 2022"}, "1,338.3"),
    # The model. Only pasted text is certain to need it.
    (
        {
            "question": "What were total net sales in 2023?",
            "context": "Total net sales were $383,285 million in 2023.",
        },
        "383,285",
    ),
)


def _post_retrying(
    url: str, body: dict[str, Any], attempts: int = 4, wait_s: float = 30
) -> dict[str, Any]:
    """POST, retrying while a proxy or the app reports a temporary error (502/503/504):
    the first answer after a restart can outlast a proxy timeout."""
    for attempt in range(1, attempts + 1):
        try:
            return _post(url, body)
        except urllib.error.HTTPError as e:
            if e.code not in (502, 503, 504) or attempt == attempts:
                raise
            print(f"HTTP {e.code} on attempt {attempt}, retrying in {wait_s:.0f}s")
            time.sleep(wait_s)
    raise AssertionError("unreachable")


def check_answers(url: str, wait_s: float = 30) -> bool:
    """One guardrail path (no model call) and the real questions."""
    advice = _post(f"{url}/ask", {"question": "Should I buy Apple stock?"}, timeout=30)
    if not advice.get("refused") or advice.get("reason") != "investment_advice":
        print(f"FAIL: advice question not refused: {advice}")
        return False
    return all(_answers(url, body, figure, wait_s) for body, figure in REAL_QUESTIONS)


def _names_source(reply: dict[str, Any]) -> bool:
    """A passage of a report, or for a figure from the SEC's data the link to its filing."""
    points = (reply.get("series") or {}).get("points") or []
    return bool(reply.get("citations")) or any(p.get("filing_url") for p in points)


def _answers(url: str, body: dict[str, str], figure: str, wait_s: float) -> bool:
    real = _post_retrying(f"{url}/ask", body, wait_s=wait_s)
    answer = str(real.get("answer") or "")
    if real.get("refused") or not answer:
        print(f"FAIL: real question refused or empty ({real.get('reason')}): {real}")
        return False
    if not _names_source(real):
        print(f"FAIL: answer has no source: {real}")
        return False
    if figure not in answer:
        print(f"FAIL: expected {figure} in the answer: {answer}")
        return False
    print(f"answer ok in {real.get('latency_ms')} ms: {answer[:120]}")
    return True


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--timeout", type=int, default=600)
    a = p.parse_args()
    # Line-buffered output, so CI timestamps show how long each step took.
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    url = a.url.rstrip("/")
    if not (wait_for_commit(url, a.commit, a.timeout) and check_answers(url)):
        sys.exit(1)


if __name__ == "__main__":
    main()
