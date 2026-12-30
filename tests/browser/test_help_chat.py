"""The help chat in a browser: on every page, beside the main chat and never in its way."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.browser.conftest import Site
from tests.browser.test_chat_page import ask
from tests.browser.test_other_pages import PAGES

FREE = {
    "kind": "answer",
    "text": "It is free [1]. There is no account [1][2].",
    "links": [
        {"title": "What it costs", "page": "", "url": "/", "excerpt": "Free."},
        {"title": "Limits", "page": "README", "url": "https://git.test/r#limits", "excerpt": "x"},
    ],
    "reason": None,
}


def open_help(page: Page) -> None:
    page.get_by_role("button", name="Wren Bot: help").click()


def ask_help(page: Page, question: str) -> None:
    page.locator(".help-form input").fill(question)
    page.locator(".help-form input").press("Enter")
    expect(page.locator(".help-wait")).to_have_count(0)


def test_every_page_has_the_help_chat_and_keeps_its_conversation(page: Page) -> None:
    open_help(page)
    expect(page.locator(".help-text")).to_contain_text("This chat is for questions about FinWren")
    ask_help(page, "is it free?")
    expect(page.locator(".help-links li").first).to_contain_text("What it costs")
    for path in PAGES[1:]:
        page.goto(path)
        expect(page.locator(".help-q")).to_have_text("is it free?")  # still open
    page.get_by_role("button", name="Close the help chat").click()
    page.goto("/")
    expect(page.locator(".help-box")).to_be_hidden()
    open_help(page)
    page.get_by_role("button", name="Clear").click()
    expect(page.locator(".help-q")).to_have_count(0)
    expect(page.locator(".help-chips button")).to_have_count(4)


def test_a_written_answer_links_each_citation(page: Page) -> None:
    sent = []

    def reply(route) -> None:  # type: ignore[no-untyped-def]
        sent.append(route.request.post_data_json)
        route.fulfill(json=FREE)

    page.route("**/help", reply)
    open_help(page)
    page.locator(".help-chips button").first.click()
    cites = page.locator(".help-cite")
    expect(cites).to_have_count(3)
    expect(cites.last).to_have_attribute("href", "https://git.test/r#limits")
    expect(cites.last).to_have_attribute("target", "_blank")
    expect(page.locator(".help-text").last).to_have_text("It is free 1. There is no account 12.")
    ask_help(page, "and why?")
    assert sent[1] == {
        "question": "and why?",
        "previous": ["What can I ask here?"],
        "last_answer": FREE["text"],
    }


@pytest.mark.parametrize("path", ["/", "/architecture"])
def test_a_company_question_is_handed_to_the_main_chat(page: Page, path: str) -> None:
    page.goto(path)
    open_help(page)
    ask_help(page, "Apple's total net sales in fiscal 2023")
    expect(page.locator("#log .q")).to_have_count(0)  # nothing is asked without the visitor
    page.get_by_role("button", name="Ask in the main chat").click()
    expect(page.locator("#log .q")).to_have_text("Apple's total net sales in fiscal 2023")
    expect(page.locator("#log .a")).to_contain_text("383,285")
    expect(page.locator(".help-box")).to_be_hidden()
    page.reload()
    expect(page.locator("#log .q")).to_have_count(1)  # not asked a second time


def test_the_two_chats_do_not_disturb_each_other(page: Page, site: Site) -> None:
    site.model.wait.clear()
    page.locator("#question").fill("What was Apple's total net sales in fiscal 2023?")
    page.locator("#question").press("Enter")
    expect(page.locator("#stop")).to_be_visible()
    open_help(page)
    ask_help(page, "is it free?")  # answered while the main model is at work
    ask_help(page, "Apple's total net sales in fiscal 2022")
    page.get_by_role("button", name="Ask in the main chat").click()
    expect(page.locator("#question")).to_have_value("Apple's total net sales in fiscal 2022")
    expect(page.locator("#log .q")).to_have_count(1)  # it waits until the first one is done
    site.model.wait.set()
    expect(page.locator("#log .a")).to_contain_text("383,285")
    page.locator("#newchat").click()
    expect(page.locator("#log .q")).to_have_count(0)
    open_help(page)
    expect(page.locator(".help-q")).to_have_count(2)  # "New chat" is about the main chat


def test_what_the_server_and_the_visitor_write_is_shown_as_text(page: Page) -> None:
    bad = "<img src=x onerror=alert(1)>"
    link = {"title": bad, "page": bad, "url": "/", "excerpt": bad}
    reply = {"kind": "sections", "text": bad, "links": [link], "reason": "off"}
    page.route("**/help", lambda route: route.fulfill(json=reply))
    open_help(page)
    ask_help(page, bad)
    expect(page.locator(".help-q")).to_have_text(bad)
    expect(page.locator(".help-log img")).to_have_count(0)


def test_errors_and_odd_input(page: Page) -> None:
    open_help(page)
    ask_help(page, "x")  # too short: it stays in the field
    expect(page.locator(".help-form input")).to_have_value("x")
    expect(page.locator(".help-q")).to_have_count(0)
    wait = {"detail": "Too many questions. Please wait a minute."}
    page.route("**/help", lambda route: route.fulfill(status=429, json=wait))
    ask_help(page, "is it free?")
    expect(page.locator(".help-a").last).to_have_text(wait["detail"])
    page.unroute("**/help")
    page.route("**/help", lambda route: route.fulfill(status=502, body="<html>"))
    ask_help(page, "is it free?")
    expect(page.locator(".help-a").last).to_contain_text("Please try again")
    page.unroute("**/help")
    page.route("**/help", lambda route: route.abort())
    ask_help(page, "is it free?")
    expect(page.locator(".help-a").last).to_contain_text("Network error")
    page.unroute("**/help")
    ask_help(page, "is it free?")
    expect(page.locator(".help-links")).to_be_visible()


def test_the_help_chat_works_with_the_keyboard_and_without_storage(page: Page) -> None:
    page.add_init_script(
        "Object.defineProperty(window, 'sessionStorage', { get() { throw new Error('off'); } })"
    )
    page.goto("/")
    page.get_by_role("button", name="Wren Bot: help").focus()
    page.keyboard.press("Enter")
    expect(page.locator(".help-form input")).to_be_focused()
    page.keyboard.type("Apple's total net sales in fiscal 2023")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Ask in the main chat").click()
    expect(page.locator("#log .a")).to_contain_text("383,285")
    open_help(page)
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Wren Bot: help")).to_be_focused()


def test_the_help_chat_covers_no_control_of_the_main_chat(page: Page) -> None:
    ask(page, "What was Apple's total net sales in fiscal 2023?")
    size = page.viewport_size
    assert size is not None
    for name in ("#question", "#send", "#newchat", "#ctxtoggle", "#filter", "#theme"):
        page.locator(name).click(trial=True)  # fails when something else would be clicked
    page.locator("#question").fill("What was")
    button = page.locator(".help-open")
    if size["width"] < 1280:
        expect(button).to_be_hidden()  # no room beside the page: it leaves while one types
    else:
        place, main = button.bounding_box(), page.locator("main").bounding_box()
        assert place and main and place["x"] >= main["x"] + main["width"] - 18
    page.locator("#question").blur()
    open_help(page)
    box = page.locator(".help-box").bounding_box()
    assert box and box["x"] >= 0 and box["y"] >= 0
    if size["width"] > 1100:  # the conversation and its field stay free
        place = page.locator("#question").bounding_box()
        assert place and place["x"] + place["width"] <= box["x"]
    assert box["x"] + box["width"] <= size["width"] and box["y"] + box["height"] <= size["height"]


def test_the_button_is_the_bird_without_a_box(page: Page) -> None:
    button = page.locator(".help-open")
    expect(button).to_have_text("Wren Bot")
    for theme, file in (("light", "bird.svg"), ("dark", "bird-dark.svg")):
        page.locator("#theme").select_option(theme)
        shown = button.locator("img:visible")
        expect(shown).to_have_count(1)
        expect(shown).to_have_attribute("src", f"/brand/{file}")
        assert shown.evaluate("e => e.naturalWidth") > 0
    look = button.evaluate(
        "e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).borderWidth]"
    )
    assert look == ["rgba(0, 0, 0, 0)", "0px"]
    assert "<rect" not in page.request.get("/brand/bird.svg").text()
