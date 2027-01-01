import time
from collections.abc import Sequence
from types import SimpleNamespace

import pytest

from finsight.checks.units import NO_UNIT
from finsight.llm import FakeLLM
from finsight.prompts import REFUSAL, SYSTEM_PROMPTS, AnswerFormat, Message
from finsight.rag.index import Chunk
from finsight.schemas import AskRequest, Filters
from finsight.service import AnswerService, Passage, SecCheck, _citations, split_context

CTX = "Total net sales were $383,285 million in 2023.\n\nWe had about 161,000 employees."


def ask(service: AnswerService, question: str, context: str | None = CTX) -> dict[str, object]:
    return service.answer(AskRequest(question=question, context=context)).model_dump()


def test_happy_path_returns_answer_with_citation() -> None:
    llm = FakeLLM()
    out = ask(AnswerService(llm=llm), "What were total net sales in 2023?")
    assert out["refused"] is False
    assert out["answer"] == "Total net sales were $383,285 million in 2023. [Source 1]"
    citations = out["citations"]
    assert isinstance(citations, list) and citations[0]["tag"] == "Source 1"
    assert out["model"] == "fake"
    assert len(llm.calls) == 1


def test_input_guardrail_skips_the_model() -> None:
    llm = FakeLLM()
    out = ask(AnswerService(llm=llm), "Should I buy Apple stock?")
    assert out["refused"] is True and out["reason"] == "investment_advice"
    assert llm.calls == []


def test_no_sources_refused_without_calling_model() -> None:
    llm = FakeLLM()
    out = ask(AnswerService(llm=llm), "What was revenue in 2023?", context=None)
    assert out["reason"] == "no_sources"
    assert llm.calls == []


def test_misspelt_company_is_offered_but_never_filled_in() -> None:
    class StubRetriever:
        index = SimpleNamespace(companies={"BA": "BOEING CO", "AAPL": "Apple Inc."})

        def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
            return []

    llm = FakeLLM()
    service = AnswerService(llm=llm, retriever=StubRetriever())
    result = service.answer(AskRequest(question="oeing's net income 2022"))
    assert result.refused and result.reason == "no_sources"
    assert result.suggestions == ["Boeing's net income 2022"]
    # The company is known here, so nothing is offered.
    assert service.answer(AskRequest(question="Boeing's net income 2022")).suggestions == []
    assert llm.calls == []


class AdobeRetriever:
    index = SimpleNamespace(
        companies={"ADBE": "ADOBE INC."},
        catalog=lambda: {"ADBE": ("ADOBE INC.", {2017, 2022})},
    )

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
        return []


def test_impossible_year_asks_which_one_without_calling_the_model() -> None:
    llm = FakeLLM()
    service = AnswerService(llm=llm, retriever=AdobeRetriever())
    result = service.answer(AskRequest(question="adobe nt incme 2918"))
    assert result.reason == "wrong_year"
    assert result.suggestions == [f"adobe net income {y}" for y in (2018, 2022, 2017)]
    assert llm.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "How many of Adobe's 1200 in backlog were cancelled?",
        "How many employees over 2500 at Adobe in 2022?",
        "Was Adobe founded in 1849?",
        "What notes of Adobe are due 2105?",
    ],
)
def test_other_four_digit_numbers_are_not_taken_for_a_wrong_year(question: str) -> None:
    service = AnswerService(llm=FakeLLM(), retriever=AdobeRetriever())
    assert service.answer(AskRequest(question=question)).reason == "no_sources"


