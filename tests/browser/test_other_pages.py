"""The other pages in a browser: the Performance page's figures, and that every page works."""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.browser.conftest import Site
from tests.browser.test_chat_page import ask

PAGES = [
    "/",
    "/design",
    "/design/how-it-works",
    "/design/parts",
    "/design/help",
    "/design/decisions",
    "/design/development",
    "/integrations",
    "/performance",
]
STATS: dict[str, Any] = {
    "all_visitors": {
        "since": "2026-12-23T00:00:00Z",
        "questions": 1200,
        "stored_answers": 200,
        "answered": 900,
        "declined": 300,
        "failed": 7,
        "calculations": 40,
        "calculations_corrected": 3,
        "blocked_by_checks": 25,
        "declined_by_reason": {"ungrounded_numbers": 20, "share_price": 5},
        "rate_limited": 11,
        "busy": 2,
        "stopped": 4,
    },
    "visitors": {
        "since": "2026-12-25T03:00:00+00:00",
        "questions": 1000,
        "answered": 700,
        "not_found": 180,
        "asked_back": 60,
        "outside": 40,
        "checked": 20,
        "failed": 7,
        "rate_limited": 11,
        "busy": 2,
        "stopped": 4,
        "declined_by_reason": {"ungrounded_numbers": 20, "share_price": 5},
        "days": [
            {"day": f"2026-12-{day}", "code": code, "model": model, "declined": declined}
            for day, code, model, declined in ((29, 0, 0, 0), (30, 9, 3, 1), (31, 1, 0, 0))
        ],
        "median_wait_ms": {"code": 420, "model": 21_400, "declined": None},
        "answer_ms": {
            "answered": {"p50": 500, "p95": 30_000, "n": 13},
            "code": {"p50": 420, "p95": 900, "n": 10},
            "model": {"p50": 21_400, "p95": 33_000, "n": 3},
            "read": {"p50": 20_000, "p95": 31_000, "n": 3},
            "stored": {"p50": None, "p95": None, "n": 0},
        },
    },
    "latency_ms": {
        "new_answer": {"p50": 21_400, "p95": 33_000, "n": 80},
        "search": {"p50": 120, "p95": 400, "n": 80},
        "model": {"p50": 20_000, "p95": 31_000, "n": 80},
        "stored_answer": {"p50": None, "p95": None, "n": 0},
    },
    "latency_window": 500,
    "model_reading_tokens_per_s": 130,
}


def test_the_performance_page_shows_the_counts(page: Page, site: Site) -> None:
    page.route("**/stats", lambda route: route.fulfill(json=STATS))
    page.goto(f"{site.url}/performance")
    expect(page.locator("#live")).to_contain_text("Live")
    expect(page.locator("#visitors-since")).to_contain_text("1,000 questions since December")
    expect(page.locator("#visitors-since")).to_contain_text("outside its task, 73% were answered")
    expect(page.locator("#g-answered")).to_have_text("700 \u00b7 70%")
    expect(page.locator("#g-checked")).to_have_text("20 \u00b7 2%")
    more = page.locator("#visitors-more")
    expect(more).to_contain_text("7 failed")
    expect(more).to_contain_text("13 turned away")
    expect(page.locator("#lat tr").first).to_contain_text("500 ms")
    expect(page.locator("#lat tr").nth(2)).to_contain_text("21.4 s")
    expect(page.locator("#lat tr").last).to_contain_text("\u2013")  # none yet
    expect(page.locator("#speed")).to_contain_text("130 tokens per second")
    checks = page.locator("#checks")
    expect(checks).to_contain_text("a figure was not in its source")
    expect(checks).to_contain_text("Asked for a share price")
    expect(checks.locator("tr", has_text="Stopped by the visitor")).to_contain_text("4")
    expect(checks).not_to_contain_text("ungrounded_numbers")


