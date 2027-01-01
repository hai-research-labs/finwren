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
    # On a tablet "Ask" can lie under the button, also a moment later, when an answer has moved
    # the page. The button is then away, and a visitor scrolls.
    page.wait_for_function(
        """() => {
          const button = document.querySelector(".help-open");
          if (button.classList.contains("aside")) scrollTo(0, document.body.scrollHeight);
          return getComputedStyle(button).visibility === "visible";
        }"""
    )
    page.get_by_role("button", name="Wren Help: help").click()


def phone(page: Page) -> bool:
    return page.viewport_size is not None and page.viewport_size["width"] <= 600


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


@pytest.mark.parametrize("path", ["/", "/design/parts"])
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
    page.get_by_role("button", name="Wren Help: help").focus()
    page.keyboard.press("Enter")
    field = page.locator(".help-form input")
    if phone(page):  # the field would open the keyboard of the phone
        expect(page.locator(".help-box")).to_be_focused()
        field.focus()
    expect(field).to_be_focused()
    page.keyboard.type("Apple's total net sales in fiscal 2023")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Ask in the main chat").click()
    expect(page.locator("#log .a")).to_contain_text("383,285")
    open_help(page)
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Wren Help: help")).to_be_focused()


def test_the_help_chat_covers_no_control_of_the_main_chat(page: Page) -> None:
    ask(page, "What was Apple's total net sales in fiscal 2023?")
    size = page.viewport_size
    assert size is not None
    for name in ("#question", "#send", "#newchat", "#ctxtoggle", "#filter", "#theme"):
        page.locator(name).click(trial=True)  # fails when something else would be clicked
    page.locator("#question").fill("What was")
    button = page.locator(".help-open")
    if phone(page):
        expect(button).to_be_visible()  # in the header, out of the way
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


# Controls of the page whose middle is under the button, at each scroll position.
COVERED = """async () => {
  const frame = () => new Promise(requestAnimationFrame);
  const covered = [], bird = document.querySelector(".help-open");
  let shown = 0;
  for (let y = 0; y <= document.documentElement.scrollHeight - innerHeight + 20; y += 20) {
    scrollTo(0, y);
    await frame(); await frame();
    shown += getComputedStyle(bird).visibility === "visible";
    for (const c of document.querySelectorAll("main :is(button, input, textarea, select)")) {
      const r = c.getBoundingClientRect();
      const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      if (r.width && top?.closest(".help-open")) covered.push([y, c.id || c.textContent]);
    }
  }
  return { covered, shown };
}"""


@pytest.mark.parametrize("size", [(601, 900), (768, 1024), (1024, 768)])
def test_the_button_steps_aside_for_a_control_under_it(page: Page, size: tuple[int, int]) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    ask(page, "What was Apple's total net sales in fiscal 2023?")
    page.locator("#question").blur()
    page.wait_for_timeout(600)  # it comes back after half a second
    seen = page.evaluate(COVERED)
    assert seen["covered"] == []
    assert seen["shown"] > 0
    page.evaluate("scrollTo(0, document.body.scrollHeight)")
    expect(page.locator(".help-open")).to_be_visible()  # the end of the page is free for it
    page.locator("#question").fill("What was")
    expect(page.locator(".help-open")).to_be_hidden()  # it leaves while one types


LABEL = """document.querySelector(".logo").insertAdjacentHTML(
  "beforeend", '<span class="label">Staging 0.6.0</span>')"""
# Each phone and each test machine has its own font; this is as wide as the widest of them.
WIDE = "* { font-family:'DejaVu Sans', Verdana, sans-serif !important; }"