@pytest.mark.parametrize(
    ("question", "when", "message"),
    [
        ("adob 2025", " in fiscal 2025", " in fiscal 2025"),  # misspelt
        ("ok adobe 2025", " in fiscal 2025", " in fiscal 2025"),
        ("What about Adobe?", " in fiscal 2022", ""),  # no year: the latest report held
        ("adobe annual report FY2017", " in fiscal 2017", " in fiscal 2017"),
        ("adobe 2015 to 2017", " from 2015 to 2017", " from 2015 to 2017"),
    ],
)
def test_a_company_alone_asks_what_to_look_up(question: str, when: str, message: str) -> None:
    llm = FakeLLM()
    result = AnswerService(llm=llm, retriever=AdobeRetriever()).answer(
        AskRequest(question=question)
    )
    assert result.reason == "no_item" and result.verification is None
    assert result.answer == f"What would you like to know about Adobe Inc.{message}?"
    assert result.suggestions[0] == f"What was Adobe Inc.'s total revenue{when}?"
    assert len(result.suggestions) == 3 and llm.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "What does Adobe do?",
        "How did Adobe do in 2022?",
        "Who runs Adobe?",
        "Adobe employees 2022",
        "Adobe risks",
        "Is Adobe profitable?",
        "Adobe 2025 \u6536\u5165",  # "revenue" in Chinese
        "How to adobe 2022?",
        "2022",
    ],
)
def test_a_question_about_a_company_is_not_asked_back(question: str) -> None:
    service = AnswerService(llm=FakeLLM(), retriever=AdobeRetriever())
    assert service.answer(AskRequest(question=question)).reason == "no_sources"


def test_a_question_typed_on_a_phone_is_read_like_any_other() -> None:
    assert AskRequest(question="Adobe\u2019s revenue").question == "Adobe's revenue"


def test_hallucinated_number_is_replaced_by_refusal() -> None:
    llm = FakeLLM(reply="Net sales were $999 million. [Source 1]")
    out = ask(AnswerService(llm=llm), "What were total net sales?")
    assert out["refused"] is True
    assert out["reason"] == "ungrounded_numbers"
    assert out["answer"] == REFUSAL
    assert out["citations"] == []


def test_eval_mode_keeps_raw_answer_but_reports_reason() -> None:
    llm = FakeLLM(reply="Net sales were $999 million. [Source 1]")
    service = AnswerService(llm=llm, enforce_output_checks=False)
    out = ask(service, "What were total net sales?")
    assert out["answer"] == "Net sales were $999 million. [Source 1]"
    assert out["reason"] == "ungrounded_numbers"


def test_retriever_passages_are_used() -> None:
    class StubRetriever:
        def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
            return [Passage(text="Revenue was $5 billion in fiscal 2024.", source="X 10-K 2024")]

    def reply(messages: Sequence[Message]) -> str:
        assert "Revenue was $5 billion" in messages[-1]["content"]
        return "Revenue was $5 billion. [Source 1]"

    service = AnswerService(llm=FakeLLM(reply=reply), retriever=StubRetriever())
    out = ask(service, "What was revenue in fiscal 2024?", context=None)
    citations = out["citations"]
    assert isinstance(citations, list) and citations[0]["source"] == "X 10-K 2024"


def test_split_context_on_blank_lines_and_caps_count() -> None:
    assert [p.text for p in split_context("a\n\n\nb\r\n\r\nc")] == ["a", "b", "c"]
    many = "\n\n".join(str(i) for i in range(10))
    parts = split_context(many, max_passages=3)
    assert len(parts) == 3 and parts[-1].text == "2\n3\n4\n5\n6\n7\n8\n9"


def test_uncited_figures_are_attributed_to_the_source_that_holds_them() -> None:
    llm = FakeLLM(reply="The company had about 161,000 employees in 2023.")
    out = ask(AnswerService(llm=llm), "How many employees did the company have?")
    assert out["refused"] is False
    assert str(out["answer"]).endswith("[Source 2]")


def test_attribution_never_rescues_an_invented_figure() -> None:
    llm = FakeLLM(reply="The company had about 250,000 employees.")
    out = ask(AnswerService(llm=llm), "How many employees did the company have?")
    assert out["refused"] is True and out["reason"] == "missing_citation"


# ---- show your work: the calculator computes, the guardrails check the inputs

TWO_YEARS = (
    "Total net sales were $391,035 million in 2024.\n\n"
    "Total net sales were $383,285 million in 2023."
)

SHOW_WORK = """Inputs:
A = $391,035 million [Source 1]
B = $383,285 million [Source 2]
Formula: (A - B) / B * 100
Answer: 2.5% [Source 1, Source 2]"""


def test_show_work_prompt_is_sent_when_configured() -> None:
    llm = FakeLLM()
    ask(AnswerService(llm=llm, answer_format="show_work"), "What were total net sales?")
    assert "Formula:" in llm.calls[0][0]["content"]