def test_the_page_starts_with_the_live_numbers(page: Page, site: Site) -> None:
    counts = {"visitors": STATS["visitors"]}
    page.clock.install()
    page.route("**/stats", lambda route: route.fulfill(json=STATS | counts))
    page.goto(f"{site.url}/performance")
    expect(page.locator("h2").first).to_have_text("Live now")
    expect(page.locator("#n-questions")).to_have_text("14")
    expect(page.locator("#n-today")).to_have_text("1 today (UTC)")
    expect(page.locator("#n-answered")).to_have_text("93%")
    expect(page.locator("#n-code")).to_have_text("77%")  # 10 of 13; asked before is left out
    expect(page.locator(".tile", has=page.locator("#n-code"))).to_contain_text("new answers")
    expect(page.locator("#n-fast")).to_have_text("typically after 420 ms")
    expect(page.locator("#n-model")).to_have_text("21.4 s")
    # One box for each number, without boxes inside it.
    borders = "e => [...e.children].map(c => getComputedStyle(c).borderTopWidth)"
    assert set(page.locator(".tile").first.evaluate(borders)) == {"0px"}
    # A new question appears without a reload.
    days = [
        *STATS["visitors"]["days"][:-1],
        {"day": "2026-12-31", "code": 2, "model": 0, "declined": 0},
    ]
    counts["visitors"] = STATS["visitors"] | {"days": days}
    page.clock.fast_forward(31_000)
    expect(page.locator("#n-questions")).to_have_text("15")
    expect(page.locator("#n-today")).to_have_text("2 today (UTC)")


def test_the_chart_of_the_days_agrees_with_its_table(page: Page, site: Site) -> None:
    page.route("**/stats", lambda route: route.fulfill(json=STATS))
    page.goto(f"{site.url}/performance")
    expect(page.locator("#w-code")).to_contain_text("10")
    expect(page.locator("#w-code")).to_contain_text("typically 420 ms")
    expect(page.locator("#w-model")).to_contain_text("typically 21.4 s")
    expect(page.locator("#w-declined")).to_contain_text("no time yet")
    # Three parts on December 30, one on the 31st, and none for a day without questions.
    bars = page.locator("#day-chart rect[class]")
    expect(bars).to_have_count(4)
    heights = [float(bar.get_attribute("height") or 0) for bar in bars.all()]
    assert heights[0] > 2 * heights[1] > 2 * heights[2] > 0
    page.get_by_text("Show as a table").click()
    rows = [line.inner_text().split() for line in page.locator("#days tr").all()]
    assert rows == [["Dec", *r] for r in (["29", *"000"], ["30", *"931"], ["31", *"100"])]


