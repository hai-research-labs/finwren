"""Ask the trap questions for the label "SEC verified", and the yes/no questions
(finsight.evals.traps).

    uv run python scripts/eval_traps.py

Needs the 42 development reports in data/reports (scripts/build_breakdown.py), their index in
data/library/breakdown (scripts/eval_breakdown.py) and their SEC data in data/heldout/facts
(scripts/build_heldout.py). No network and no language model: where
the app would ask the model, it gets the wrong answer that stands beside the question.
Prints every wrong label and the counts for each group; ends with an error if there is one.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from eval_breakdown import INDEX_DIR, StoredReports
from finsight.evals.traps import judge, judge_yes_no, load
from finsight.llm import FakeLLM
from finsight.paths import DATA_DIR, PROJECT_ROOT
from finsight.prompts import Message
from finsight.rag.index import Chunk
from finsight.schemas import AskRequest, Filters
from finsight.sec.edgar import EdgarError
from finsight.sec.parts import PartsLookup
from finsight.sec.series import SeriesLookup
from finsight.service import AnswerService, Passage

TRAPS_FILE = PROJECT_ROOT / "docs" / "label-traps.tsv"
YES_NO_FILE = PROJECT_ROOT / "docs" / "yes-no-questions.tsv"


class StoredFacts:
    """The companies' SEC data as saved by scripts/build_heldout.py."""

    def __init__(self) -> None:
        self.folder = DATA_DIR / "heldout" / "facts"
        self.tickers: dict[int, str] = {}

    def lookup(self, ticker: str) -> tuple[int, str]:
        cik = int(self._read(ticker)["cik"])
        self.tickers[cik] = ticker
        return cik, ticker

    def company_facts(self, cik: int) -> dict[str, Any]:
        return self._read(self.tickers[cik])

    def _read(self, ticker: str) -> dict[str, Any]:
        file = self.folder / f"{ticker}.json"
        if not file.exists():
            raise EdgarError(f"no saved SEC data for {ticker}")
        data: dict[str, Any] = json.loads(file.read_text("utf-8"))
        return data


class Library:
    """The 42 companies. A search finds one passage: the wrong answer's own words."""

    def __init__(self) -> None:
        filings = StoredReports().filings
        self.reply = ""
        self.names = {ticker: str(f["company"]) for ticker, f in filings.items()}
        self.years = {ticker: {int(f["fiscal_year"])} for ticker, f in filings.items()}
        self.passages: dict[tuple[str, int], list[Chunk]] = defaultdict(list)
        for line in (INDEX_DIR / "chunks.jsonl").read_text("utf-8").splitlines():
            chunk = Chunk(**json.loads(line))
            self.passages[chunk.ticker, chunk.fiscal_year].append(chunk)
        self.index = SimpleNamespace(
            companies=self.names,
            catalog=self.catalog,
            size=1,
            report=lambda ticker, year: self.passages[ticker, year],
        )

    def catalog(self) -> dict[str, tuple[str, set[int]]]:
        return {ticker: (name, self.years[ticker]) for ticker, name in self.names.items()}

    def retrieve(self, question: str, filters: Filters | None) -> list[Passage]:
        text = f"{question}. {self.reply}"
        return [Passage(text, "10-K")] if self.reply else []

    def write(self, messages: Sequence[Message]) -> str:
        return f"{self.reply} [Source 1]"


def ask_yes_no(service: AnswerService, library: Library) -> int:
    """How many yes/no questions get a wrong answer."""
    library.reply = ""
    counts: Counter[str] = Counter()
    for trap in load(YES_NO_FILE.read_text("utf-8")):
        right = trap.right[0] if trap.right else "-"
        answer = service.answer(AskRequest(question=trap.question))
        outcome = judge_yes_no(answer, right)
        counts[outcome] += 1
        if outcome != "right" or "-v" in sys.argv:
            print(f"{outcome}: {trap.question}\n    right: {right}\n    said: {answer.verdict}")
    print(f"\n{counts.total()} yes/no questions: {dict(counts)} (pass mark: 0 wrong)")
    return counts["wrong"]


def main() -> int:
    traps = load(TRAPS_FILE.read_text("utf-8"))
    library = Library()
    service = AnswerService(FakeLLM(library.write), retriever=library)
    service.series = SeriesLookup(StoredFacts, lambda: library.names, lambda: library.years)
    service.parts = PartsLookup(StoredReports)
    service.xbrl_check = True
    counts: Counter[tuple[str, str]] = Counter()
    for trap in traps:
        library.reply = trap.reply
        answer = service.answer(AskRequest(question=trap.question))
        outcome = judge(answer, trap)
        counts[trap.group, outcome] += 1
        if outcome == "mislabelled" or "-v" in sys.argv:
            right = " and ".join(trap.right) or "no figure"
            print(f"{outcome}: {trap.question}\n    right: {right}\n    shown: {answer.answer}")
    print(f"\n{'group':<16}{'asked':>7}{'verified, right':>17}{'verified, WRONG':>17}")
    for group in dict.fromkeys(t.group for t in traps):
        asked = sum(n for (g, _), n in counts.items() if g == group)
        good, bad = counts[group, "labelled"], counts[group, "mislabelled"]
        print(f"{group:<16}{asked:>7}{good:>17}{bad:>17}")
    wrong = sum(n for (_, outcome), n in counts.items() if outcome == "mislabelled")
    print(f"\n{len(traps)} questions, {wrong} wrong labels (pass mark: 0)")
    return 1 if wrong + ask_yes_no(service, library) else 0


if __name__ == "__main__":
    sys.exit(main())