@pytest.mark.parametrize(
    "question, answer_format, prompt",
    [
        ("Why did total net sales grow?", "show_work", "in_words"),
        ("How does the company sell its products?", "show_work", "in_words"),
        ("What were total net sales?", "show_work", "show_work"),
        ("Why did total net sales grow?", "plain", "plain"),
    ],
)
def test_a_question_for_words_gets_the_prompt_for_text(
    question: str, answer_format: AnswerFormat, prompt: str
) -> None:
    llm = FakeLLM()
    ask(AnswerService(llm=llm, answer_format=answer_format), question)
    assert llm.calls[0][0]["content"] == SYSTEM_PROMPTS[prompt]


def test_an_explanation_with_two_sources_in_one_bracket_is_shown() -> None:
    reply = "Net sales grew because of higher demand for services [Source 1, Source 2]."
    service = AnswerService(llm=FakeLLM(reply=reply), answer_format="show_work")
    out = ask(service, "Why did net sales grow?", context=TWO_YEARS)
    assert out["refused"] is False
    assert [c["tag"] for c in out["citations"]] == ["Source 1", "Source 2"]  # type: ignore[attr-defined]


def test_a_figure_that_no_source_holds_is_blocked_in_an_explanation_too() -> None:
    reply = "Net sales grew because demand for services rose 37.5% [Source 1]."
    service = AnswerService(llm=FakeLLM(reply=reply), answer_format="show_work")
    out = ask(service, "Why did net sales grow?", context=TWO_YEARS)
    assert out["refused"] is True and out["reason"] == "ungrounded_numbers"


def test_calculator_replaces_the_models_arithmetic() -> None:
    service = AnswerService(llm=FakeLLM(reply=SHOW_WORK), answer_format="show_work")
    out = ask(service, "By what percent did net sales grow?", context=TWO_YEARS)
    assert out["refused"] is False
    assert isinstance(out["answer"], str)
    assert out["answer"].endswith("Answer: 2.0% [Source 1, Source 2]")
    calc = out["calculation"]
    assert isinstance(calc, dict)
    assert calc["result"] == "2.0%" and calc["model_was_right"] is False
    citations = out["citations"]
    assert isinstance(citations, list)
    assert [c["tag"] for c in citations] == ["Source 1", "Source 2"]


def test_input_missing_from_its_cited_source_is_blocked() -> None:
    reply = SHOW_WORK.replace("B = $383,285 million [Source 2]", "B = $380,000 million [Source 2]")
    service = AnswerService(llm=FakeLLM(reply=reply), answer_format="show_work")
    out = ask(service, "By what percent did net sales grow?", context=TWO_YEARS)
    assert out["refused"] is True and out["reason"] == "ungrounded_inputs"
    assert out["answer"] == REFUSAL


def test_unparseable_formula_is_blocked() -> None:
    reply = SHOW_WORK.replace("(A - B) / B * 100", "growth of A over B")
    service = AnswerService(llm=FakeLLM(reply=reply), answer_format="show_work")
    out = ask(service, "By what percent did net sales grow?", context=TWO_YEARS)
    assert out["reason"] == "bad_calculation"


def test_plain_lookup_still_uses_the_normal_checks_in_show_work_mode() -> None:
    service = AnswerService(llm=FakeLLM(), answer_format="show_work")
    out = ask(service, "What were total net sales in 2023?")
    assert out["refused"] is False and out["calculation"] is None


def test_repeated_question_is_answered_from_the_cache() -> None:
    llm = FakeLLM()
    service = AnswerService(llm=llm, cache_size=2)
    first = service.answer(AskRequest(question="What were total net sales in 2023?", context=CTX))
    again = service.answer(AskRequest(question="  what were TOTAL net sales in 2023 ", context=CTX))
    assert len(llm.calls) == 1
    assert again.cached is True and first.cached is False
    assert again.answer == first.answer and again.citations == first.citations
    assert again.request_id != first.request_id


