"""The answer pipeline, independent of HTTP: guard -> sources -> model -> guard.

Both the API and the evaluation harness call `answer()`, so what is measured
is exactly what is served.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, cast

from finsight.checks import calculator
from finsight.checks.guardrails import (
    PASS,
    Reason,
    Verdict,
    attribute_citation,
    check_input,
    check_output,
    cite_one_by_one,
    cite_where_printed,
    cited_sources,
)
from finsight.checks.mentions import names_in, not_mentioned
from finsight.checks.tables import Claim, Fault, misplaced
from finsight.checks.units import NO_UNIT, as_printed, in_asked_unit, in_printed_scale, with_unit
from finsight.llm import LLM, DecodingParams
from finsight.ops.tracing import Tracer
from finsight.prompts import AnswerFormat, build_messages
from finsight.rag.normalize import (
    clarify_margin,
    correct_names,
    correct_spelling,
    name_average_shares,
    name_words,
    suggest_companies,
    suggest_years,
)
from finsight.rag.query import asks_for_words
from finsight.schemas import (
    AskRequest,
    AskResponse,
    CalculationInfo,
    Citation,
    CompanyChoice,
    Filters,
    ReportName,
    TracePassage,
    Verification,
)

if TYPE_CHECKING:
    from finsight.rag.directory import ListedCompanies
    from finsight.rag.table_cell import Cell
    from finsight.sec.asked import Asked
    from finsight.sec.documents import Documents
    from finsight.sec.explanation_check import ExplanationCheck, Said
    from finsight.sec.formulas import Query
    from finsight.sec.parts import PartsLookup
    from finsight.sec.ratios import Line
    from finsight.sec.series import SeriesLookup

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Passage:
    text: str
    source: str
    score: float | None = None  # cosine similarity to the question, when searched


class Retriever(Protocol):
    """v2 plugs a real 10-K retriever in here."""

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]: ...


class NoRetriever:
    """v1: no library yet, answers come only from pasted context."""

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
        return []


def split_context(context: str, max_passages: int = 6) -> list[Passage]:
    """Pasted text -> passages on blank lines, so the model can cite parts of it."""
    chunks = [c.strip() for c in context.replace("\r\n", "\n").split("\n\n") if c.strip()]
    if len(chunks) > max_passages:  # keep the count small; merge the tail
        chunks = [*chunks[: max_passages - 1], "\n".join(chunks[max_passages - 1 :])]
    return [Passage(text=c, source="pasted context") for c in chunks]


class Answering:
    """One question on its way to an answer, in two parts, so that only a question that needs
    the model has to wait for it."""

    def __init__(self, work: Generator[None, None, AskResponse]) -> None:
        self._work = work

    def before_model(self) -> AskResponse | None:
        """The answer when it needs no model, else None: call with_model() next."""
        return self._go_on()

    def with_model(self) -> AskResponse:
        answer = self._go_on()
        assert answer is not None  # the work pauses once only
        return answer

    def _go_on(self) -> AskResponse | None:
        try:
            next(self._work)
        except StopIteration as done:
            return cast(AskResponse, done.value)
        return None


@dataclass
class AnswerService:
    llm: LLM
    params: DecodingParams = field(default_factory=DecodingParams)
    retriever: Retriever = field(default_factory=NoRetriever)
    enforce_output_checks: bool = True
    answer_format: AnswerFormat = "plain"
    # Answers kept for repeated questions (0 = off). Only answers that went
    # through the model are kept; the model, prompt and decoding are fixed for
    # the life of the service, so a repeat would produce the same text.
    cache_size: int = 0
    # Multi-year questions answered from SEC XBRL data (None = off; they are declined).
    series: SeriesLookup | None = None
    parts: PartsLookup | None = None  # figures of segments, products and regions
    listed: ListedCompanies | None = None  # to suggest a company that the library lacks
    documents: Documents | None = None  # the addresses of the reports, for links
    # Check each standard figure of an answer against the company's SEC XBRL
    # data before it is shown (finsight.sec.xbrl_check). Needs `series` for SEC access.
    xbrl_check: bool = False
    # Answer range questions from `series` (off in evaluation runs that use
    # `series` only for the cross-check, so the two effects are measured apart).
    series_answers: bool = True
    # Read a figure from its table by code where the row and year are certain (rag.table_cell).
    table_reader: bool = True
    _cache: OrderedDict[tuple[str, str, str], AskResponse] = field(
        default_factory=OrderedDict, init=False, repr=False
    )
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def _normalized(self, req: AskRequest) -> tuple[AskRequest, str | None]:
        """The request with misspelt finance terms corrected and what a follow-up leaves out
        added, and the question it became (None if nothing changed). Company names are left
        alone."""
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        keep = name_words([*companies, *companies.values()])
        names: list[str] = []
        if companies:
            from finsight.rag.retriever import name_variants  # rag imports this module

            names = [v for t, c in companies.items() for v in name_variants(t, c) if " " not in v]
        question = correct_names(req.question, self._full_names())
        question, _ = correct_spelling(question, keep, names)
        if req.previous and companies and not req.context and not req.filters:
            from finsight.rag.followup import complete

            question = complete(question, req.previous, self._shown_names()) or question
        question = name_average_shares(question)
        changed = question != req.question
        req = req.model_copy(update={"question": question, "previous": None})
        return req, question if changed else None

    def _full_names(self) -> list[tuple[str, str]]:
        """(ticker, name without "Inc.") of the companies of the library."""
        from finsight.rag.retriever import short_name  # rag imports this module

        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        return [(ticker, short_name(name)) for ticker, name in companies.items()]

    def _similar_companies(self, req: AskRequest) -> list[str]:
        """For a question that names no listed company: the same question with each listed
        name that looks like one of its words ("oeing" -> "Boeing")."""
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        from finsight.rag.retriever import SHORT_WORDS, detect_tickers, name_variants

        if (req.filters and req.filters.ticker) or detect_tickers(req.question, companies):
            return []  # the company is known; its filing does not hold the answer
        names = [[v.title() for v in name_variants(t, c)] for t, c in companies.items()]
        return suggest_companies(req.question, names, SHORT_WORDS)

    def _companies_meant(self, req: AskRequest) -> tuple[list[str], list[CompanyChoice]]:
        """For a question without a company of the library: the question with the name of one
        that is probably meant, and the listed companies whose report could be added."""
        similar = self._similar_companies(req)
        from finsight.rag.directory import question_about  # rag imports this module
        from finsight.rag.retriever import detect_tickers, detect_year

        held = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        ticker = req.filters.ticker if req.filters else None
        directory = None
        if ticker not in held and (ticker or not detect_tickers(req.question, held)):
            directory = self.listed.directory() if self.listed else None
        if directory is None:
            return similar, []
        year = (req.filters.year if req.filters else None) or detect_year(req.question)
        if year is not None and not 2001 <= year <= datetime.now(UTC).year:
            year = None
        if ticker:
            named = directory.by_ticker(ticker)
            if named is None:
                return [], []
            return [], [_choice(named.ticker, named.name, year, req.question)]
        found = directory.find(req.question)
        if similar and not any(f.sure for f in found):
            return similar, []
        questions, others = [], []
        for f in found:
            name = display_name(f.company.name)
            holder = next((t for t in f.company.tickers if t in held), None)
            if holder is not None:
                questions.append(question_about(req.question, f, display_name(held[holder])))
            else:
                about = question_about(req.question, f, name)
                others.append(_choice(f.company.ticker, name, year, about))
        return (questions or ([] if others else similar)), others

    def _possible_years(self, req: AskRequest) -> list[str]:
        """For a question about one listed company and a year that cannot be meant ("2918"):
        the same question with years that can be answered. Only for a standard item, such as
        net income: elsewhere the number can be an amount, or a year that is meant."""
        if req.context or (req.filters and req.filters.year):
            return []
        latest = datetime.now(UTC).year
        if not suggest_years(req.question, (), latest):
            return []
        from finsight.rag.retriever import detect_tickers  # rag imports this module
        from finsight.sec.asked import asked_item

        reports = {str(c["ticker"]): c["fiscal_years"] for c in library_contents(self.retriever)}
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        tickers = detect_tickers(req.question, companies)
        if len(tickers) != 1:
            return []
        held = reports.get(tickers[0])
        years = suggest_years(req.question, held if isinstance(held, list) else (), latest)
        return years if asked_item(years[0], tickers[0], companies) else []

    def _shown_names(self) -> dict[str, str]:
        """Ticker -> company name as it is shown, for the companies of the library."""
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        return {ticker: display_name(name) for ticker, name in companies.items()}

    def _without_company(self, req: AskRequest) -> str:
        """The question without the name of the one company it is about, else nothing."""
        from finsight.rag.retriever import detect_tickers, without_names  # rag imports this module

        if req.context:
            return ""
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        named = req.filters.ticker if req.filters else None
        tickers = [named.upper()] if named else detect_tickers(req.question, companies)
        if len(tickers) != 1 or tickers[0] not in companies:
            return ""
        return without_names(req.question, tickers, companies)

    def _several_companies(self, req: AskRequest) -> list[str] | None:
        """For a question that compares companies: the question for each of them."""
        if req.context or (req.filters and req.filters.ticker):
            return None
        from finsight.rag.companies import one_at_a_time  # rag imports this module

        return one_at_a_time(req.question, self._shown_names())

    def _growth_rates(self, req: AskRequest) -> list[str]:
        """For the growth of an item over several years: a question for each meaning. Only
        when the answer can come from SEC data."""
        if req.context or not (self.series and self.series_answers):
            return []
        from finsight.sec.formulas import growth_choices

        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        if company is None:
            return []
        from finsight.sec.judgments import judge
        from finsight.sec.years import since

        ticker, name = company
        question, start = req.question, since(req.question)
        if start is not None:
            if judge(question, ticker, {ticker: name}, start + 1):
                return []  # "growth since 2018" is the one up to the last year filed
            try:
                question = self.series.up_to_last_filed(question, ticker)
            except Exception as e:  # SEC unreachable: the report is read instead
                log.warning("the last year filed is not known: %s", e)
        return growth_choices(question, ticker, {ticker: display_name(name)})

    def _nothing_asked(self, req: AskRequest) -> tuple[str, list[str]] | None:
        """For a question that names one listed company and nothing to look up ("ok adobe
        2025"): a question back, and questions to choose from."""
        if req.context:
            return None
        from finsight.rag.retriever import detect_tickers  # rag imports this module
        from finsight.sec.asked import asks_nothing
        from finsight.sec.years import years_in

        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        tickers = detect_tickers(req.question, companies)
        if len(tickers) != 1 or not asks_nothing(req.question, tickers[0], companies):
            return None
        listed = next(c for c in library_contents(self.retriever) if c["ticker"] == tickers[0])
        held = listed["fiscal_years"]
        asked = sorted(years_in(req.question))
        years = asked or ([max(held)] if isinstance(held, list) and held else [])
        when = f" in fiscal {years[0]}" if len(years) == 1 else ""
        if len(years) > 1:
            when = f" from {years[0]} to {years[-1]}"
        name = listed["company"]
        return (
            f"What would you like to know about {name}{when if asked else ''}?",
            [
                f"What was {name}'s {item}{when}?"
                for item in ("total revenue", "net income", "operating margin")
            ],
        )

    def answer(self, req: AskRequest, on_step: StepCallback | None = None) -> AskResponse:
        """Answer one question in one go."""
        answering = self.start(req, on_step)
        return answering.before_model() or answering.with_model()

    def start(self, req: AskRequest, on_step: StepCallback | None = None) -> Answering:
        """The same in two parts. Nothing runs before the first part is asked for."""
        return Answering(self._completed(req, on_step))

    def _completed(
        self, req: AskRequest, on_step: StepCallback | None
    ) -> Generator[None, None, AskResponse]:
        """Answer one question (see _answer), after correcting its spelling and completing it."""
        from finsight.rag.followup import carried  # rag imports this module

        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        previous = req.previous
        req, interpreted = self._normalized(req)
        keep = None if req.context else carried(req.question, previous, companies)
        about = self._companies_asked(req)
        for ticker in about:
            if self.documents:
                self.documents.prepare(ticker)
        result = yield from self._answer(req, on_step)
        # Also for a stored answer: when it was written the link may not have been known.
        if self.documents and not req.context:
            result = self.documents.link(result, about)
        return result.model_copy(update={"interpreted": interpreted, "carried": keep})

    def _companies_asked(self, req: AskRequest) -> list[str]:
        """The company whose reports an answer from SEC data links to."""
        if self.documents is None or self.series is None or req.context:
            return []
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        return [company[0]] if company else []

    def _answer(
        self, req: AskRequest, on_step: StepCallback | None
    ) -> Generator[None, None, AskResponse]:
        """Answer one question. Yields once, before the model is used, and not at all when the
        answer needs no model. `on_step(key, text)` reports each stage as it
        starts, so a client can show progress during the ~20 s CPU answer.
        The response carries a trace of every stage (finsight.ops.tracing)."""
        start = time.perf_counter()
        request_id = uuid.uuid4().hex[:12]
        tracer = Tracer(req.question)

        def step(key: str, text: str) -> None:
            if on_step is not None:
                on_step(key, text)

        def respond(
            text: str,
            passages: Sequence[Passage],
            verdict: Verdict,
            calculation: CalculationInfo | None = None,
            verification: Verification | None = None,
            suggestions: Sequence[str] = (),
        ) -> AskResponse:
            cited = set(cited_sources(text)) if verdict.ok else set()
            tracer.passages = [
                TracePassage(source=p.source, similarity=p.score, cited=i in cited)
                for i, p in enumerate(passages, start=1)
            ]
            reason = verdict.reason.value if verdict.reason else None
            return AskResponse(
                answer=text,
                citations=_citations(text, passages) if verdict.ok else [],
                # Not another year's report, and not the visitor's own text.
                passages=(
                    [
                        Citation(tag=f"Source {i}", text=p.text, source=p.source)
                        for i, p in enumerate(passages, start=1)
                    ]
                    if not (verdict.ok or req.context or verdict.reason is Reason.NO_REPORT)
                    else []
                ),
                refused=not verdict.ok,
                reason=reason,
                verification=verification,
                model=self.llm.name,
                request_id=request_id,
                latency_ms=int((time.perf_counter() - start) * 1000),
                calculation=calculation,
                suggestions=list(suggestions),
                trace=tracer.finish(text, not verdict.ok, reason),
            )

        # Cheap checks first (injection, advice) so abusive requests cost nothing.
        with tracer.step("input checks") as t:
            verdict = check_input(req.question, req.context, check_topic=False)
            t.ok = verdict.ok
            t.detail = (
                "Passed: no request for investment advice or for changed instructions"
                if verdict.ok
                else f"Declined: {_reason_words(verdict)}"
            )
        if not verdict.ok:
            return respond(verdict.message, [], verdict)

        each = self._several_companies(req)
        if each is not None:
            with tracer.step("clarify") as t:
                t.ok = False
                t.detail = "The question compares companies; one can be asked about at a time"
            several = Verdict(ok=False, reason=Reason.SEVERAL_COMPANIES)
            text = several.message
            if each:
                text = "I can only answer about one company at a time for now. Please choose one."
            return respond(text, [], several).model_copy(update={"suggestions": each})

        options = clarify_margin(req.question, self._without_company(req))
        if options:
            with tracer.step("clarify") as t:
                t.ok = False
                t.detail = 'Ambiguous: "margin" without gross, operating or net'
            ambiguous = Verdict(ok=False, reason=Reason.AMBIGUOUS)
            return respond(ambiguous.message, [], ambiguous).model_copy(
                update={"suggestions": options}
            )

        years = self._possible_years(req)
        if years:
            with tracer.step("clarify") as t:
                t.ok = False
                t.detail = "No annual report exists for the year in the question"
            wrong_year = Verdict(ok=False, reason=Reason.WRONG_YEAR)
            return respond(wrong_year.message, [], wrong_year).model_copy(
                update={"suggestions": years}
            )

        nothing_asked = self._nothing_asked(req)
        if nothing_asked:
            with tracer.step("clarify") as t:
                t.ok = False
                t.detail = "The question names a company but nothing to look up"
            text, choices = nothing_asked
            return respond(text, [], Verdict(ok=False, reason=Reason.NO_ITEM)).model_copy(
                update={"suggestions": choices}
            )

        rates = self._growth_rates(req)
        if rates:
            with tracer.step("clarify") as t:
                t.ok = False
                t.detail = "Growth over several years: one rate, or one for each year"
            text = (
                "Growth over several years can mean the total growth, the growth in each year, "
                "or the average yearly growth rate (CAGR). Please choose one."
            )
            return respond(text, [], Verdict(ok=False, reason=Reason.AMBIGUOUS)).model_copy(
                update={"suggestions": rates}
            )

        key = _cache_key(req)

        def stored() -> AskResponse | None:
            with self._lock:
                hit = self._cache.get(key) if self.cache_size > 0 else None
                if hit is None:
                    return None
                self._cache.move_to_end(key)
            with tracer.step("stored answer") as t:
                t.detail = "Asked before: the stored answer was returned without the model"
            trace = tracer.finish(hit.answer, hit.refused, hit.reason)
            if hit.trace is not None:
                trace.passages = hit.trace.passages
            return hit.model_copy(
                update={
                    "request_id": request_id,
                    "latency_ms": int((time.perf_counter() - start) * 1000),
                    "cached": True,
                    "trace": trace,
                }
            )

        hit = stored()
        if hit is not None:
            return hit

        if self.series and self.series_answers and not req.context:
            answered = self._judged(req, tracer, step) or self._from_sec_data(req, tracer, step)
            if answered is not None:
                text, update = answered
                return respond(text, [], Verdict(True)).model_copy(
                    update={**update, "verification": "sec_verified"}
                )
            part = self._from_tags(req, tracer, step)
            if part is not None:
                text, update = part
                if "series" in update:
                    return respond(text, [], Verdict(True)).model_copy(
                        update={**update, "verification": "sec_verified"}
                    )
                return respond(text, [], Verdict(False, Reason.AMBIGUOUS)).model_copy(update=update)
            future = self._future_year(req)
            if future is not None:
                text, choice = future
                with tracer.step("clarify") as t:
                    t.ok = False
                    t.detail = "Asks for the result of a year that has not ended"
                not_yet = Verdict(ok=False, reason=Reason.FUTURE_YEAR)
                return respond(text, [], not_yet).model_copy(update={"suggestions": [choice]})
            not_filed = self._not_filed(req, tracer)
            if not_filed is not None:
                text, choice = not_filed
                return respond(text, [], Verdict(ok=False, reason=Reason.NOT_FILED)).model_copy(
                    update={"suggestions": [choice]}
                )

        # Pasted context wins; otherwise search the 10-K library.
        with tracer.step("search", kind="RETRIEVER") as t:
            if req.context:
                step("search", "Reading the pasted text")
                passages = split_context(req.context)
                t.detail = f"Pasted text split into {len(passages)} passages"
            else:
                step("search", "Searching the report")
                passages = self.retriever.retrieve(req.question, req.filters)
                if not passages and (row := self._net_sales_asked(req)):  # in a later report
                    passages = [Passage(row.passage.text, row.passage.source)]
                reports = sorted({p.source.split(",")[0] for p in passages})
                t.detail = (
                    f"{len(passages)} passages from {', '.join(reports)}"
                    if passages
                    else "No passage of a listed company matched the question"
                )
            t.ok = bool(passages)
            t.attributes["input.value"] = req.question
            for i, p in enumerate(passages):
                t.attributes[f"retrieval.documents.{i}.document.id"] = p.source
                t.attributes[f"retrieval.documents.{i}.document.content"] = p.text
                if p.score is not None:
                    t.attributes[f"retrieval.documents.{i}.document.score"] = p.score
        if not passages:
            suggestions, others = ([], []) if req.context else self._companies_meant(req)
            if others:
                with tracer.step("companies") as t:
                    t.ok = False
                    t.detail = "On the SEC's list, but not in the library: " + ", ".join(
                        f"{c.company} ({c.ticker})" for c in others
                    )
                not_held = Verdict(False, Reason.COMPANY_NOT_HELD)
                return respond(_companies_message(others, req), [], not_held).model_copy(
                    update={"companies": others, "suggestions": suggestions}
                )
            no_src = Verdict(False, Reason.NO_SOURCES)
            return respond(no_src.message, [], no_src).model_copy(
                update={"suggestions": suggestions}
            )

        sources = [p.text for p in passages]
        # Topic check against the actual sources (pasted or retrieved).
        with tracer.step("topic check") as t:
            verdict = check_input(req.question, "\n\n".join(sources))
            t.ok = verdict.ok
            t.detail = (
                "Passed: the question is about these passages"
                if verdict.ok
                else f"Declined: {_reason_words(verdict)}"
            )
        if not verdict.ok:
            return respond(verdict.message, [], verdict)

        missing = self._missing_report(req, sources)
        if missing is not None:
            check = self._filed_value(req, tracer) if self._can_ask_sec(req) else SecCheck()
            with tracer.step("reports held") as t:
                t.ok = False
                t.detail = f"No 10-K of {missing.report.ticker} for {missing.report.fiscal_year}"
            result = respond(
                check.message or missing.message, passages, Verdict(False, Reason.NO_REPORT)
            )
            # Not stored: the report can be added at any time.
            return result.model_copy(
                update={
                    "from_sec": check.message is not None,
                    "suggestions": [c for c in [missing.choice] if c != req.question],
                    "missing_report": missing.report,
                }
            )

        unknown = self._not_mentioned(req, passages)
        if unknown is not None:
            with tracer.step("names") as t:
                t.ok = False
                t.detail = unknown
            check = self._filed_value(req, tracer) if self._can_ask_sec(req) else SecCheck()
            nothing = Verdict(False, Reason.NOT_MENTIONED)
            from_sec = check.message is not None
            choices = [] if from_sec else self._next_questions(req, tracer)
            result = respond(check.message or unknown, passages, nothing, suggestions=choices)
            return result.model_copy(update={"from_sec": from_sec})

        read = self._from_table(req, passages, tracer)
        if isinstance(read, SameNameRows):
            several = Verdict(False, Reason.AMBIGUOUS)
            return respond(read.message, passages, several)
        if read is not None:
            passages = read.passages
            sources = [p.text for p in passages]
        if read is not None and read.unit_known:
            written = read.text
        else:
            line = time.perf_counter()
            yield
            waited = time.perf_counter() - line
            start += waited
            tracer.waited(waited)
            hit = stored()  # the same question may have been answered while this one waited
            if hit is not None:
                return hit
            step("generate", "Writing the answer")
            written = self._from_model(req, sources, tracer)
            if read is not None and not read.agrees(written, sources):
                written = read.text
        step("verify", "Checking the answer")
        with tracer.step("answer checks") as t:
            text, out, calculation = _verify(written, sources)
            t.ok = out.ok
            if not out.ok:
                t.detail = f"Failed: {_reason_words(out)}"
            elif calculation is not None:
                t.detail = (
                    f"Each figure found in its cited passage; result recomputed: "
                    f"{calculation.result}"
                    + (
                        ""
                        if calculation.model_was_right
                        else f" (the model wrote {calculation.model_answer}, corrected)"
                    )
                )
            elif out.reason is None and cited_sources(text):
                t.detail = "Every number found in the passage it cites"
            else:
                t.detail = "Passed"
        message = out.message
        verification: Verification | None = "in_source"
        sec_reached = True
        from_sec = no_reason = False
        from finsight.sec.years import listed, nothing_since, other_years, years_left_out

        other = other_years(req.question, text) if out.ok else None
        too_early = nothing_since(req.question, text) if out.ok else None
        if other is not None or too_early is not None:
            with tracer.step("year check") as t:
                t.ok = False
                t.detail = "Failed: the answer is not about the years asked for"
            if too_early is not None:
                message = (
                    f"The question is about the time since {too_early[0]}, but the figures I "
                    f"found are for {listed(too_early[1])}, so I won't show an answer."
                )
            elif other is not None:
                message = _years_message(*other)
            out = Verdict(False, Reason.OTHER_YEAR)
            if self._can_ask_sec(req):
                check = self._filed_value(req, tracer)
                sec_reached = check.sec_reached
                message, from_sec = check.message or message, check.message is not None
        elif out.ok and self._can_ask_sec(req):
            check = self._cross_check(req, text, passages, tracer)
            sec_reached = check.sec_reached
            if check.message is not None and not (read is not None and read.apart):
                message, out = check.message, Verdict(False, Reason.XBRL_MISMATCH)
            elif check.verified:
                verification = "sec_verified"
        elif out.reason is Reason.MODEL_REFUSED and self._can_ask_sec(req):
            check = self._filed_value(req, tracer)
            sec_reached = check.sec_reached
            message, from_sec = check.message or message, check.message is not None
        if out.ok and verification != "sec_verified":
            with tracer.step("table check") as t:
                fault = misplaced(text, sources, [p.source for p in passages], req.question)
                t.ok = fault is None
                t.detail = "No figure is out of place in its table"
                if fault is not None:
                    t.detail = (
                        "Failed: the figure is from a report older than the year of the answer"
                        if fault[0] == "report"
                        else f"Failed: a figure stands under another {fault[0]} of its table"
                    )
                    message, out = _cell_message(*fault), Verdict(False, Reason.WRONG_CELL)
        in_words = asks_for_words(req.question) if calculation is None and read is None else None
        if out.ok and in_words:
            from finsight.sec.explanation_check import contradicts_itself, gives_a_reason

            with tracer.step("explanation check") as t:
                company = passages[0].source.split(" ")[0] if passages else ""
                names = getattr(getattr(self.retriever, "index", None), "companies", {})
                twice = contradicts_itself(text, names.get(company, ""))
                t.ok = twice is None
                t.detail = "No part of the company is named for a rise and for a fall"
                if twice is not None:
                    t.detail = f"Failed: {twice} is named for the rise and for the fall"
                    message = (
                        f"I won't show this answer: it names {twice} both for the rise and for the "
                        "fall, so one of the two is wrong."
                    )
                    out = Verdict(False, Reason.WRONG_CELL)
                elif in_words == "reason" and not gives_a_reason(text):
                    t.detail = "The answer gives the change, not the reason"
                    no_reason = True
        if out.ok:
            text = in_asked_unit(req.question, as_printed(text, sources, req.question))
            if read is not None and not read.unit_known and written == read.text:
                text += f"\n\n{NO_UNIT}"
            if no_reason:
                text += f"\n\n{NO_REASON}"
            left_out = [] if calculation else years_left_out(req.question, text)
            if left_out and self.enforce_output_checks:
                text += f"\n\nI found no figure for {listed(left_out)} in the reports I read."
        else:
            nothing_held_back = out.reason is Reason.MODEL_REFUSED or from_sec
            verification = None if nothing_held_back else "withheld"
        if not out.ok and self.enforce_output_checks:
            has_value = from_sec or out.reason is Reason.XBRL_MISMATCH  # in the message
            choices = [] if has_value else self._next_questions(req, tracer)
            result = respond(message, passages, out, calculation, verification, choices)
            result = result.model_copy(update={"from_sec": from_sec})
        else:
            # With checks off (evaluation), keep the raw answer but still report the reason.
            result = respond(text, passages, out, calculation, verification)
        # Written again next time: an answer the SEC data could not be compared with, and one
        # held back only because the model named no source.
        if self.cache_size > 0 and sec_reached and out.reason is not Reason.MISSING_CITATION:
            with self._lock:
                self._cache[key] = result
                self._cache.move_to_end(key)
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
        return result

    def _from_model(self, req: AskRequest, sources: Sequence[str], tracer: Tracer) -> str:
        """What the language model writes about the passages, before any check."""
        in_words = self.answer_format == "show_work" and asks_for_words(req.question)
        answer_format: AnswerFormat = "in_words" if in_words else self.answer_format
        messages = build_messages(req.question, sources, answer_format)
        with tracer.step("model", kind="LLM") as t:
            generation = self.llm.generate(messages, self.params)
            read = (
                f"about {generation.prompt_tokens:,} tokens"
                if generation.prompt_tokens
                else (f"{sum(len(m['content']) for m in messages):,} characters")
            )
            wrote = (
                f", wrote {generation.completion_tokens} tokens"
                if generation.completion_tokens
                else ""
            )
            t.detail = f"Read {read}{wrote}"
            t.attributes["llm.model_name"] = generation.model
            t.attributes["input.value"] = messages[-1]["content"]
            t.attributes["output.value"] = generation.text
            if generation.prompt_tokens is not None:
                t.attributes["llm.token_count.prompt"] = generation.prompt_tokens
            if generation.completion_tokens is not None:
                t.attributes["llm.token_count.completion"] = generation.completion_tokens
        return generation.text

    def _from_table(
        self, req: AskRequest, passages: Sequence[Passage], tracer: Tracer
    ) -> TableRead | SameNameRows | None:
        """The answer without the model, when a table has a row named as asked and a column for
        the year. None: the model reads the passages. An answer that a check would hold back
        is left to the model too."""
        from finsight.rag.table_cell import SameName, find_cell, may_have_cell
        from finsight.sec.asked import asked_item
        from finsight.sec.years import other_years, report_year, years_in

        index = getattr(self.retriever, "index", None)
        question = "" if req.context else self._without_company(req)
        years = years_in(req.question)
        if not years and req.filters is not None and req.filters.year is not None:
            years = {req.filters.year}
        reports = {(p.source.split(" ")[0], report_year(p.source)) for p in passages}
        apart = self._net_sales_asked(req)
        if apart is not None:
            reports = {(apart.passage.source.split(" ")[0], report_year(apart.passage.source))}
        if not (self.table_reader and question and index and len(years) == len(reports) == 1):
            return None
        ticker, held = reports.pop()
        if held is None:  # pasted text
            return None
        company = index.companies.get(ticker, "")
        if apart is None and not may_have_cell(question, max(years), passages, company):
            return None  # the whole report takes longer
        report = [Passage(c.text, c.label) for c in index.report(ticker, held)]
        found = apart or find_cell(question, max(years), passages, report, company)
        standard = asked_item(req.question, ticker, index.companies)
        if isinstance(found, SameName) and standard is None:
            with tracer.step("table") as t:
                t.ok = False
                t.detail = f'{len(found.printed)} rows are named "{found.label}"'
            return SameNameRows(
                f'The report has several rows named "{found.label}" with different figures for '
                f"fiscal {found.year}: {', '.join(found.printed)}. Please say which part of the "
                "company you mean, such as a segment or a region."
            )
        if found is None or isinstance(found, SameName):
            return None
        amount = with_unit(found.label, found.printed, found.passage.text)
        given = list(passages)
        places = [i for i, p in enumerate(given) if p.text == found.passage.text]
        if not places:
            given[-1] = Passage(found.passage.text, found.passage.source)
        place = places[0] if places else len(given) - 1
        figure = f"{amount or found.printed} [Source {place + 1}]"
        text = f"{found.label}, fiscal year {found.year}: {figure}"
        sources = [p.text for p in given]
        checked, verdict, _ = _verify(text, sources)
        fine = verdict.ok and other_years(req.question, checked) is None
        if fine and self._can_ask_sec(req):
            check = self._cross_check(req, checked, given, Tracer(req.question))
            # A standard item, such as net income, has to be the one that the company filed.
            verified = check.message is None and (standard is None or check.verified)
            fine = verified or apart is not None
        elif standard is not None and apart is None:
            fine = False
        if not fine or misplaced(checked, sources, [p.source for p in given], req.question):
            return None
        with tracer.step("table") as t:
            t.detail = f'Read from the row "{found.label}", column {found.year}'
            if amount is None:
                t.detail += "; its unit is not certain, so the model is asked too"
        return TableRead(text, given, found.printed, amount is not None, apart is not None)

    def _net_sales_asked(self, req: AskRequest) -> Cell | None:
        """`_net_sales_apart`, for a question about the net sales of one company and year."""
        from finsight.sec.asked import asked_item
        from finsight.sec.years import years_in

        years = years_in(req.question)
        if not years and req.filters is not None and req.filters.year is not None:
            years = {req.filters.year}
        if self.series is None or req.context or len(years) != 1:
            return None
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        asked = asked_item(req.question, company[0], dict([company])) if company else None
        if company is None or asked is None or asked.key != "revenue":
            return None
        return self._net_sales_apart(req.question, company[0], max(years))

    def _net_sales_apart(self, question: str, ticker: str, year: int) -> Cell | None:
        """The row "Net sales" of a report that is held, when the question says net sales and
        the report also has a larger total revenue. The SEC's data can hold only the total."""
        from finsight.rag.table_cell import net_sales_apart

        index = getattr(self.retriever, "index", None)
        held = self.series.years() if self.series and self.series.years else {}
        if index is None or not _NET_SALES.search(question):
            return None
        # The first report with this year comes first: a statement of income has three years.
        for report in sorted(y for y in held.get(ticker, ()) if year <= y <= year + 2):
            texts = [Passage(c.text, c.label) for c in index.report(ticker, report)]
            if cell := net_sales_apart(texts, year):
                return cell
        return None

    def _judged(
        self, req: AskRequest, tracer: Tracer, step: Callable[[str, str], None]
    ) -> tuple[str, dict[str, Any]] | None:
        """The answer to a yes/no question that filed figures settle ("Is its gross margin
        improving?"): what is so, then the figures. None: answer it like any other question."""
        from finsight.sec.judgments import judgment_info, sign_verdict, verdict
        from finsight.sec.ratios import calculation_text
        from finsight.sec.series import SeriesQuery, money, series_text

        assert self.series is not None
        ticker, year = (req.filters.ticker, req.filters.year) if req.filters else (None, None)
        try:
            judgment = self.series.match_judgment(req.question, ticker, year)
        except Exception as e:  # SEC unreachable, for the last year filed
            log.warning("SEC figures for a yes/no question failed: %s", e)
            return None
        if judgment is None:
            return None
        query = judgment.query
        years = {y for key, y in query.needs if key == "revenue"}
        if any(self._net_sales_apart(req.question, query.ticker, y) for y in years):
            return None  # net sales are not the total that is filed
        step("search", "Looking up the company's SEC filings")
        with tracer.step("SEC figures", kind="TOOL") as t:
            t.attributes["input.value"] = req.question
            said, text, update = None, "", dict[str, Any]()
            try:
                if judgment.kind == "sign" and judgment.item is not None:
                    key, asked = judgment.item
                    one = SeriesQuery(query.ticker, query.company, key, (asked,), held=True)
                    series = self.series.fetch(one)
                    value = series.points[0].value_usd if series else None
                    if series is not None and value is not None:
                        said = sign_verdict(judgment, value, money(value))
                        text, update = series_text(series), {"series": series}
                else:
                    result, cik, _ = self.series.calculate(query)
                    info = judgment_info(judgment, result, req.question, cik) if result else None
                    if result is not None and info is not None:
                        said = verdict(judgment, result, req.question)
                        text, update = calculation_text(result, info), {"calculation": info}
            except Exception as e:  # SEC unreachable: fall back to the normal path
                log.warning("SEC figures for %s failed: %s", query.ticker, e)
            t.ok = said is not None
            if said is None:
                t.detail = f"The figures {query.ticker} filed do not settle this"
                return None
            t.detail = f"Decided by the figures {query.ticker} filed with the SEC (XBRL data)"
            t.attributes["output.value"] = said
        return f"{said}\n{text}", {**update, "verdict": said}

    def _from_sec_data(
        self, req: AskRequest, tracer: Tracer, step: Callable[[str, str], None]
    ) -> tuple[str, dict[str, Any]] | None:
        """The answer without the model, when the question asks for a standard item of one or
        several years or for a ratio of standard items: its text and the fields of the
        response that show it. None: read the report instead."""
        from finsight.sec.ratios import calculation_info, calculation_text, table_info
        from finsight.sec.series import series_text

        assert self.series is not None
        ticker = req.filters.ticker if req.filters else None
        year = req.filters.year if req.filters else None
        try:
            question = self.series.up_to_last_filed(req.question, ticker)
        except Exception as e:  # SEC unreachable: the report is read instead
            log.warning("the last year filed is not known: %s", e)
            return None
        table = self.series.match(question) or self.series.match_year(question, ticker, year)
        formula = None if table else self.series.match_formula(question, ticker)
        query = table or formula
        if query is None:
            return None
        step("search", "Looking up the company's SEC filings")
        with tracer.step("SEC figures", kind="TOOL") as t:
            t.attributes["input.value"] = req.question
            try:
                if table is not None:
                    apart = {
                        y: self._net_sales_apart(req.question, table.ticker, y)
                        for y in table.years
                        if table.metric_key == "revenue"
                    }
                    if len(table.years) == 1 and any(apart.values()):
                        t.ok = False
                        t.detail = "The report gives net sales beside a larger total; reading it"
                        return None
                    info = self.series.fetch(table)
                    if info is None:
                        t.ok = False
                        t.detail = f"Not one certain figure of {table.ticker}; reading the report"
                        return None
                    for p in info.points:
                        if p.known and (cell := apart.get(p.fiscal_year)):
                            net = with_unit(cell.label, cell.printed, cell.passage.text)
                            p.note = f"net sales alone: {net or cell.printed}"
                    label = table.metric.label
                else:
                    assert formula is not None
                    years = {y for key, y in formula.needs if key == "revenue"}
                    if any(self._net_sales_apart(req.question, formula.ticker, y) for y in years):
                        # Worked out from the totals, so it is not called net sales.
                        named = _NET_SALES.sub("total revenue", formula.label)
                        query = formula = replace(formula, label=named)
                    label = formula.label
                    result, cik, source_url = self.series.calculate(formula)
                    if result is None:
                        t.ok = False
                        t.detail = f"{query.ticker} files no figures for this; reading the reports"
                        return None
                    calculation = calculation_info(result, req.question, cik)
                    own = {
                        line.year: self._company_figure(formula, line)
                        for line in result.lines
                        if line.value is not None
                    }
                    if calculation is not None:
                        t.ok = True
                        t.detail = (
                            f"{len(calculation.inputs)} figures {query.ticker} filed with the "
                            f"SEC (XBRL data); {label} calculated from them"
                        )
                        t.attributes["output.value"] = calculation.result
                        text = calculation_text(result, calculation)
                        update: dict[str, Any] = {"calculation": calculation}
                        if reported := own[result.lines[0].year]:
                            amount, passage = reported
                            t.detail += "; the company's own figure read from its report"
                            calculation.as_reported = f"{amount} [Source 1]"
                            text += f"\nAs the company reports it: {calculation.as_reported}"
                            update["citations"] = _citations(text, [passage])
                        return text, update
                    info = table_info(result, cik, source_url)
                    for p in info.points:
                        if reported := own.get(p.fiscal_year):
                            p.note = f"as the company reports it: {reported[0]}"
            except Exception as e:  # SEC unreachable: fall back to the normal path
                log.warning("SEC figures for %s failed: %s", query.ticker, e)
                t.ok = False
                t.detail = "The SEC figures could not be fetched; searching the reports"
                return None
            found = sum(p.known for p in info.points)
            t.ok = found > 0
            t.detail = (
                f"{label[0].upper()}{label[1:]} of {query.ticker} for "
                f"{found} of {len(info.points)} fiscal years, from the SEC's XBRL data"
            )
            t.attributes["output.value"] = info.source_url
        return (series_text(info), {"series": info}) if found else None

    def _company_figure(self, formula: Query, line: Line) -> tuple[str, Passage] | None:
        """What a report that is held gives under the same name, with its passage, when that is
        another amount: companies define free cash flow in their own way."""
        from finsight.rag.table_cell import Cell, amount_of, find_cell
        from finsight.sec.series import money

        index = getattr(self.retriever, "index", None)
        if index is None or formula.label not in _OWN_DEFINITION:
            return None
        year, calculated = line.year, line.value
        known = [r.value for r in line.figures.values()]
        held = self.series.years() if self.series and self.series.years else {}
        company = index.companies.get(formula.ticker, "")
        for report in sorted(y for y in held.get(formula.ticker, ()) if year <= y <= year + 2):
            texts = [Passage(c.text, c.label) for c in index.report(formula.ticker, report)]
            for name in (formula.label, f"{formula.label}, non-GAAP measure"):
                cell = find_cell(f"{name} {year}", year, texts, texts, company)
                if not isinstance(cell, Cell):
                    continue
                found = amount_of(cell, known, near=calculated)
                if found is None or calculated is None or abs(found[0] - calculated) <= found[1]:
                    return None
                return money(found[0]), Passage(cell.passage.text, cell.passage.source)
        return None

    def _from_tags(
        self, req: AskRequest, tracer: Tracer, step: Callable[[str, str], None]
    ) -> tuple[str, dict[str, Any]] | None:
        """The answer without the model, when the question asks for a figure of a segment,
        product or region that the report tags; or parts to choose from, when several fit.
        None: search the report instead."""
        from finsight.sec.parts import ITEMS, parts_info, read
        from finsight.sec.series import series_text

        if self.series is None or self.parts is None:
            return None
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        if company is None:
            return None
        ticker, name = company
        reading = read(req.question, ticker, {ticker: name})
        if reading is None:
            return None
        if reading.year is None and req.filters and req.filters.year:
            reading = replace(reading, year=req.filters.year)
        step("search", "Looking up the figure in the report")
        with tracer.step("report tags", kind="TOOL") as t:
            t.attributes["input.value"] = req.question
            try:
                hit = self.parts.find(reading, {ticker: name})
            except Exception as e:  # SEC unreachable: fall back to the search
                log.warning("tagged figures of %s failed: %s", ticker, e)
                t.ok = False
                t.detail = "The report's tags could not be read; searching the report"
                return None
            if hit is None:
                t.ok = False
                t.detail = "No tagged figure has this name; searching the report"
                return None
            found, ref = hit
            item = ITEMS[found.item][0]
            if found.parts:
                t.ok = False
                t.detail = f"{len(found.parts)} parts of the company fit these words"
                choices = [f"{display_name(name)} {p} {item} {found.year}" for p in found.parts]
                return (
                    f"The report has no figure under exactly this name for fiscal {found.year}. "
                    "Did you mean one of these?",
                    {"suggestions": choices[:4]},
                )
            t.detail = f"{found.figures[0].title(item)}: tagged in the 10-K for fiscal {found.year}"
            info = parts_info(found, name, ref)
            t.attributes["output.value"] = info.source_url
        return series_text(info), {"series": info}

    def _not_filed(self, req: AskRequest, tracer: Tracer) -> tuple[str, str] | None:
        """For a figure of a fiscal year after the company's last 10-K: a message that says so,
        and the question for the last year. Only when a figure is asked for: elsewhere a later
        year can be meant, as in "How much debt is due in 2028?"."""
        from finsight.sec.years import moved, years_in

        assert self.series is not None
        ticker = req.filters.ticker if req.filters else None
        years = years_in(req.question)
        query = self.series.match(req.question) or self.series.match_formula(req.question, ticker)
        if query is None or not years:
            return None
        held = self.series.years().get(query.ticker, set()) if self.series.years else set()
        if max(years) <= max(held, default=0):
            return None
        with tracer.step("SEC filings", kind="TOOL") as t:
            try:
                filed = self.series.latest_filed(query.ticker)
            except Exception as e:  # SEC unreachable: search the reports
                log.warning("SEC data for %s failed: %s", query.ticker, e)
                t.detail = SEC_UNREACHABLE
                return None
            latest = max(held | ({filed} if filed else set()), default=None)
            if latest is None or max(years) <= latest:
                t.detail = "The company has filed a report for this year"
                return None
            t.ok = False
            t.detail = f"The last 10-K of {query.ticker} is for fiscal {latest}"
        choice = moved(req.question, latest)
        return (
            f"I found no annual report (10-K) of {display_name(query.company)} for fiscal "
            f"{max(years)} yet. The latest one I found is for fiscal {latest}.",
            choice,
        )

    def _future_year(self, req: AskRequest) -> tuple[str, str] | None:
        """For the result of a year to come ("What will Apple's revenue be in 2031?"): a message
        and the question for the latest report. The next year goes to the model, because a
        report can say what the company expects of it."""
        from finsight.sec.asked import future_result

        assert self.series is not None
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        if company is None:
            return None
        ticker, name = company
        asked = future_result(req.question, ticker, {ticker: name})
        held = self.series.years().get(ticker, set()) if self.series.years else set()
        if asked is None or not held or asked.year is None:
            return None
        if asked.year <= max(*held, datetime.now(UTC).year) + 1:
            return None
        name = display_name(name)
        return (
            f"Annual reports (10-K) give past results, so I can't say what the {asked.label} of "
            f"{name} will be in fiscal {asked.year}. The latest report I have is for fiscal "
            f"{max(held)}.",
            f"What was {name}'s {asked.label} in fiscal {max(held)}?",
        )

    def _not_mentioned(self, req: AskRequest, passages: Sequence[Passage]) -> str | None:
        """For a question with a name ("revenue on Mars") that stands in none of the passages:
        a message that says so, and whether the whole report was looked through. Not for
        pasted text, which often leaves out the company's name."""
        if req.context:
            return None
        from finsight.rag.retriever import detect_tickers, without_names  # rag imports this module
        from finsight.sec.years import listed, report_year

        index = getattr(self.retriever, "index", None)
        companies = getattr(index, "companies", None) or {}
        tickers = [req.filters.ticker.upper()] if req.filters and req.filters.ticker else []
        tickers = tickers or detect_tickers(req.question, companies)
        if len(tickers) != 1 or tickers[0] not in companies:
            return None
        names = names_in(without_names(req.question, tickers, companies))
        unknown = not_mentioned(names, [p.text for p in passages])
        if not unknown:
            return None
        name = display_name(companies[tickers[0]])
        years = sorted({y for p in passages if (y := report_year(p.source)) is not None})
        whole = [c.text for y in years for c in index.report(tickers[0], y)] if index else []
        nowhere = not_mentioned(unknown, whole) if whole else []
        when = f" for fiscal {listed(years)}" if years else ""
        if nowhere:
            reports = "reports" if len(years) > 1 else "report"
            return (
                f'I did not find "{nowhere[0]}" in the annual {reports} of {name}{when}, '
                "so I can't answer this. The company may use another word for it."
            )
        return (
            f'I found no passage about "{unknown[0]}" that could answer this. The annual report '
            f"of {name}{when} may still cover it, perhaps in other words."
        )

    def _missing_report(self, req: AskRequest, passages: Sequence[str]) -> MissingReport | None:
        """For a question about a past year that no held 10-K covers: the report that is
        missing. The model could only answer with another year. An older report can print the
        year ("notes due 2023"), but not what happened in it; a newer one can look back."""
        if req.context:
            return None
        from finsight.rag.retriever import (  # rag imports this module
            LATER_REPORTS,
            detect_tickers,
            detect_year,
        )
        from finsight.sec.years import ends_early_in, listed, looks_ahead, moved, printed

        year = (req.filters.year if req.filters else None) or detect_year(req.question)
        if year is None or year > datetime.now(UTC).year or looks_ahead(req.question):
            return None
        companies = getattr(getattr(self.retriever, "index", None), "companies", None) or {}
        named = req.filters.ticker if req.filters else None
        tickers = [named.upper()] if named else detect_tickers(req.question, companies)
        library = {str(c["ticker"]): c for c in library_contents(self.retriever)}
        if len(tickers) != 1 or tickers[0] not in library:
            return None
        entry = library[tickers[0]]
        held = entry["fiscal_years"]
        if not isinstance(held, list) or not held:
            return None
        if any(year <= y <= year + LATER_REPORTS for y in held):
            return None
        if year < max(held) and printed(year, passages):
            return None
        if year - 1 in held and ends_early_in(year, passages):
            return None  # "2023" can also mean the year that the company calls 2022
        nearest = min(held, key=lambda y: (abs(y - year), -y))
        reports = "report I have is" if len(held) == 1 else "reports I have are"
        return MissingReport(
            f"I have no annual report (10-K) of {entry['company']} for fiscal {year}, so I can't "
            f"answer this. The {reports} for fiscal {listed(held)}.",
            moved(req.question, nearest),
            ReportName(ticker=tickers[0], fiscal_year=year),
        )

    def _can_ask_sec(self, req: AskRequest) -> bool:
        return self.xbrl_check and self.series is not None and not req.context

    def _sec_data(self, req: AskRequest) -> SecData | str:
        """The company's SEC data and the item the question asks for, or why there is none."""
        from finsight.sec.asked import asked_item, item_of_the_whole

        assert self.series is not None
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        if company is None:
            return "Not checked: the question does not name one listed company"
        ticker, name = company
        try:
            _, facts = self.series.facts(ticker)
        except Exception as e:  # SEC unreachable: the earlier checks stand
            log.warning("SEC data for %s failed: %s", ticker, e)
            return SEC_UNREACHABLE
        asked = asked_item(req.question, ticker, {ticker: name})
        if asked is not None and asked.year is None and req.filters:
            asked = replace(asked, year=req.filters.year)
        whole = item_of_the_whole(req.question, ticker, {ticker: name})
        return SecData(ticker, name.title() if name.isupper() else name, facts, asked, whole)

    def _next_questions(self, req: AskRequest, tracer: Tracer) -> list[str]:
        """After a question without an answer: similar questions that have one. Each is
        proposed only when the figure is there."""
        if not self._can_ask_sec(req):
            return []
        with tracer.step("clarify") as t:
            found = [*self._part_in_one_year(req), *self._item_as_filed(req)]
            t.detail = (
                "Similar questions that can be answered: " + " | ".join(found)
                if found
                else "No similar question found that the SEC's data can answer"
            )
        return found

    def _part_in_one_year(self, req: AskRequest) -> list[str]:
        """A figure of a segment or product over several years: the question for the last one."""
        from finsight.sec.parts import ITEMS, read
        from finsight.sec.years import several_years

        assert self.series is not None
        several = several_years(req.question)
        company = self.series.company(req.question, req.filters.ticker if req.filters else None)
        if several is None or company is None or self.parts is None:
            return []
        years, rest = several
        ticker, name = company
        reading = read(f"{rest} {years[-1]}", ticker, {ticker: name})
        try:
            hit = self.parts.find(reading, {ticker: name}) if reading else None
        except Exception as e:  # SEC unreachable: nothing to propose
            log.warning("tagged figures of %s failed: %s", ticker, e)
            return []
        if hit is None or not hit[0].figures:
            return []
        found = hit[0]
        title = found.figures[0].title(ITEMS[found.item][0])
        return [f"What was {display_name(name)}'s {title} in {found.year}?"]

    def _item_as_filed(self, req: AskRequest) -> list[str]:
        """The standard item named in the question, for the year asked or the nearest one with
        a filed value: "gross margin" for "footwear gross margin"."""
        from finsight.sec.asked import Asked, asked_item, nearest_item
        from finsight.sec.xbrl_check import filed_values
        from finsight.sec.years import years_in

        sec = self._sec_data(req)
        if isinstance(sec, str):
            return []
        name = self._shown_names().get(sec.ticker, sec.company)
        companies = {sec.ticker: name}
        key = nearest_item(req.question, sec.ticker, companies)
        if key is None:
            return []
        this_year = datetime.now(UTC).year
        picked = req.filters.year if req.filters else None
        wanted = max(years_in(req.question), default=picked or this_year)
        for year in sorted(range(2009, this_year + 1), key=lambda y: (abs(y - wanted), -y)):
            if Asked(key, year) != sec.asked and filed_values(sec.facts, key, year):
                asked = Asked(key, year)
                question = f"What was {name}'s {asked.label} in {year}?"
                return [question] if asked_item(question, sec.ticker, companies) == asked else []
        return []

    def _cross_check(
        self, req: AskRequest, text: str, passages: Sequence[Passage], tracer: Tracer
    ) -> SecCheck:
        """Compare an answer that passed the other checks with the company's SEC data:
        first each figure it uses, then its result with the item asked for."""
        from finsight.sec.explanation_check import explain_check, explain_part
        from finsight.sec.xbrl_check import (
            check_asked,
            cross_check,
            explain,
            explain_asked,
            not_the_part,
        )

        with tracer.step("SEC cross-check", kind="TOOL") as t:
            sec = self._sec_data(req)
            if isinstance(sec, str):
                t.detail = sec
                return SecCheck(sec_reached=sec != SEC_UNREACHABLE)
            inputs = cross_check(text, sec.facts, req.question)
            if sec.whole is not None:
                same = check_asked(sec.whole, text, sec.facts)
                if same is not None and same.ok:
                    t.ok = False
                    t.detail = f"Failed: this is the {sec.whole.label} of the whole company"
                    return SecCheck(message=not_the_part(sec.whole, sec.company))
            if not inputs.ok:
                t.ok = False
                t.detail = (
                    f"Failed: {len(inputs.mismatches)} figure(s) differ from what "
                    f"{sec.ticker} reported to the SEC"
                )
                return SecCheck(message=explain(inputs, sec.company))
            said = self._explanation(req, text, sec)
            # "Sales fell" is true of the company and of most of its parts: only a figure of the
            # company in the answer shows that the reasons beside it are the company's.
            part = None
            if said is None or (said.wrong is None and not said.figures):
                part = self._read_in_one_part(req, text, passages, sec)
            if said is not None and part is None:
                t.ok = said.wrong is None
                t.detail = (
                    f"{said.agreed} statement(s) about the company's {said.key.replace('_', ' ')} "
                    f"match what {sec.ticker} filed; the reason itself cannot be compared"
                    if said.wrong is None
                    else f"Failed: {said.wrong.written or 'the direction'} is not true of all of "
                    f"{sec.ticker}"
                )
                return (
                    SecCheck()
                    if said.wrong is None
                    else SecCheck(message=explain_check(said, sec.facts, sec.company))
                )
            if part is not None:
                t.ok = False
                t.detail = f"Failed: {part[1].written} in the passage is not of all of {sec.ticker}"
                return SecCheck(message=explain_part(part[1], part[0], sec.facts, sec.company))
            result = check_asked(sec.asked, text, sec.facts)
            if result is not None:
                t.ok = result.ok
                t.detail = (
                    f"{result.stated} {'matches' if result.ok else 'is not'} the "
                    f"{result.asked.label} {sec.ticker} filed for fiscal {result.year}"
                )
                return (
                    SecCheck(verified=True)
                    if result.ok
                    else SecCheck(message=explain_asked(result, sec.company))
                )
            t.detail = (
                f"{len(inputs.checked)} figure(s) match {sec.ticker}'s SEC data, but the result "
                "was not compared with the item asked for"
                if inputs.checked
                else "Not checked: no standard line item to compare"
            )
        return SecCheck()

    def _explanation(self, req: AskRequest, text: str, sec: SecData) -> ExplanationCheck | None:
        """What an explanation says about the company's totals, beside the figures it filed."""
        from finsight.sec.explanation_check import check_explanation

        question = self._explained(req, sec)
        if question is None:
            return None
        return check_explanation(question, text, sec.facts, sec.ticker, sec.company)

    def _read_in_one_part(
        self, req: AskRequest, text: str, passages: Sequence[Passage], sec: SecData
    ) -> tuple[str, Said] | None:
        """The item, and what the cited passages say about it, when it is not the figure of the
        whole company: then the reasons they give are those of one part."""
        from finsight.sec.asked import item_explained
        from finsight.sec.explanation_check import read_in_one_part
        from finsight.sec.years import report_year

        question = self._explained(req, sec)
        if question is None:
            return None
        cited = []
        for i, p in enumerate(passages, start=1):
            year = report_year(p.source)
            if f"[Source {i}]" in text and year and p.source.startswith(f"{sec.ticker} "):
                cited.append((p.text, year))
        key = item_explained(question, sec.ticker, {sec.ticker: sec.company})
        said = read_in_one_part(question, cited, sec.facts, sec.ticker, sec.company)
        return (key, said) if key and said else None

    def _explained(self, req: AskRequest, sec: SecData) -> str | None:
        """The question with its year, when its explanation can be compared with SEC data."""
        from finsight.sec.years import years_in

        if not asks_for_words(req.question):
            return None
        picked = req.filters.year if req.filters else None
        years = years_in(req.question) or ({picked} if picked else set())
        if any(self._net_sales_apart(req.question, sec.ticker, year) for year in years):
            return None  # the SEC's data holds only the larger total
        return f"{req.question} {max(years)}" if years else req.question

    def _filed_value(self, req: AskRequest, tracer: Tracer) -> SecCheck:
        """The model did not find the answer in the passages. When the question asks for a
        standard item of one year, give the value the company filed, named as such."""
        from finsight.sec.xbrl_check import filed_sentence, filed_values

        with tracer.step("SEC data", kind="TOOL") as t:
            sec = self._sec_data(req)
            if isinstance(sec, str):
                t.detail = sec
                return SecCheck(sec_reached=sec != SEC_UNREACHABLE)
            if sec.asked is not None and sec.asked.year is not None:
                filed = filed_values(sec.facts, sec.asked.key, sec.asked.year)
                if filed:
                    t.detail = f"{sec.asked.label} {sec.ticker} filed for fiscal {sec.asked.year}"
                    return SecCheck(
                        message=filed_sentence(sec.asked, sec.asked.year, filed, sec.company)
                    )
            t.detail = "No filed value for this question"
        return SecCheck()


# Not a term of the accounting rules, so that a company's own figure can be another one.
_OWN_DEFINITION = frozenset({"free cash flow"})
_NET_SALES = re.compile(r"\bnet sales\b", re.IGNORECASE)


@dataclass(frozen=True)
class TableRead:
    """What the code read in a table, as an answer, and the passages with that table."""

    text: str
    passages: list[Passage]
    printed: str
    unit_known: bool
    apart: bool = False  # net sales beside a larger total, which is all that the SEC data holds

    def agrees(self, written: str, sources: Sequence[str]) -> bool:
        """The model gives the same figure, with its sign, and the checks let it pass."""
        text, verdict, _ = _verify(written, sources)
        number = self.printed.lstrip("-")
        same = re.search(rf"(-|\()?\$?(-)?(?<![\d.,]){re.escape(number)}(?![\d%]|[.,]\d)", text)
        negative = same is not None and bool(same[1] or same[2])
        return verdict.ok and same is not None and negative == self.printed.startswith("-")


@dataclass(frozen=True)
class SameNameRows:
    message: str


NO_REASON = "The passages I read give the change, but not the reason for it."
SEC_UNREACHABLE = "Not checked: the SEC data could not be fetched"


@dataclass(frozen=True)
class MissingReport:
    message: str
    choice: str  # the question for the nearest year that is held
    report: ReportName


@dataclass(frozen=True)
class SecData:
    ticker: str
    company: str
    facts: dict[str, Any]
    asked: Asked | None  # None: the question is not about one standard item
    whole: Asked | None  # the item, when the question names a part of the company beside it


@dataclass(frozen=True)
class SecCheck:
    """Outcome of the comparison with SEC data."""

    verified: bool = False  # the result is the filed value of the item asked for
    message: str | None = None  # what to show instead of the answer
    sec_reached: bool = True


def _choice(ticker: str, name: str, year: int | None, question: str) -> CompanyChoice:
    return CompanyChoice(
        ticker=ticker, company=display_name(name), fiscal_year=year, question=question
    )


def _companies_message(companies: Sequence[CompanyChoice], req: AskRequest) -> str:
    names = [f"{c.company} ({c.ticker})" for c in companies]
    if req.filters and req.filters.ticker:
        return f"I have no annual report (10-K) of {names[0]} yet."
    if len(names) == 1:
        return f"Are you looking for {names[0]}? I have no annual report (10-K) of it yet."
    listed = f"{', '.join(names[:-1])} or {names[-1]}"
    return f"Are you looking for {listed}? I have no annual report (10-K) of them yet."


def _years_message(missing: Sequence[int], given: Sequence[int]) -> str:
    from finsight.sec.years import listed

    asked, found = (listed(years) for years in (missing, given))
    return (
        f"I found no figure for {asked} in the reports, only for {found}, "
        "so I won't show an answer. Please ask for one year at a time."
    )


def _cell_message(fault: Fault, claim: Claim) -> str:
    asked = f"{claim.label.strip()} in {claim.year}"
    if fault == "report":
        return (
            f"The only figure I found for {asked} is in an older report, which does not give "
            f"{claim.year}, so I won't show it."
        )
    where = "another year" if fault == "year" else "another item"
    return (
        f"The only figure I found for {asked} belongs to {where} in the report's table, "
        "so I won't show it. The report itself may still give the right one."
    )


def _reason_words(verdict: Verdict) -> str:
    return verdict.reason.value.replace("_", " ") if verdict.reason else "check failed"


StepCallback = Callable[[str, str], None]


def _cache_key(req: AskRequest) -> tuple[str, str, str]:
    """Same question up to case, spacing and final punctuation = same key."""
    question = " ".join(req.question.lower().split()).rstrip("?.! ")
    context = " ".join((req.context or "").split())
    filters = req.filters.model_dump_json() if req.filters else ""
    return question, context, filters


def _verify(text: str, sources: Sequence[str]) -> tuple[str, Verdict, CalculationInfo | None]:
    """Output checks. A show-your-work answer is recomputed by the calculator and
    its inputs are checked against the sources they cite; any other answer goes
    through the numeric-grounding and citation checks."""
    try:
        checked = calculator.check(text, sources)
        if checked and (net := calculator.net_as_printed(checked.calculation, sources)):
            text, checked = net, None  # the report prints the result
    except calculator.CalculationError:
        return text, Verdict(False, Reason.BAD_CALCULATION), None
    if checked is None:
        text = in_printed_scale(attribute_citation(cite_one_by_one(text), sources), sources)
        text = cite_where_printed(text, sources)
        return text, check_output(text, sources), None
    calc = checked.calculation
    info = CalculationInfo(
        inputs={
            o.name: f"{o.label + ': ' if o.label else ''}{o.text} "
            + "["
            + ", ".join(f"Source {i}" for i in o.sources)
            + "]"
            for o in calc.operands
        },
        formula=calc.formula,
        result=checked.answer,
        model_answer=calc.model_answer,
        model_was_right=checked.model_was_right,
    )
    verdict = Verdict(False, Reason.UNGROUNDED_INPUTS) if checked.ungrounded else PASS
    return calculator.rewrite(text, checked), verdict, info


def _citations(answer: str, passages: Sequence[Passage]) -> list[Citation]:
    out = []
    for i in cited_sources(answer):
        if 1 <= i <= len(passages):
            p = passages[i - 1]
            text = _around_the_figure(p.text, answer)
            out.append(Citation(tag=f"Source {i}", text=text, source=p.source))
    return out


_LONGEST_CITED = 4000  # characters; a passage of a report has about 1,600, pasted text any number


def _around_the_figure(text: str, answer: str) -> str:
    """The passage as the visitor sees it. A long pasted text is cut to the part around the
    first figure of the answer, so that the figure can always be checked."""
    if len(text) <= _LONGEST_CITED:
        return text
    numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", re.sub(r"\[Source[^\]]*\]", "", answer))
    # Not a year, as long as there is another figure.
    numbers.sort(key=lambda n: re.fullmatch(r"(?:19|20)\d\d", n) is not None)
    found = (re.search(rf"(?<![\d,.]){re.escape(n)}(?!\d|[,.]\d)", text) for n in numbers)
    at = next((m.start() for m in found if m), 0)
    start = min(max(0, at - _LONGEST_CITED // 2), len(text) - _LONGEST_CITED)
    end = start + _LONGEST_CITED
    return ("..." if start else "") + text[start:end] + ("..." if end < len(text) else "")


_STATE_SUFFIX = re.compile(r"\s*/[A-Za-z]+/?$")  # EDGAR's "/DE/", "/NEW/"


def _capital(word: str) -> str:
    return f"O'{word[2:].capitalize()}" if word.startswith("O'") else word.capitalize()


def display_name(name: str) -> str:
    """EDGAR's all-caps company names in normal case ("3M CO" -> "3M Co").

    Names already in mixed case are kept. Words without a vowel (CVS, JPM) and words with a
    digit or "&" stay as they are, since they are usually abbreviations."""
    if name != name.upper():
        return name
    name = re.sub(r"^O (?=[A-Z]{3})", "O'", name)  # the SEC writes "O REILLY AUTOMOTIVE INC"
    words = []
    for word in _STATE_SUFFIX.sub("", name).split(" "):
        letters = re.sub(r"[^A-Za-z]", "", word)
        keep = not letters or not re.search(r"[AEIOUY]", letters) or re.search(r"[0-9&]", word)
        words.append(word if keep else "-".join(_capital(p) for p in word.split("-")))
    return " ".join(words)


def library_contents(retriever: Retriever) -> list[dict[str, object]]:
    """Companies and fiscal years the retriever can answer about ([] without a library)."""
    index = getattr(retriever, "index", None)
    if index is None:
        return []
    catalog = getattr(index, "catalog", None)
    if catalog is not None:  # stores that track companies without holding every chunk
        return [
            {"ticker": t, "company": display_name(name), "fiscal_years": sorted(years)}
            for t, (name, years) in sorted(catalog().items())
        ]
    # One entry per ticker, even when an added year spells the name differently
    # ("WALMART INC." in the library, "Walmart Inc." from EDGAR's ticker list).
    names: dict[str, str] = {}
    years: dict[str, set[int]] = {}
    for c in index.chunks:
        names.setdefault(c.ticker, c.company)
        years.setdefault(c.ticker, set()).add(c.fiscal_year)
    return [
        {"ticker": t, "company": display_name(names[t]), "fiscal_years": sorted(years[t])}
        for t in sorted(years)
    ]