def test_the_chart_of_the_releases_shows_every_measurement(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/performance")
    for line, column in (("fb", 1), ("dv", 2)):
        cells = [
            c.inner_text() for c in page.locator(f".releases td:nth-child({column + 1})").all()
        ]
        measured = sum(cell.strip() != "\u2013" for cell in cells)
        assert measured >= 5
        expect(page.locator(f"#release-chart circle.{line}")).to_have_count(measured)
    # The public test is the main line, our own the thin one.
    widths = [
        float(
            page.locator(f"#release-chart polyline.{line}").evaluate(
                "e => parseFloat(getComputedStyle(e).strokeWidth)"
            )
        )
        for line in ("fb", "dv")
    ]
    assert widths[0] >= 2 * widths[1]


@pytest.mark.parametrize("visitors", [None, {**STATS["visitors"], "questions": 0, "since": None}])
def test_the_performance_page_works_without_counts(page: Page, site: Site, visitors: Any) -> None:
    page.route("**/stats", lambda route: route.fulfill(json={**STATS, "visitors": visitors}))
    page.goto(f"{site.url}/performance")
    expect(page.locator("#live")).to_contain_text("Live")
    words = "0 questions so far" if visitors else "The questions of all visitors"
    expect(page.locator("#visitors-since")).to_contain_text(words)
    expect(page.locator("#lat tr")).to_have_count(5)


def test_no_page_counts_the_tests(page: Page, site: Site) -> None:
    """Such a number is out of date with the next change."""
    for path in PAGES:
        page.goto(site.url + path)
        assert not re.search(r"\d\+? (automated )?tests\b", page.content()), path


def test_every_page_gives_the_same_score_for_the_current_search(page: Page, site: Site) -> None:
    """One page said 21 and 24 of 51 while Performance said 19."""
    page.goto(f"{site.url}/performance")
    row = page.locator("tr", has_text="FinanceBench, 51 numeric questions, search included")
    found = re.search(r"(\d+) correct", row.inner_text())
    assert found
    page.goto(f"{site.url}/design/decisions")
    text = page.locator("main").inner_text()
    for sentence in (
        "with the first search design and {} with the current one",
        "with the right page and {} with the search",
        "The search in use today gives {} correct",
    ):
        assert sentence.format(found[1]) in text
    assert f"answers {found[1]} of 51 FinanceBench" in text


@pytest.mark.parametrize("name", ["how-it-works", "decisions", "development"])
def test_the_contents_of_a_page_lead_to_their_part(page: Page, site: Site, name: str) -> None:
    page.goto(f"{site.url}/design/{name}")
    links = page.locator(".toc a")
    assert links.count() >= 6
    for link in links.all():
        expect(page.locator(link.get_attribute("href") or "")).to_have_count(1)


def test_only_the_current_phase_is_open_and_the_others_open_with_the_keyboard(
    page: Page, site: Site
) -> None:
    page.goto(f"{site.url}/design/development")
    phases = page.locator("details.phase")
    assert phases.count() >= 4
    expect(page.locator("details.phase[open]")).to_have_count(1)
    expect(page.locator("details.phase[open] .now")).to_have_text("current")
    for phase in phases.all():
        steps = phase.locator(".timeline > li").count()
        assert re.search(rf"\b{steps} steps?$", phase.locator("summary").inner_text().strip())
    first = phases.first
    expect(first.locator("h3").first).to_be_hidden()
    first.locator("summary").focus()
    page.keyboard.press("Enter")
    expect(first.locator("h3").first).to_be_visible()


def test_the_results_of_each_release_agree_with_their_arrows(page: Page, site: Site) -> None:
    """A wrong arrow or a missing reason would hide a drop."""
    page.goto(f"{site.url}/performance")
    row = page.locator("tr", has_text="FinanceBench, 51 numeric questions, search included")
    current = re.search(r"(\d+) correct", row.inner_text())
    last: dict[int, int] = {}
    rows = page.locator(".releases tr").all()[1:]
    assert len(rows) >= 9
    for line in rows:
        cells = [cell.inner_text().strip() for cell in line.locator("td").all()]
        assert len(cells) == 4
        # A release of one pull request names its issue: the request has no number before it.
        reason, links = re.split(r"(?:Code|Issue): ", cells[3], maxsplit=1)
        links, _, staging = links.partition(" \u00b7 Staging test: ")
        assert not staging or re.match(r"\d+ checks, ", staging)
        assert reason.strip().endswith((".", ").")) and re.match(
            r"\d+(, \d+)*( \u00b7 Issue|$)", links
        )
        for link in line.locator("a").all():
            number = link.inner_text()
            assert re.search(rf"/(pull|issues)/{number}$", link.get_attribute("href") or "")
        assert re.search(r"\d+ of \d+" if cells[1] == cells[2] else r"\d", " ".join(cells[1:]))
        for column, most in ((1, 51), (2, 502)):
            found = re.fullmatch(r"(\d+)(?:\s*([\u25b2\u25bc=])\s*(\d*))?", cells[column])
            if not found:
                assert cells[column] == "\u2013"
                continue
            score, change = int(found[1]), 0
            assert score <= most
            if column in last:
                change = score - last[column]
                assert found[2] == ("=" if not change else "\u25b2" if change > 0 else "\u25bc")
                assert int(found[3] or 0) == abs(change)
            else:
                assert found[2] is None
            last[column] = score
    assert current and last[1] == int(current[1])


@pytest.mark.parametrize("path", PAGES[1:])
def test_the_first_line_keeps_a_distance_from_the_menu(page: Page, site: Site, path: str) -> None:
    page.goto(f"{site.url}{path}")
    top = page.locator("header.top").bounding_box()
    first = page.locator("main > *").first.bounding_box()
    assert top and first and first["y"] - top["y"] - top["height"] >= 16


def test_the_map_shows_every_part_and_leads_to_it(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/design/parts")
    parts = page.locator(".map .part")
    assert parts.count() == page.locator(".map a.part").count() + 1  # the planned one
    expect(page.locator(".map .planned")).to_contain_text("Agent")
    size = page.viewport_size
    if size and size["width"] > 1000:  # the whole system on one screen
        box = page.locator(".map").bounding_box()
        assert box and box["height"] < 660
    for name in ("Search", "Checks", "Releases", "Monitoring"):
        page.goto(f"{site.url}/design/parts")
        page.locator(".map a.part", has_text=name).first.click()
        place = page.locator(":target").bounding_box()
        menu = page.locator("header.top").bounding_box()
        assert place and size and menu and menu["height"] <= place["y"] < size["height"]
    page.goto(f"{site.url}/design/parts")
    page.locator(".map a.part", has_text="Wren Help").click()
    expect(page.locator("h1")).to_have_text("How Wren Help answers")


def test_the_pages_of_design_lead_to_each_other(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/design")
    cards = page.locator(".deep a")
    names = [card.locator("b").inner_text() for card in cards.all()]
    assert len(names) == 4
    for name in names:
        page.locator(".deep a", has_text=name).click()
        expect(page.locator("h1")).to_have_text(name)
        expect(page.locator(".top nav a[aria-current]")).to_have_text("Design")
        expect(page.locator(".tabs a[aria-current]")).to_have_count(1)
        page.locator(".tabs a", has_text="Overview").click()
        expect(page.locator("h1")).to_have_text("Design")
    page.goto(f"{site.url}/design/help")
    expect(page.locator(".tabs a[aria-current]")).to_have_text("Wren Help")
    more = page.locator("details.more")
    for one in more.all():
        expect(one.locator("p, ul").first).to_be_hidden()
        one.locator("summary").click()
        expect(one.locator("p, ul").first).to_be_visible()


def test_the_path_of_a_question_changes_with_the_question(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/design")
    figure, reason = page.locator(".pick button").all()
    path = page.locator(".path:visible")
    expect(path).to_have_count(1)
    expect(path.locator("li")).to_have_count(5)
    expect(path).to_contain_text("22,292 / 51,217")
    assert round(100 * 22_292 / 51_217, 1) == 43.5
    reason.focus()
    page.keyboard.press("Enter")
    expect(reason).to_have_attribute("aria-pressed", "true")
    expect(figure).to_have_attribute("aria-pressed", "false")
    expect(path).to_have_count(1)
    expect(path.locator("li")).to_have_count(5)
    expect(path).to_contain_text("not SEC verified")
    expect(path).not_to_contain_text("51,217")
    for button, shown in ((reason, reason), (figure, figure)):  # twice changes nothing
        button.click()
        expect(path.locator("li").first).to_contain_text(shown.inner_text())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/architecture", "/design"),
        ("/architecture#model", "/design/parts#model"),
        ("/architecture#limits", "/design/how-it-works#limits"),
        ("/architecture#why-e2b", "/design/decisions#why-e2b"),
        ("/architecture#releases", "/design/development#releases"),
        ("/architecture/help#context", "/design/help#context"),
        ("/development#experiments", "/design/decisions#experiments"),
        ("/development#next", "/design/development#next"),
        ("/story", "/design/development"),
        ("/architecture#no-such-part", "/design#no-such-part"),
        ("/architecture#constructor", "/design#constructor"),
    ],
)
def test_an_old_link_leads_to_the_part_it_meant(page: Page, site: Site, old: str, new: str) -> None:
    page.goto(site.url + old)
    expect(page).to_have_url(site.url + new)
    expect(page.locator("h1")).to_be_visible()


def test_the_whole_menu_is_in_view_on_a_phone(page: Page, site: Site) -> None:
    for width in (320, 360, 375, 390, 412, 430, 600):
        page.set_viewport_size({"width": width, "height": 700})
        page.goto(f"{site.url}/design")
        for link in page.locator("header nav a").all():
            box = link.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, width


def test_the_shares_of_the_150_questions_add_up(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/performance")
    sizes = [int(n.split()[0]) for n in page.locator(".shares > span").all_inner_texts()]
    assert sizes == [51, 112, 150]
    for size, share in zip(sizes, page.locator(".share").all(), strict=True):
        parts = share.locator("i").all()
        assert sum(int(part.inner_text()) for part in parts) == size
        for part in parts:  # drawn as wide as its number says
            assert part.get_attribute("style") == f"flex:{part.inner_text()}"


def test_the_performance_page_works_with_the_real_counts(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/performance")
    expect(page.locator("#live")).to_contain_text("Live")
    expect(page.locator("#visitors-since")).to_have_text(re.compile(r"^[\d,]+ questions? "))
    expect(page.locator("#days tr")).to_have_count(14)
    expect(page.locator("#lat tr")).to_have_count(5)


def test_the_performance_page_says_when_the_server_is_away(page: Page, site: Site) -> None:
    page.route("**/stats", lambda route: route.abort())
    page.goto(f"{site.url}/performance")
    expect(page.locator("#live")).to_have_text("The server could not be reached")


def test_your_session_counts_the_questions_of_this_chat(page: Page, site: Site) -> None:
    ask(page, "What were Apple's net sales in 2023?")
    ask(page, "Should I buy Apple stock?")
    page.goto(f"{site.url}/performance")
    expect(page.locator("#s-questions")).to_have_text("2")
    expect(page.locator("#s-answered")).to_have_text("1")
    expect(page.locator("#s-declined")).to_have_text("1")


@pytest.mark.parametrize("path", PAGES)
def test_every_page_fits_the_screen_and_its_links_work(page: Page, site: Site, path: str) -> None:
    page.goto(site.url + path, wait_until="networkidle")  # also the figures that a script adds
    expect(page.locator("h1").first).to_be_visible()
    root = "document.documentElement"
    assert page.evaluate(f"{root}.scrollWidth <= {root}.clientWidth + 1")
    # The visitor's device may have a wider font than the one that runs this test.
    page.add_style_tag(content="* { font-family: 'DejaVu Sans', Verdana !important; }")
    assert page.evaluate(f"{root}.scrollWidth <= {root}.clientWidth + 1")
    links = page.eval_on_selector_all("a[href]", "all => all.map(a => a.href)")
    for link in {link for link in links if link.startswith(site.url)}:
        address, _, anchor = link.partition("#")
        reply = page.request.get(address)
        assert reply.ok, link
        if anchor:
            assert f'id="{anchor}"' in reply.text(), link


# The colour of every element with text, and the first solid background behind it, as 0-255.
TEXT_COLOURS = """() => {
  const pixel = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (colour) => {
    pixel.clearRect(0, 0, 1, 1); pixel.fillStyle = colour; pixel.fillRect(0, 0, 1, 1);
    return [...pixel.getImageData(0, 0, 1, 1).data];
  };
  const behind = (e) => {
    for (; e; e = e.parentElement) {
      const colour = rgba(getComputedStyle(e).backgroundColor);
      if (colour[3] === 255) return colour;
    }
    return [255, 255, 255, 255];
  };
  return [...document.body.querySelectorAll("*")]
    .filter((e) => !e.closest("svg") && e.checkVisibility()
      && [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))
    .map((e) => [e.textContent.trim().slice(0, 40), rgba(getComputedStyle(e).color), behind(e)]);
}"""


def light(colour: list[int]) -> float:
    """Relative luminance (WCAG 2)."""
    r, g, b = (
        c / 12.92 if (c := part / 255) <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for part in colour[:3]
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("path", PAGES)
def test_every_page_shows_the_logo_in_light_and_dark(
    page: Page, site: Site, path: str, theme: str
) -> None:
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.goto(site.url + path)
    logo = page.get_by_role("link", name="FinWren").get_by_role("img")
    expect(logo).to_be_visible()
    file = "logo-dark.svg" if theme == "dark" else "logo.svg"
    drawn = "i => i.decode().then(() => [i.src.split('/').pop(), i.naturalWidth > 0])"
    assert logo.evaluate(drawn) == [file, True]
    box = logo.bounding_box()
    assert box
    assert box["width"] / box["height"] == pytest.approx(1318 / 293, rel=0.02)  # not squeezed


BACKGROUND = "getComputedStyle(document.body).backgroundColor"


def test_the_theme_is_the_one_of_the_system_until_the_visitor_chooses(
    page: Page, site: Site
) -> None:
    html, theme = page.locator("html"), page.get_by_label("Theme")
    page.emulate_media(color_scheme="dark")
    expect(theme).to_have_value("")
    expect(html).to_have_attribute("data-theme", "dark")  # also when the system changes
    dark = page.evaluate(BACKGROUND)
    theme.select_option("Light")
    expect(html).to_have_attribute("data-theme", "light")
    assert page.evaluate(BACKGROUND) != dark
    expect(page.locator(".logo .light")).to_be_visible()
    expect(page.locator(".logo .dark")).to_be_hidden()
    # The choice holds on every page, after a reload, and against the system.
    for path in PAGES:
        page.goto(site.url + path)
        expect(theme).to_have_value("light")
        expect(html).to_have_attribute("data-theme", "light")
    page.emulate_media(color_scheme="light")
    theme.select_option("Dark")
    page.reload()
    expect(html).to_have_attribute("data-theme", "dark")
    assert page.evaluate(BACKGROUND) == dark
    page.goto(f"{site.url}/design")
    page.get_by_label("Theme").select_option("System")
    page.go_back()  # the browser can keep the page as it was
    expect(theme).to_have_value("")
    expect(html).to_have_attribute("data-theme", "light")


def test_the_open_list_of_themes_is_rounded_and_works_with_the_keyboard(
    page: Page, site: Site
) -> None:
    theme = page.get_by_label("Theme")
    closed = theme.bounding_box()
    theme.click()
    corner = "e => getComputedStyle(e, '::picker(select)').borderTopLeftRadius"
    assert theme.evaluate(corner) == "12px"
    screen = page.viewport_size
    assert screen
    for option in theme.locator("option").all():
        box = option.bounding_box()
        assert box
        assert box["x"] >= 0 and box["x"] + box["width"] <= screen["width"]
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    expect(theme).to_have_value("dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert theme.bounding_box() == closed  # the menu beside it does not move


def test_the_theme_is_known_before_the_page_is_drawn(page: Page, site: Site) -> None:
    page.get_by_label("Theme").select_option("Dark")
    page.add_init_script(
        "new MutationObserver((_, me) => { if (document.body) {"
        " window.atFirst = document.documentElement.dataset.theme; me.disconnect(); } })"
        ".observe(document, { childList: true, subtree: true })"
    )
    page.reload()
    assert page.evaluate("window.atFirst") == "dark"


def test_a_theme_chosen_in_one_tab_shows_in_the_others(page: Page, site: Site) -> None:
    other = page.context.new_page()
    other.goto(f"{site.url}/performance")
    page.get_by_label("Theme").select_option("Dark")
    expect(other.locator("html")).to_have_attribute("data-theme", "dark")
    expect(other.get_by_label("Theme")).to_have_value("dark")


@pytest.mark.parametrize(
    "storage",
    [
        "localStorage.setItem('finsight.theme', 'purple')",
        "Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked') } })",
    ],
)
def test_the_theme_works_with_a_wrong_or_no_stored_choice(
    page: Page, site: Site, storage: str
) -> None:
    page.add_init_script(storage)
    page.goto(f"{site.url}/design")
    theme = page.get_by_label("Theme")
    expect(theme).to_have_value("")
    theme.select_option("Dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")


def test_a_chat_goes_on_when_the_theme_changes(page: Page, site: Site) -> None:
    ask(page, "What were Apple's net sales in 2023?")
    answer = page.get_by_text("383,285").first
    expect(answer).to_be_visible()
    page.get_by_label("Theme").select_option("Dark")
    expect(answer).to_be_visible()


def test_without_the_picture_the_name_is_shown_and_still_leads_home(page: Page, site: Site) -> None:
    page.route("**/brand/*", lambda route: route.abort())
    page.goto(f"{site.url}/design", wait_until="networkidle")
    home = page.get_by_role("link", name="FinWren", exact=True)
    box = home.bounding_box()
    assert box
    assert box["width"] > 60  # room for the name, not only for the sign of a missing picture
    home.click()
    expect(page).to_have_url(f"{site.url}/")


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("path", ["/", *PAGES])
def test_text_is_easy_to_read_in_light_and_dark(
    page: Page, site: Site, path: str, theme: str
) -> None:
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.goto(site.url + path, wait_until="networkidle")
    colours = page.evaluate(TEXT_COLOURS)
    assert len(colours) > 5
    for text, front, back in colours:
        high, low = sorted((light(front), light(back)), reverse=True)
        assert (high + 0.05) / (low + 0.05) >= 4.5, text  # WCAG level AA


def test_a_link_into_a_page_stops_below_the_menu(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/performance#releases", wait_until="networkidle")
    menu = page.locator(".top").bounding_box()
    heading = page.locator("#releases").bounding_box()
    assert menu and heading
    assert page.evaluate("scrollY") > 0
    assert menu["y"] + menu["height"] <= heading["y"] < menu["y"] + menu["height"] + 120