def test_cache_is_bounded_and_off_by_default() -> None:
    llm = FakeLLM()
    service = AnswerService(llm=llm, cache_size=1)
    for q in (
        "What were net sales in 2023?",
        "How many employees?",
        "What were net sales in 2023?",
    ):
        service.answer(AskRequest(question=q, context=CTX))
    assert len(llm.calls) == 3  # the first answer was evicted by the second

    llm = FakeLLM()
    plain = AnswerService(llm=llm)
    for _ in range(2):
        plain.answer(AskRequest(question="What were net sales in 2023?", context=CTX))
    assert len(llm.calls) == 2


def test_refusals_before_the_model_are_not_cached_and_report_no_steps() -> None:
    steps: list[str] = []
    service = AnswerService(llm=FakeLLM(), cache_size=4)
    out = service.answer(
        AskRequest(question="Should I buy Apple stock?", context=CTX),
        on_step=lambda key, text: steps.append(key),
    )
    assert out.refused and steps == []
    assert len(service._cache) == 0


def test_steps_are_reported_in_order() -> None:
    steps: list[tuple[str, str]] = []
    AnswerService(llm=FakeLLM()).answer(
        AskRequest(question="What were total net sales in 2023?", context=CTX),
        on_step=lambda key, text: steps.append((key, text)),
    )
    assert [k for k, _ in steps] == ["search", "generate", "verify"]
    assert steps[1][1] == "Writing the answer"


def test_spelling_is_corrected_and_reported() -> None:
    llm = FakeLLM()
    result = AnswerService(llm=llm).answer(
        AskRequest(question="What were total net sles in 2023?", context=CTX)
    )
    assert result.interpreted == "What were total net sales in 2023?"


def test_the_model_is_asked_for_the_weighted_average_of_shares() -> None:
    llm = FakeLLM()
    result = AnswerService(llm=llm).answer(
        AskRequest(question="What were average diluted shares in 2023?", context=CTX)
    )
    assert result.interpreted == "What were weighted average diluted shares outstanding in 2023?"
    assert "weighted average diluted shares outstanding in 2023" in str(llm.calls[0])


def test_a_comparison_of_companies_is_offered_one_by_one_without_the_model() -> None:
    llm = FakeLLM(reply="should not be asked")
    index = SimpleNamespace(companies={"AAPL": "Apple Inc.", "BA": "BOEING CO"}, chunks=[])
    service = AnswerService(llm, retriever=SimpleNamespace(index=index))
    result = service.answer(AskRequest(question="Compare Boeing and Apple revenue in 2022"))
    assert result.refused and result.reason == "several_companies" and not llm.calls
    assert result.suggestions == [
        "What was Boeing Co's revenue in fiscal 2022?",
        "What was Apple Inc.'s revenue in fiscal 2022?",
    ]


def test_ambiguous_margin_asks_which_one_without_calling_the_model() -> None:
    llm = FakeLLM()
    result = AnswerService(llm=llm).answer(
        AskRequest(question="What is apples Marin % in 2023?", context=CTX)
    )
    assert result.refused and result.reason == "ambiguous"
    assert result.interpreted == "What is apples margin % in 2023?"
    assert result.suggestions[0] == "What is apples gross margin % in 2023?"
    assert llm.calls == []


def test_display_name_puts_edgar_names_in_normal_case() -> None:
    from finsight.service import display_name

    assert (
        display_name("AMERICAN WATER WORKS COMPANY, INC.") == "American Water Works Company, Inc."
    )
    assert display_name("CVS HEALTH CORP") == "CVS Health Corp"
    assert display_name("3M CO") == "3M Co"
    assert display_name("O REILLY AUTOMOTIVE INC") == "O'Reilly Automotive Inc"
    assert display_name("O I GLASS INC") == "O I Glass Inc"
    assert display_name("MICROSOFT CORP /WA/") == "Microsoft Corp"
    assert display_name("Walmart Inc.") == "Walmart Inc."


def test_an_answer_for_another_year_than_asked_is_withheld() -> None:
    context = "Total revenue | 2022: 13,127 | 2021: 9,680 (in millions)"
    llm = FakeLLM(
        "Total revenue, 2022: $13,127 million [Source 1]\n"
        "Total revenue, 2021: $9,680 million [Source 1]"
    )
    asked = AskRequest(question="What was total revenue in 2001 and 2022?", context=context)
    result = AnswerService(llm).answer(asked)
    assert (result.refused, result.reason) == (True, "other_year")
    assert result.verification == "withheld"
    assert "no figure for 2001" in result.answer and "9,680" not in result.answer
    right = AskRequest(question="What was total revenue in 2021 and 2022?", context=context)
    assert not AnswerService(llm).answer(right).refused