@pytest.mark.parametrize(("width", "staging"), [(320, 1), (360, 0), (375, 0), (390, 1), (600, 0)])
def test_on_a_phone_the_button_stands_in_the_header(page: Page, width: int, staging: int) -> None:
    page.set_viewport_size({"width": width, "height": 640})
    for path in PAGES:
        page.goto(path)
        page.add_style_tag(content=WIDE)
        if staging:
            page.evaluate(LABEL)
        page.evaluate("scrollTo(0, 700)")
        page.wait_for_timeout(50)  # a scroll once made it step aside
        logo = page.locator(".logo").bounding_box()
        button = page.locator(".top .help-open").bounding_box()
        theme = page.locator("#theme").bounding_box()
        assert logo and button and theme
        assert logo["x"] + logo["width"] <= button["x"]
        assert button["x"] + button["width"] <= theme["x"]
        assert abs(button["y"] + button["height"] / 2 - theme["y"] - theme["height"] / 2) < 4
        page.locator(".help-open").click(trial=True)
        assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_on_a_phone_the_window_fills_what_the_keyboard_leaves_free(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 664})
    expect(page.locator(".top .help-open")).to_be_visible()  # it makes the header 3 px higher
    page.evaluate("scrollTo(0, 200)")
    at = page.evaluate("scrollY")
    open_help(page)
    box = page.locator(".help-box")
    assert box.bounding_box() == {"x": 0, "y": 0, "width": 390, "height": 664}
    page.mouse.move(200, 100)
    page.mouse.wheel(0, 400)
    page.wait_for_timeout(100)
    assert page.evaluate("scrollY") == at  # the page behind stays where it is
    # The keyboard of an iPhone: only the visual viewport gets smaller, and it may move.
    page.evaluate(
        """() => {
          for (const [name, value] of [["height", 360], ["offsetTop", 40]])
            Object.defineProperty(visualViewport, name, { value, configurable: true });
          visualViewport.dispatchEvent(new Event("resize"));
        }"""
    )
    assert box.bounding_box() == {"x": 0, "y": 40, "width": 390, "height": 360}
    send = page.locator(".help-form button").bounding_box()
    assert send and send["y"] + send["height"] <= 400
    ask_help(page, "is it free?")
    expect(box).to_be_focused()  # the keyboard is gone, so the answer has the room
    page.get_by_role("button", name="Close the help chat").click()
    expect(page.locator(".help-open")).to_be_focused()


def test_on_a_phone_closing_the_window_leaves_the_page_where_it_was(page: Page) -> None:
    """The button in the menu gets the focus back. Space kept free above the page's anchors made
    the browser scroll to the top for it."""
    page.set_viewport_size({"width": 390, "height": 664})
    for path in ("/", "/design", "/performance"):
        page.goto(path)
        page.evaluate("scrollTo(0, 200)")
        at = page.evaluate("scrollY")
        page.evaluate("document.querySelector('.help-open').click()")  # as a tap, without scrolling
        expect(page.locator(".help-box")).to_be_visible()
        page.locator(".help-close").click()
        expect(page.locator(".help-box")).to_be_hidden()
        assert page.evaluate("scrollY") == at > 0


def test_the_button_moves_when_the_phone_is_turned(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".top .help-open")).to_be_visible()
    open_help(page)
    page.set_viewport_size({"width": 844, "height": 390})
    place = page.locator(".help-box").bounding_box()
    assert place and place["width"] == 370 and place["y"] >= 0  # the small window again
    page.get_by_role("button", name="Close the help chat").click()
    expect(page.locator("body > .help-open")).to_have_count(1)
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".top .help-open")).to_have_count(1)


def test_a_follow_up_goes_to_the_main_chat_as_a_complete_question(page: Page) -> None:
    complete = "What was Apple's total net sales in fiscal 2023?"
    reply: dict[str, object] = {
        "kind": "main_chat",
        "text": "Company.",
        "links": [],
        "reason": None,
        "ask": complete,
    }
    page.route("**/help", lambda route: route.fulfill(json=reply))
    open_help(page)
    ask_help(page, "and in 2023?")
    page.get_by_role("button", name="Ask in the main chat").click()
    expect(page.locator("#log")).to_contain_text(complete)
    expect(page.locator("#log .a")).to_contain_text("383,285")


def test_the_button_is_the_bird_without_a_box(page: Page) -> None:
    button = page.locator(".help-open")
    expect(button).to_have_text("Wren Help")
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
