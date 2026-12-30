"""The operator's page, with a stand-in for its data."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.sync_api import Page, expect

from finsight.brand import render
from finsight.config import Settings
from tests.browser.conftest import Site

HTML = (Path(__file__).parents[2] / "src/finsight/static/admin.html").read_text(encoding="utf-8")


def question(text: str, kind: str, reason: str | None, answer: str = "") -> dict[str, Any]:
    row = {"at": 1_800_000_000, "question": text, "kind": kind, "reason": reason}
    return {**row, "answer": answer, "links": ""}


def test_the_operator_reads_switches_and_asks(page: Page, site: Site) -> None:
    use = [
        {"channel": "web", "result": "answer", "questions": 5, "usd": 0.0011},
        {"channel": "web", "result": "not_found", "questions": 2, "usd": 0.0004},
        {"channel": "admin", "result": "answer", "questions": 9, "usd": 0.0021},
    ]
    state: dict[str, Any] = {
        "on": True,
        "model": "openrouter:small/cheap",
        "days": {"1": [], "7": use, "30": use},
        "questions": [
            question("is it free?", "answer", None, "Yes [1]."),
            question("<img src=x onerror=alert(1)>", "sections", "not_found"),
        ],
    }
    asked: list[dict[str, Any]] = []

    def serve(route: Any) -> Any:
        path, body = route.request.url.removeprefix(site.url), route.request.post_data_json
        if path == "/admin":
            page_html = render(HTML, Settings(), "/admin")
            return route.fulfill(content_type="text/html", body=page_html)
        if path == "/admin/data":
            return route.fulfill(json=state)
        assert route.request.headers["x-admin"] == "1"
        if path == "/admin/switch":
            state["on"] = body["on"]
            return route.fulfill(json={"on": body["on"]})
        asked.append(body)
        if len(asked) == 3:
            return route.fulfill(status=500, body="")
        link = {"title": "What it costs", "url": "/", "excerpt": "", "page": ""}
        return route.fulfill(
            json={"kind": "answer", "text": "<b>Free</b> [1].", "links": [link], "reason": None}
        )

    page.route("**/admin**", serve)
    page.goto(site.url + "/admin")
    rows = page.locator("#use tr")
    expect(rows.nth(0)).to_have_text("All questions of visitors077")
    expect(rows.nth(1)).to_have_text("Answered055")
    expect(rows.nth(3)).to_have_text("Cost of visitors' questions$0.0000$0.0015$0.0015")
    expect(rows.nth(4)).to_have_text("Cost of your questions here$0.0000$0.0021$0.0021")
    expect(page.locator("#list tr")).to_have_count(2)
    page.get_by_role("button", name="Only without an answer").click()
    expect(page.locator("#list tr")).to_have_count(1)
    expect(page.locator("#list")).to_contain_text("<img src=x")  # as text
    assert page.locator("#list img").count() == 0

    page.get_by_role("button", name="Switch off").click()
    expect(page.locator("#state")).to_contain_text("Written answers are off")
    expect(page.locator("#switch")).to_have_text("Switch on")

    box = page.locator("#question")
    for text in ("is it free?", "and for a company?", "x y"):
        box.fill(text)
        page.locator("#send").click()
        expect(page.locator("#send")).to_be_enabled()
    expect(page.locator("#answer")).to_contain_text("This did not work: HTTP 500")
    assert asked[0]["previous"] == [] and asked[1]["previous"] == ["is it free?"]
    assert asked[1]["last_answer"] == "<b>Free</b> [1]."
    page.locator("#clear").click()
    expect(page.locator("#answer")).to_be_hidden()

    page.locator("#theme").select_option("dark")
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    root = "document.documentElement"
    assert page.evaluate(f"{root}.scrollWidth <= {root}.clientWidth + 1")


def test_the_page_says_when_there_is_no_key_or_no_data(page: Page, site: Site) -> None:
    empty: dict[str, Any] = {
        "on": True,
        "model": None,
        "days": {"1": [], "7": [], "30": []},
        "questions": [],
    }
    page.route(
        site.url + "/admin",
        lambda r: r.fulfill(content_type="text/html", body=render(HTML, Settings(), "/admin")),
    )
    page.route("**/admin/data", lambda r: r.fulfill(json=empty))
    page.goto(site.url + "/admin")
    expect(page.locator("#state")).to_contain_text("No key is set")
    expect(page.locator("#switch")).to_be_disabled()
    page.unroute("**/admin/data")
    page.route("**/admin/data", lambda r: r.fulfill(status=503, body=""))
    page.reload()
    expect(page.locator("#state")).to_contain_text("Could not load: HTTP 503")