def test_an_answer_names_the_years_it_leaves_out() -> None:
    context = "Casino revenue | 2022: 5,734 | 2021: 5,362 (in millions)"
    llm = FakeLLM(
        "Casino revenue, 2022: $5,734 million [Source 1]\n"
        "Casino revenue, 2021: $5,362 million [Source 1]"
    )
    asked = AskRequest(question="Casino revenue from 2019 to 2022?", context=context)
    result = AnswerService(llm).answer(asked)
    assert not result.refused
    assert result.answer.endswith("I found no figure for 2019 and 2020 in the reports I read.")
    covered = AskRequest(question="Casino revenue in 2021 and 2022?", context=context)
    assert "no figure" not in AnswerService(llm).answer(covered).answer


def test_a_cited_passage_is_shown_whole_so_that_the_figure_can_be_checked() -> None:
    passage = "Capital expenditures rose. " * 60 + "\nTransportation | 297 | 260"
    [cited] = _citations("Transportation, 2025: $297 million [Source 1]", [Passage(passage, "X")])
    assert cited.text == passage


@pytest.mark.parametrize("before", [0, 3_000, 9_000])
def test_a_very_long_text_is_cut_around_the_figure(before: int) -> None:
    text = "a" * before + " in 2025: $1,297.5 million " + "b" * (9_000 - before)
    [cited] = _citations("Sales, 2025: $1,297.5 million [Source 1]", [Passage(text, "pasted")])
    assert "$1,297.5 million" in cited.text and len(cited.text) <= 4_006


@pytest.mark.parametrize("answer", ["Risks are high [Source 1]", "Sales: $5 million [Source 1]"])
def test_without_a_figure_to_find_the_beginning_is_shown(answer: str) -> None:
    [cited] = _citations(answer, [Passage("word " * 2_000, "pasted")])
    assert cited.text.startswith("word word") and cited.text.endswith("...")


DEBT = (
    "(dollars in millions)\nAt December 31, | 2021 | 2020\nTotal debt | 150,868 | 129,062\n"
    "2025 | 6,903"
)


def verizon(text: str) -> Chunk:
    return Chunk("v", "VZ", "VERIZON COMMUNICATIONS INC", 2021, "Item 8", text)


class VerizonRetriever:
    """Reports for fiscal 2018, 2021 and 2022, and one passage of the 2021 report."""

    def __init__(self, text: str = DEBT) -> None:
        self.text = text
        self.index = SimpleNamespace(
            companies={"VZ": "VERIZON COMMUNICATIONS INC"},
            catalog=lambda: {"VZ": ("VERIZON COMMUNICATIONS INC", {2018, 2021, 2022})},
            report=lambda ticker, year: [verizon(self.text)],
        )

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
        return [Passage(self.text, "VZ 10-K FY2021, Item 8", 0.8)]


@pytest.mark.parametrize(
    ("question", "year", "choice"),
    [
        ("What was Verizon's total debt in 2023?", 2023, "What was Verizon's total debt in 2022?"),
        ("verizon total debt FY24", 2024, "verizon total debt 2022"),
        ("What are Verizon's main risks in 2024?", 2024, "What are Verizon's main risks in 2022?"),
        # Years before the oldest report and its three years, and in a gap between reports.
        ("Verizon total debt in 2012", 2012, "Verizon total debt in 2018"),
    ],
)
def test_a_missing_report_is_named_without_calling_the_model(
    question: str, year: int, choice: str
) -> None:
    llm = FakeLLM(reply="Total debt, 2023: $150,868 million [Source 1]")
    service = AnswerService(llm=llm, retriever=VerizonRetriever())
    for _ in range(2):  # not stored: the report can be added in between
        result = service.answer(AskRequest(question=question))
        assert (result.refused, result.reason, result.cached) == (True, "no_report", False)
    assert llm.calls == []
    assert f"Verizon Communications Inc for fiscal {year}" in result.answer
    assert "2018, 2021 and 2022" in result.answer and "150,868" not in result.answer
    assert result.missing_report is not None
    assert (result.missing_report.ticker, result.missing_report.fiscal_year) == ("VZ", year)
    assert result.suggestions == [choice]


