"""Every feature of the chat page, used as a visitor uses it. Add a test here with each new
feature: a control that disappears or stops working then fails the pull request."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Page, expect

from tests.browser.conftest import Site

SALES = "What was Apple's total net sales in fiscal 2023?"


def ask(page: Page, question: str) -> None:
    before = page.locator("#log .msg.a, #log .msg.refused").count()
    page.locator("#question").fill(question)
    page.locator("#send").click()
    expect(page.locator("#log .msg.a, #log .msg.refused")).to_have_count(before + 1)


def last(page: Page) -> str:
    return str(page.locator("#log .msg").last.inner_text())


# ---- the chat ---------------------------------------------------------------------------


def test_an_empty_chat_offers_examples_and_shows_new_chat(page: Page) -> None:
    expect(page.get_by_text("Try an example below")).to_be_visible()
    expect(page.locator("#examples .chip")).to_have_count(4)
    # Visible from the start, so that nobody has to look for it; there is nothing to clear yet.
    expect(page.get_by_role("button", name="New chat")).to_be_visible()
    expect(page.get_by_role("button", name="New chat")).to_be_disabled()


def test_an_example_is_asked_with_one_click(page: Page) -> None:
    page.locator("#examples .chip").first.click()
    expect(page.locator("#log .msg.a, #log .msg.refused")).to_have_count(1)
    expect(page.locator("#log .q")).to_contain_text("Apple's total net sales")
    expect(page.locator("#examples")).to_be_hidden()


def test_new_chat_clears_the_conversation(page: Page) -> None:
    ask(page, SALES)
    page.get_by_role("button", name="New chat").click()
    expect(page.locator("#log .msg")).to_have_count(0)
    expect(page.locator("#examples")).to_be_visible()
    ask(page, "and in 2022?")  # no longer about Apple
    assert "394,328" not in last(page)


def test_new_chat_stays_in_view_in_a_long_conversation(page: Page) -> None:
    for _ in range(4):
        ask(page, SALES)
    page.locator("#question").scroll_into_view_if_needed()
    expect(page.get_by_role("button", name="New chat")).to_be_in_viewport()
    page.reload()
    expect(page.locator("#log .msg.a")).to_have_count(4)
    expect(page.get_by_role("button", name="New chat")).to_be_enabled()


def test_new_chat_works_while_an_answer_is_written(page: Page, site: Site) -> None:
    site.model.wait.clear()
    page.locator("#question").fill(SALES)
    page.locator("#send").click()
    expect(page.locator(".steps li.active")).to_be_visible()
    page.get_by_role("button", name="New chat").click()
    expect(page.locator("#log .msg")).to_have_count(0)
    site.model.wait.set()
    page.reload()
    expect(page.locator("#log .msg")).to_have_count(0)


def start_slowly(page: Page, site: Site) -> None:
    site.model.wait.clear()
    page.locator("#question").fill(SALES)
    page.locator("#send").click()
    expect(page.locator(".steps li.active")).to_have_text("Writing the answer")


def test_stop_gives_the_question_back_and_the_next_one_works(page: Page, site: Site) -> None:
    stop = page.get_by_role("button", name="Stop")
    expect(stop).to_be_hidden()
    start_slowly(page, site)
    expect(stop).to_be_in_viewport()
    expect(page.locator("#send")).to_be_hidden()
    stop.click()
    expect(page.locator("#log .msg.refused")).to_contain_text("You stopped this question.")
    expect(page.locator(".clock")).to_have_count(0)
    expect(stop).to_be_hidden()
    expect(page.locator("#question")).to_have_value(SALES)
    expect(page.locator("#question")).to_be_focused()
    site.model.wait.set()
    page.keyboard.press("Enter")
    expect(page.locator("#log .msg.a")).to_contain_text("383,285")
    page.reload()
    expect(page.locator("#log .msg.refused")).to_contain_text("You stopped this question.")
    expect(page.locator("#log .msg.a")).to_have_count(1)


def test_stop_works_after_a_return_and_keeps_what_was_typed(page: Page, site: Site) -> None:
    start_slowly(page, site)
    page.goto("/design")
    page.goto("/")
    expect(page.locator(".clock")).to_be_visible()
    page.locator("#question").fill("What was Boeing's revenue?")
    page.locator("#question").press("Enter")  # one question at a time
    expect(page.locator("#log .q")).to_have_count(1)
    page.get_by_role("button", name="Stop").click()
    expect(page.locator("#log .msg.refused")).to_have_count(1)
    expect(page.locator("#question")).to_have_value("What was Boeing's revenue?")
    page.reload()  # it is over: the page does not ask it again
    expect(page.locator("#log .msg.refused")).to_have_count(1)
    expect(page.locator(".clock")).to_have_count(0)


def test_new_chat_stops_the_question(page: Page, site: Site) -> None:
    start_slowly(page, site)
    with page.expect_request(lambda r: r.method == "DELETE" and "/ask/" in r.url):
        page.get_by_role("button", name="New chat").click()
    expect(page.locator("#log .msg")).to_have_count(0)
    expect(page.locator("#send")).to_be_enabled()


def test_a_follow_up_uses_the_question_before(page: Page) -> None:
    ask(page, SALES)
    ask(page, "and in 2022?")
    assert "394,328" in last(page)
    assert "Interpreted as" in last(page)


def test_the_conversation_survives_another_page(page: Page) -> None:
    ask(page, SALES)
    page.goto("/design")
    page.goto("/")
    expect(page.locator("#log .msg.a")).to_contain_text("383,285")
    ask(page, "and in 2022?")
    assert "394,328" in last(page)


def test_a_question_goes_on_when_the_visitor_leaves_and_returns(page: Page, site: Site) -> None:
    site.model.wait.clear()
    page.locator("#question").fill(SALES)
    page.locator("#send").click()
    expect(page.locator(".steps li.active")).to_be_visible()
    page.goto("/design")
    page.goto("/")
    expect(page.locator(".clock")).to_be_visible()
    site.model.wait.set()
    expect(page.locator("#log .msg.a")).to_contain_text("383,285")


# ---- an answer --------------------------------------------------------------------------


def test_an_answer_shows_its_check_its_source_and_how_it_was_made(page: Page) -> None:
    ask(page, SALES)
    expect(page.locator(".check")).to_contain_text(re.compile("SEC verified"))
    page.get_by_text("Show the source passage").click()
    expect(page.locator(".sources .src")).to_contain_text("Total net sales were $383,285 million")
    expect(page.locator(".sources mark")).to_have_text("383,285")
    page.get_by_text(re.compile("How this answer was made")).click()
    expect(page.locator(".trace ol")).to_contain_text("Language model")
    assert "undefined" not in last(page)


def test_a_calculation_shows_its_inputs_and_marks_them_in_the_source(page: Page) -> None:
    ask(page, "What share of Apple's net sales was spent on research in fiscal 2023?")
    expect(page.locator(".calc")).to_contain_text("= 7.8%")
    expect(page.locator(".calc tr")).to_have_count(3)
    page.get_by_text("Show the source passage").click()
    assert set(page.locator(".sources mark").all_inner_texts()) == {"29,915", "383,285"}


@pytest.mark.parametrize(
    ("question", "verdict", "figures"),
    [
        (  # calculated from two years
            "Did Apple's revenue grow from 2021 to 2023?",
            "Yes. Total revenue rose from $365,817 million in fiscal 2021",
            ".calc",
        ),
        (  # one filed figure
            "Was Apple's operating cash flow positive in 2023?",
            "Yes. Cash from operating activities was positive in fiscal 2023: $110,543 million.",
            ".series",
        ),
    ],
)
def test_a_yes_no_question_shows_its_verdict_first(
    page: Page, question: str, verdict: str, figures: str
) -> None:
    ask(page, question)
    answer = page.locator(".msg.a").last
    expect(answer.locator(".verdict")).to_contain_text(verdict)
    expect(answer.locator(".headline").first).to_contain_text("Yes.")
    expect(answer.locator(figures)).to_be_visible()
    expect(answer).to_contain_text("SEC verified")
    assert last(page).count("Yes.") == 1  # the verdict is not said twice
    text = copied(page)
    assert text.count("Answer: Yes. ") == 1 and "undefined" not in text
    page.reload()
    expect(page.locator(".msg.a").last.locator(".verdict")).to_contain_text(verdict)


def test_the_companys_own_free_cash_flow_stands_under_the_calculated_one(page: Page) -> None:
    ask(page, "Apple free cash flow 2023")
    expect(page.locator(".calc")).to_contain_text("99,584")
    own = page.locator(".own")
    expect(own).to_contain_text("As the company reports it: $98,000 million.")
    page.get_by_text("Show the source passage").click()
    marks = page.locator(".sources mark").all_inner_texts()
    assert "98,000" in marks and "111,443" not in marks
    page.reload()
    expect(own).to_contain_text("$98,000 million")


def test_the_source_shows_the_row_of_the_figure_as_a_table(page: Page) -> None:
    """The passage was once cut after 400 characters, before the figure that it proves."""
    ask(page, "What did Apple spend on distribution and transportation in fiscal 2023?")
    page.get_by_text("Show the source passage").click()
    mark = page.locator(".sources mark")
    expect(mark).to_have_count(1)  # not the 297 of the new stores in 2021
    expect(mark).to_have_text("297")
    expect(mark).to_be_in_viewport()
    rows = page.locator(".sources tr").evaluate_all(
        "rows => rows.map(r => [...r.cells].map(c => c.textContent))"
    )
    assert rows == [
        ["($ millions)", "2023", "2022", "2021"],
        ["Distribution and transportation", "$297", "$260", "$306"],
        ["New stores", "232", "193", "297"],
        ["Change", "(5%)", "2%", "\u2014%"],
        ["", "", "2023", "2022"],
        ["Total capital expenditures", "", "$819", "$720"],
    ]
    # The years stay above their columns in a long table.
    expect(page.locator(".sources tr.years")).to_have_count(2)
    # A wide table scrolls inside its box, never the page.
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.reload()
    page.get_by_text("Show the source passage").click()
    expect(page.locator(".sources mark")).to_be_in_viewport()


def test_several_years_come_as_a_table_with_links_to_the_reports(page: Page) -> None:
    ask(page, "Apple net sales from 2021 to 2023")
    rows = page.locator(".series tr")
    expect(rows).to_have_count(4)
    expect(rows.nth(2)).to_contain_text("394,328")
    links = page.locator(".series a")
    expect(links).to_have_count(3)
    assert (links.first.get_attribute("href") or "").endswith("/000032019321000106/aapl-2021.htm")
    expect(page.locator(".check.verified")).to_be_visible()


def test_a_source_links_to_its_report(page: Page) -> None:
    for question, summary in (
        (SALES, "Show the source passage"),
        ("Apple made up net sales in fiscal 2023", "Show the passage I read"),
    ):
        ask(page, question)
        answer = page.locator("#log .msg").last
        answer.get_by_text(summary).click()
        link = answer.get_by_role("link", name="Open the report")
        expect(link).to_be_visible()
        assert (link.get_attribute("href") or "").endswith("/000032019323000106/aapl-2023.htm")
        assert link.get_attribute("target") == "_blank"  # the chat stays open


def test_a_standard_figure_of_one_year_comes_at_once_with_its_report(
    page: Page, site: Site
) -> None:
    site.model.wait.clear()  # the model is busy, and is not needed
    ask(page, "What was Apple's total net sales in fiscal 2022?")
    answer = page.locator("#log .msg").last
    expect(answer).to_contain_text("394,328")
    expect(answer.locator(".check")).to_contain_text("SEC verified")
    link = answer.locator('a[href*="sec.gov"]').first
    assert (link.get_attribute("href") or "").endswith("/000032019322000106/aapl-2022.htm")
    answer.get_by_text(re.compile("How this answer was made")).click()
    expect(page.locator(".trace ol")).not_to_contain_text("Language model")
    site.model.wait.set()


def test_two_figures_for_one_name_say_what_each_one_is(page: Page) -> None:
    ask(page, "Apple Americas segment revenue 2023")
    rows = page.locator(".series tr")
    expect(rows).to_have_count(3)
    for row, value, words in ((1, "170,000", "Total revenues"), (2, "162,560", "Net sales")):
        expect(rows.nth(row)).to_contain_text(value)
        expect(rows.nth(row).locator(".which")).to_contain_text(f'"{words}" in the report')


def test_the_label_is_ticked_only_when_the_sec_agrees(page: Page) -> None:
    """The labels have no colour of their own, so the sign and the fill must tell them apart."""

    def look(label: str) -> tuple[str, str]:
        mark = page.locator(f"{label} b").last
        script = (
            "(e) => [getComputedStyle(e, '::before').content, getComputedStyle(e).backgroundColor]"
        )
        sign, fill = mark.evaluate(script)
        return sign, fill

    ask(page, SALES)
    sign, fill = look(".check.verified")
    assert "\u2713" in sign and fill != "rgba(0, 0, 0, 0)"
    ask(page, "What share of Apple's net sales was spent on research in fiscal 2023?")
    sign, fill = look(".check:not(.verified)")
    assert "\u2713" not in sign and fill == "rgba(0, 0, 0, 0)"


def test_a_wrong_figure_is_withheld(page: Page) -> None:
    ask(page, "Apple made up net sales in fiscal 2023")
    assert "999,999" not in last(page)
    assert "not shown" in last(page)


def test_the_passages_can_be_read_when_no_answer_is_shown(page: Page) -> None:
    ask(page, "Apple made up net sales in fiscal 2023")
    answer = page.locator("#log .msg").last
    answer.get_by_text("Show the passage I read").click()
    source = answer.locator("details.sources")
    expect(source.locator(".passage")).to_contain_text("Total net sales were $383,285 million")
    expect(source).to_contain_text("did not confirm the answer")
    expect(source.locator("mark")).to_have_count(0)
    expect(answer.get_by_text("I can answer this question:")).to_be_visible()
    page.reload()  # the conversation is drawn again
    expect(page.get_by_text("Show the passage I read")).to_be_visible()
    page.locator(".choices .chip").last.click()
    expect(page.locator("#log .msg.a")).to_have_count(1)
    assert "383,285" in last(page)


def test_a_figure_of_another_year_in_the_table_is_withheld_and_says_why(page: Page) -> None:
    ask(page, "How many stores did Apple have in China in fiscal 2023?")
    assert "54" in last(page)
    ask(page, "Why were there so many stores of Apple in China in fiscal 2022?")  # for the model
    assert "54" not in last(page) and "belongs to another year" in last(page)
    expect(page.locator(".refused .label").last).to_have_text(
        "Withheld: figure of another year or row"
    )


def test_a_figure_read_from_its_table_says_how_it_was_made(page: Page) -> None:
    ask(page, "retail stores of apple in china 2022")
    assert "51" in last(page) and "54" not in last(page).split("Source")[0]
    page.locator("#log details.trace summary").last.click()
    steps = page.locator("#log details.trace").last
    expect(steps).to_contain_text("Table reader")
    expect(steps).not_to_contain_text("Language model")


def test_a_missing_report_can_be_added_from_the_answer(page: Page) -> None:
    question = "How many stores did Apple have in China in fiscal 2025?"
    ask(page, question)
    expect(page.locator(".refused .label").last).to_have_text("Report not in the list")
    assert "for fiscal 2025" in last(page) and "54" not in last(page)
    box = page.locator(".inline-load").last
    expect(box.get_by_label("Stock ticker")).to_have_value("AAPL")
    expect(box.get_by_label("Fiscal year (optional)")).to_have_value("2025")
    box.get_by_role("button", name="Add").click()
    box.get_by_role("button", name="Ask about it").click()  # asks the question again
    expect(page.locator("#log .q")).to_have_count(2)
    expect(page.locator("#log .q").last).to_have_text(question)
    expect(page.locator("#log .msg.refused")).to_have_count(2)  # this library stays as it is
    page.locator(".choices .chip").last.click()
    expect(page.locator("#log .q").last).to_contain_text("fiscal 2023")


def test_a_hopeless_question_says_why_and_offers_what_can_be_asked(page: Page) -> None:
    ask(page, "What was Apple's revenue on Mars in 2023?")
    expect(page.locator(".refused .label").last).to_have_text("Not mentioned")
    assert 'I did not find "Mars"' in last(page)
    ask(page, "What will Apple's revenue be in 2060?")
    expect(page.locator(".refused .label").last).to_have_text("Not known yet")
    page.locator(".choices .chip").last.click()
    expect(page.locator("#log .q").last).to_contain_text("fiscal 2023")


def test_a_choice_is_asked_with_one_click(page: Page) -> None:
    ask(page, "What was Apple's margin in fiscal 2023?")
    choices = page.locator(".choices .chip")
    expect(choices).to_have_count(3)
    first = choices.first.inner_text()
    choices.first.click()
    expect(page.locator("#log .q").last).to_have_text(first)
    expect(page.locator("#log .msg.a, #log .msg.refused")).to_have_count(2)


def test_pasted_text_is_used_and_can_be_put_away(page: Page) -> None:
    page.get_by_role("button", name="Paste report text instead").click()
    page.locator("#context").fill("Annual report, pasted. Total revenue was $777 million in 2023.")
    ask(page, "What was total revenue in 2023?")
    assert "$777 million" in last(page)
    expect(page.locator(".check")).to_contain_text("Found in your text")
    page.get_by_role("button", name="Use the company list instead").click()
    expect(page.locator("#context")).to_be_hidden()
    ask(page, SALES)
    assert "383,285" in last(page)


def test_an_error_is_shown_and_the_next_question_works(page: Page) -> None:
    page.route("**/ask/stream", lambda route: route.abort(), times=1)
    page.locator("#question").fill(SALES)
    page.locator("#send").click()
    expect(page.locator("#log .msg.refused")).to_contain_text("Network error")
    page.locator("#question").fill(SALES)
    page.locator("#send").click()
    expect(page.locator("#log .msg.a")).to_contain_text("383,285")


# ---- the companies ----------------------------------------------------------------------


def test_the_company_list_can_be_searched_and_starts_a_question(page: Page) -> None:
    expect(page.locator("#libcount")).to_have_text("2 ready")
    page.locator("#filter").fill("micro")
    expect(page.locator("#companies button")).to_have_count(1)
    page.locator("#companies button").click()
    expect(page.locator("#question")).to_have_value(
        "What was Microsoft Corp's total revenue in fiscal 2023?"
    )
    page.locator("#filter").fill("zzz")
    expect(page.locator("#companies")).to_contain_text("Not added yet")


def test_a_company_can_be_added(page: Page) -> None:
    page.locator("#ticker").fill("12")
    page.locator("#addbtn").click()
    expect(page.locator("#addstatus")).to_contain_text("A ticker is 1-10 letters")
    page.locator("#ticker").fill("tsla")
    page.locator("#tyear").fill("1990")
    page.locator("#addbtn").click()
    expect(page.locator("#addstatus")).to_contain_text("The year should look like 2022")
    page.locator("#tyear").fill("2024")
    page.locator("#addbtn").click()
    expect(page.locator("#addstatus")).to_contain_text("Ready: Tesla, Inc., fiscal 2024")
    expect(page.locator("#libcount")).to_have_text("3 ready")
    page.locator("#addstatus").get_by_role("button", name="Ask about it").click()
    expect(page.locator("#question")).to_have_value(re.compile("Tesla, Inc.'s total revenue"))


def test_a_company_that_cannot_be_added_says_why(page: Page) -> None:
    page.locator("#ticker").fill("FAIL")
    page.locator("#addbtn").click()
    expect(page.locator("#addstatus")).to_contain_text("The SEC lists no company")


TESLA = [
    "What was Tesla, Inc.'s total revenue in fiscal 2024?",
    "What was Tesla, Inc.'s net income in fiscal 2024?",
    "Tesla, Inc.'s net income from 2022 to 2024",
    "What were Tesla, Inc.'s total assets in fiscal 2024?",
]


def add_report(page: Page, ticker: str, year: str = "") -> None:
    page.locator("#ticker").fill(ticker)
    page.locator("#tyear").fill(year)
    page.locator("#addbtn").click()


def test_the_chat_says_when_a_report_is_ready_and_offers_questions(page: Page) -> None:
    add_report(page, "TSLA", "2024")
    added = page.locator("#log .msg.added")
    expect(added).to_contain_text("You can now ask about Tesla, Inc., fiscal 2024.")
    expect(added.locator(".chip")).to_have_text(TESLA)
    add_report(page, "TSLA", "2024")  # it is there already: said at once, not loaded again
    expect(added).to_have_count(2)
    page.reload()
    expect(added).to_have_count(2)
    page.get_by_role("button", name="Paste report text instead").click()
    added.last.locator(".chip").nth(1).click()
    expect(page.locator("#log .q")).to_have_text([TESLA[1]])
    expect(page.locator("#context")).to_be_hidden()
    expect(page.locator("#send")).to_be_enabled()


@pytest.mark.parametrize("way", ["reload", "another page", "new chat"])
def test_a_visitor_who_leaves_while_a_report_loads_is_told_on_return(page: Page, way: str) -> None:
    if way == "new chat":
        ask(page, "made up")
    add_report(page, "TSLA", "2024")
    expect(page.locator("#addstatus")).to_contain_text("Reading the report")
    if way == "reload":
        page.reload()
    elif way == "new chat":
        page.locator("#newchat").click()
        expect(page.locator("#log .q")).to_have_count(0)
    else:
        page.get_by_role("link", name="Design").first.click()
        expect(page).to_have_url(re.compile("/design"))
        page.get_by_role("link", name="Wren Assistant").first.click()
    added = page.locator("#log .msg.added")
    expect(added.locator(".chip")).to_have_text(TESLA)
    expect(page.locator("#libcount")).to_have_text("3 ready")
    page.reload()  # said once, not after each visit
    page.wait_for_timeout(3_000)
    expect(added).to_have_count(1)


def test_a_report_that_fails_is_reported_in_the_chat_also_after_a_reload(page: Page) -> None:
    add_report(page, "FAIL")
    refused = page.locator("#log .msg.refused")
    expect(refused).to_contain_text("FAIL could not be added. The SEC lists no company")
    add_report(page, "FAIL", "2022")
    page.reload()
    expect(refused).to_have_count(2)
    expect(refused.last).to_contain_text("The SEC lists no company")
    expect(page.locator("#log .msg.added")).to_have_count(0)


def test_two_reports_asked_for_in_a_row_are_both_reported(page: Page) -> None:
    ask(page, "What was Tesla's revenue in fiscal 2023?")
    box = page.locator(".inline-load")
    box.get_by_label("Stock ticker").fill("TSLA")
    box.get_by_role("button", name="Add").click()
    add_report(page, "SBUX", "2024")
    page.reload()
    expect(page.locator("#log .msg.added")).to_have_count(2)
    expect(page.locator("#log")).to_contain_text("Tesla, Inc., fiscal 2025")
    expect(page.locator("#log")).to_contain_text("Starbucks Corp, fiscal 2024")


def test_a_question_that_waits_for_a_report_is_kept_over_a_reload(page: Page) -> None:
    ask(page, "Starbuks revenue 2023")
    page.locator(".inline-load").get_by_role("button", name="Add").click()
    expect(page.locator(".inline-load")).to_contain_text("Reading the report")
    page.reload()
    added = page.locator("#log .msg.added")
    expect(added).to_contain_text("Your question is still open")
    expect(added.locator(".chip")).to_have_text(["Starbucks Corp revenue 2023"])


def test_a_chat_kept_by_the_release_before_still_opens(page: Page) -> None:
    old = '{"items":[{"t":"b","text":"hello","cls":"q","label":null}],"pending":null}'
    page.evaluate("(old) => sessionStorage.setItem('finsight.chat.v1', old)", old)
    page.reload()
    expect(page.locator("#log .q")).to_have_text("hello")
    add_report(page, "TSLA")
    expect(page.locator("#log .msg.added")).to_have_count(1)


def test_the_page_holds_only_what_is_needed_to_ask(page: Page) -> None:
    footer = page.locator("footer")
    expect(footer).to_contain_text(
        "Not investment advice. Check answers that are not SEC verified."
    )
    expect(footer).not_to_contain_text("Limitations")
    expect(page.locator(".intro li")).to_have_count(0)
    assert footer.evaluate("e => getComputedStyle(e).borderTopWidth") == "0px"
    # The header holds the name, so the page does not repeat it below.
    expect(page.locator(".intro h1")).to_have_text("Answers from SEC filings you can verify.")
    bird = page.locator(".intro h1 img:visible")
    expect(bird).to_have_attribute("src", "/brand/bird.svg")
    page.locator("#theme").select_option("dark")
    expect(bird).to_have_attribute("src", "/brand/bird-dark.svg")


def test_an_unknown_company_can_be_added_inside_the_chat(page: Page) -> None:
    ask(page, "What was Tesla's revenue in fiscal 2023?")
    box = page.locator(".inline-load")
    box.get_by_label("Stock ticker").fill("TSLA")
    box.get_by_role("button", name="Add").click()
    expect(box).to_contain_text("Ready: Tesla, Inc.")


def test_a_misspelt_company_is_suggested_added_and_asked_about(page: Page) -> None:
    ask(page, "Starbuks revenue 2023")
    expect(page.locator(".refused .label").last).to_have_text("Company not in the list")
    assert "Are you looking for Starbucks Corp (SBUX)?" in last(page)
    page.reload()  # the offer is still there
    box = page.locator(".inline-load")
    expect(box.get_by_label("Stock ticker")).to_have_value("SBUX")
    expect(box.get_by_label("Fiscal year (optional)")).to_have_value("2023")
    box.get_by_role("button", name="Add").click()
    expect(box.get_by_role("button", name="Ask about it")).to_be_visible()
    expect(page.locator("#log .msg.added")).to_have_count(0)  # its own question comes first
    box.get_by_role("button", name="Ask about it").click()
    expect(page.locator("#log .q").last).to_have_text("Starbucks Corp revenue 2023")
    expect(page.locator("#log .msg.a")).to_have_count(1)


def test_several_companies_of_one_name_are_offered(page: Page) -> None:
    ask(page, "How much revenue did Target have?")
    box = page.locator(".inline-load")
    expect(box.locator(".chip")).to_have_text(["Target Corp (TGT)", "Target Group Inc. (CBDY)"])
    expect(box.get_by_label("Stock ticker")).to_have_value("")
    box.get_by_role("button", name="(CBDY)").click()
    expect(box.get_by_label("Stock ticker")).to_have_value("CBDY")
    box.get_by_role("button", name="(TGT)").click()
    expect(box.get_by_role("button", name="(TGT)")).to_have_attribute("aria-pressed", "true")
    expect(box.get_by_role("button", name="(CBDY)")).to_have_attribute("aria-pressed", "false")
    expect(box.get_by_label("Stock ticker")).to_have_value("TGT")
    # Another ticker than the ones offered: the waiting question is not about that company.
    box.get_by_label("Stock ticker").fill("TSLA")
    box.get_by_role("button", name="Add", exact=True).click()
    box.get_by_role("button", name="Ask about it").click()
    expect(page.locator("#question")).to_have_value(re.compile("Tesla, Inc.'s total revenue"))


# ---- taking an answer along --------------------------------------------------------------


def copied(page: Page) -> str:
    """What the Copy button of the last answer puts on the clipboard."""
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.locator("#log .msg").last.get_by_role("button", name="Copy").click()
    expect(page.get_by_role("button", name="Copied")).to_be_visible()
    return str(page.evaluate("navigator.clipboard.readText()"))


def test_a_copied_answer_holds_its_formula_its_source_and_its_check(page: Page) -> None:
    ask(page, "What share of Apple's sales was research in 2023?")
    text = copied(page)
    for line in (
        "Question: What share of Apple's sales was research in 2023?",
        "Answer: 7.8%",
        "  A = Research and development, 2023: $29,915 million",
        "  B = Total net sales, 2023: $383,285 million",
        "  A / B * 100 = 7.8%",
    ):
        assert line in text.splitlines()
    assert "Check: Found in the filing, not SEC verified." in text
    assert re.search(r"^- .+: https://www\.sec\.gov/Archives/\S+\.htm$", text, re.MULTILINE)
    assert "[Source" not in text and "undefined" not in text and "null" not in text
    page.reload()
    assert copied(page) == text


def test_a_copied_table_names_the_report_of_each_year(page: Page) -> None:
    ask(page, SALES)
    ask(page, "and from 2021 to 2023?")
    text = copied(page)
    assert "Interpreted as: " in text and "USD millions" in text
    assert "FY2022: 394,328" in text and "Check: SEC verified." in text
    assert len(re.findall(r"^- 10-K filed \d{4}-\d\d-\d\d: https://", text, re.MULTILINE)) == 3


def test_copy_works_without_the_clipboard_of_a_secure_page(page: Page) -> None:
    page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    page.reload()
    ask(page, SALES)
    page.locator("#log .msg").last.get_by_role("button", name="Copy").click()
    expect(page.get_by_role("button", name="Copied")).to_be_visible()
    page.locator("#question").focus()
    page.keyboard.press("Control+V")
    expect(page.locator("#question")).to_have_value(re.compile(r"Question: .+\$383,285 million"))


def table(page: Page, folder: Path) -> tuple[str, list[dict[str, str]]]:
    with page.expect_download() as started:
        page.locator("#log .msg").last.get_by_role("button", name="Download table").click()
    file = folder / "table.csv"
    started.value.save_as(file)
    with file.open(encoding="utf-8-sig", newline="") as f:
        return started.value.suggested_filename, list(csv.DictReader(f))


def test_the_table_of_several_years_can_be_downloaded(page: Page, tmp_path: Path) -> None:
    ask(page, SALES)
    expect(page.get_by_role("button", name="Download table")).to_have_count(0)  # one figure
    ask(page, "Apple net sales from 2021 to 2023")
    name, rows = table(page, tmp_path)
    assert name == "AAPL-total-revenue-2021-2023.csv"
    assert [r["Fiscal year"] for r in rows] == ["2021", "2022", "2023"]
    assert rows[1]["Value"] == "394328000000" and rows[1]["Unit"] == "USD"
    assert rows[1]["10-K filed"] == "2022-11-03"
    assert rows[1]["Report"].startswith("https://www.sec.gov/")


def test_a_table_with_gaps_losses_and_odd_names(page: Page, tmp_path: Path) -> None:
    """A name must not run as a formula in a spreadsheet, and a gap is not a zero."""
    company = '=HYPERLINK("http://x","Apple, Inc.")'
    link = "https://www.sec.gov/Archives/a.htm"
    year = {"period_end": None, "ratio": None, "note": None, "filed": None, "filing_url": None}
    points = [
        {**year, "fiscal_year": 2021, "value_usd": -1234567.5, "filed": "2022-01-02"},
        {**year, "fiscal_year": 2022, "value_usd": None},
        {
            **year,
            "fiscal_year": 2023,
            "value_usd": 0,
            "note": "a\nb",
            "filed": "2024-01-02",
            "filing_url": link,
        },
    ]
    series = {"ticker": "AAPL", "company": company, "metric": "net income", "points": points}
    result = {"answer": "x", "citations": [], "refused": False, "model": "m", "request_id": "r"}
    result |= {"latency_ms": 1, "verification": "sec_verified", "series": {**series, "unit": "usd"}}
    body = json.dumps({"result": result}) + "\n"
    page.route("**/ask/stream", lambda route: route.fulfill(body=body))
    ask(page, "Apple net income from 2021 to 2023")
    _, rows = table(page, tmp_path)
    assert [r["Value"] for r in rows] == ["-1234567.5", "", "0"]
    assert rows[0]["Company"] == "'" + company and rows[2]["Note"] == "a\nb"
    text = copied(page)
    assert "FY2021: -1\nFY2022: not available\nFY2023 (a\nb): 0\n" in text
    assert text.count("- 10-K filed") == 1  # the only one with a link


def test_a_question_without_an_answer_has_nothing_to_copy(page: Page) -> None:
    ask(page, "Should I buy Apple stock?")
    expect(page.get_by_role("button", name="Copy")).to_have_count(0)


# ---- the page as a whole ----------------------------------------------------------------


def test_nothing_is_cut_off_at_the_side(page: Page) -> None:
    ask(page, SALES)
    ask(page, "Apple net sales from 2021 to 2023")
    wide = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert wide <= 0


def test_the_menu_opens_every_page(page: Page) -> None:
    names = page.locator("header nav a").all_inner_texts()
    assert names == ["Wren Assistant", "MCP Integration", "Design", "Performance"]
    for name in [*names[1:], names[0]]:
        page.locator("header nav").get_by_role("link", name=name).click()
        expect(page.locator("header nav a[aria-current=page]")).to_have_text(name)
        assert "{{" not in page.content()