@pytest.mark.parametrize(
    ("question", "text"),
    [
        ("What was Verizon's total debt in 2021?", DEBT),
        ("What was Verizon's total debt in 2020?", DEBT),  # in the report of the year after
        ("What was Verizon's total debt in 2016?", DEBT),  # in the 2018 report
        ("What was Verizon's total debt?", DEBT),
        ("How much of Verizon's debt is due in 2025?", DEBT),
        ("Verizon's debt in 2013", "Debt was $93,591 million in 2013."),  # a look back
        ("Verizon stores in 2023", "Stores at January 28, 2023 | 1,355"),  # its own name: 2022
        ("What was Verizon's total debt in 2060?", DEBT),  # no report to add
    ],
)
def test_a_report_is_missing_only_when_the_question_needs_it(question: str, text: str) -> None:
    llm = FakeLLM(reply="Insufficient verified data in the provided sources.")
    service = AnswerService(llm=llm, retriever=VerizonRetriever(text))
    assert service.answer(AskRequest(question=question)).reason == "model_refused"
    assert len(llm.calls) == 1


def mentions(whole: list[str], passage: str = DEBT) -> VerizonRetriever:
    retriever = VerizonRetriever(passage)
    retriever.index.report = lambda ticker, year: [
        verizon(text) for text in whole if (ticker, year) == ("VZ", 2021)
    ]
    return retriever


@pytest.mark.parametrize(
    ("question", "filters"),
    [
        ("What was Verizon's revenue on Mars in 2021?", None),
        ("Revenue on Mars?", Filters(ticker="vz", year=2021)),
    ],
)
def test_a_name_that_is_not_in_the_report_needs_no_model(
    question: str, filters: Filters | None
) -> None:
    llm = FakeLLM(reply="Total debt, 2021: $150,868 million [Source 1]")
    service = AnswerService(llm=llm, retriever=mentions([DEBT, "Wireless revenue"]), cache_size=8)
    for _ in range(2):
        result = service.answer(AskRequest(question=question, filters=filters))
        assert (result.refused, result.reason, result.cached) == (True, "not_mentioned", False)
    assert llm.calls == []
    assert 'I did not find "Mars" in the annual report' in result.answer


def test_a_name_elsewhere_in_the_report_is_not_called_absent() -> None:
    llm = FakeLLM()
    service = AnswerService(llm=llm, retriever=mentions([DEBT, "Our stores on Mars"]))
    result = service.answer(AskRequest(question="Verizon stores on Mars in 2021"))
    assert result.reason == "not_mentioned" and llm.calls == []
    assert 'no passage about "Mars"' in result.answer and "did not find" not in result.answer


@pytest.mark.parametrize(
    ("question", "passage", "context"),
    [
        ("What was Verizon's revenue on Mars in 2021?", "Revenue on Mars: 5", None),
        ("What was Verizon Communications Inc's debt in 2021?", DEBT, None),  # its own name
        ("What was Oracle's debt in 2021?", DEBT, DEBT),  # pasted text often has no name
    ],
)
def test_a_name_does_not_stop_a_question_that_can_be_answered(
    question: str, passage: str, context: str | None
) -> None:
    llm = FakeLLM(reply="Insufficient verified data in the provided sources.")
    service = AnswerService(llm=llm, retriever=mentions([], passage))
    assert service.answer(AskRequest(question=question, context=context)).reason == "model_refused"
    assert len(llm.calls) == 1


TOWERS = (
    "Consolidated Statements of Cash Flows\n"
    "At December 31, | 2021 | 2020\nTower removal cost | (466) | (420)"
)


@pytest.mark.parametrize(
    ("written", "shown", "note"),
    [
        # The same figure: the model's words and unit.
        ("Tower removal cost, 2021: -$466 million [Source 1]", "-$466 million", False),
        # Its sign is lost, it is of another year, or there is no answer: the table's own.
        ("Tower removal cost, 2021: $466 million [Source 1]", "2021: -466 [Source 1]", True),
        ("Tower removal cost, 2021: ($420) million [Source 1]", "2021: -466 [Source 1]", True),
        ("Insufficient verified data in the provided sources.", "2021: -466 [Source 1]", True),
    ],
)
def test_where_the_table_names_no_unit_the_model_is_asked_and_compared(
    written: str, shown: str, note: bool
) -> None:
    llm = FakeLLM(reply=written)
    service = AnswerService(llm=llm, retriever=VerizonRetriever(TOWERS))
    result = service.answer(AskRequest(question="Verizon's tower removal cost in 2021"))
    assert not result.refused and shown in result.answer and "420" not in result.answer
    assert (NO_UNIT in result.answer) is note and len(llm.calls) == 1


def test_the_table_reader_can_be_switched_off_and_leaves_pasted_text_alone() -> None:
    table = TOWERS.replace("At December", "(in millions)\nAt December")
    question = "Verizon's tower removal cost in 2021"
    llm = FakeLLM(reply="Tower removal cost, 2021: -$466 million [Source 1]")
    read = AnswerService(llm=llm, retriever=VerizonRetriever(table))
    assert "-466 million" in read.answer(AskRequest(question=question)).answer.replace("$", "")
    assert llm.calls == []
    off = AnswerService(llm=llm, retriever=VerizonRetriever(table), table_reader=False)
    off.answer(AskRequest(question=question))
    read.answer(AskRequest(question=question, context=table))
    assert len(llm.calls) == 2


@pytest.mark.parametrize(
    ("filed", "verified", "calls"),
    [
        (SecCheck(verified=True), True, 0),
        (SecCheck(), False, 1),  # the SEC has nothing to compare with
        (SecCheck(message="The company filed another figure."), False, 1),
    ],
)
def test_a_standard_item_is_read_only_when_the_sec_has_the_same_figure(
    filed: SecCheck, verified: bool, calls: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AnswerService, "_can_ask_sec", lambda *_: True)
    monkeypatch.setattr(AnswerService, "_cross_check", lambda *_: filed)
    monkeypatch.setattr(AnswerService, "_from_sec_data", lambda *_: None)
    llm = FakeLLM(reply="Net income, 2021: $22,065 million [Source 1]")
    table = (
        "Consolidated Statements of Income\n(in millions)\n"
        "Years | 2021 | 2020\nNet income | 22,065 | 17,801"
    )
    service = AnswerService(llm=llm, retriever=VerizonRetriever(table))
    result = service.answer(AskRequest(question="Verizon's net income in 2021"))
    assert len(llm.calls) == calls and (result.verification == "sec_verified") is verified


def test_a_question_that_waits_for_the_model_says_so_and_does_not_count_the_wait() -> None:
    llm = FakeLLM(reply="Total debt, 2021: $150,868 million [Source 1]")
    service = AnswerService(llm=llm, retriever=VerizonRetriever(), cache_size=8)
    request = AskRequest(question="What was Verizon's total debt in 2021?")
    first, second = service.start(request), service.start(request)
    assert first.before_model() is None and second.before_model() is None
    assert llm.calls == []
    time.sleep(0.3)
    answer = first.with_model()
    assert "150,868" in answer.answer and answer.latency_ms < 300
    # The same question was answered while the second one waited.
    assert second.with_model().cached and len(llm.calls) == 1


def test_the_year_of_a_filter_names_the_missing_report_too() -> None:
    service = AnswerService(llm=FakeLLM(), retriever=VerizonRetriever())
    request = AskRequest(question="Total debt?", filters=Filters(ticker="vz", year=2024))
    result = service.answer(request)
    assert result.reason == "no_report" and result.suggestions == []


def test_an_old_figure_is_not_shown_for_a_later_year() -> None:
    llm = FakeLLM(reply="Total debt, 2025: $150,868 million [Source 1]")
    service = AnswerService(llm=llm, retriever=VerizonRetriever())
    result = service.answer(AskRequest(question="Verizon total debt expected in 2025"))
    assert (result.refused, result.reason) == (True, "wrong_cell")
    assert "older report" in result.answer and "150,868" not in result.answer
