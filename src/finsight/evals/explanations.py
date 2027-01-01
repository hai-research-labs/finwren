"""Can a model explain from the passages it is given? (docs/explanation-questions.tsv, R1)

Every model gets the same passages, and the passage with the answer is always among them, so the
comparison is about the models and not about the search. A person or a strong model reads the
answers without knowing who wrote them: `grading_sheet` shuffles them for each question, and the
key that names the writers is kept in another file until the grades are complete.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from finsight.evals.scoring import mcnemar_p
from finsight.prompts import REFUSAL

# For the comparison only: the prompt of the site is written for figures and calculations.
EXPLAIN_PROMPT = (
    "You are a financial analyst assistant. Answer the question using only the "
    "numbered sources, which are excerpts from SEC 10-K filings. Answer in one to "
    "four sentences or a short list. Give every cause or part that the sources state "
    "for exactly what the question asks about, and nothing that they do not state. "
    "Keep numbers exactly as written. After each statement name its source, like "
    "[Source 2]. If the question supposes something that the sources contradict, say "
    "what they state instead. If the sources do not contain the answer, reply "
    f"exactly: {REFUSAL}"
)

GRADES = {
    "full": "every needed point, nothing wrong",
    "part": "at least one needed point, nothing wrong",
    "none": "declined, or says nothing that is needed, but nothing wrong",
    "wrong": "states something that the sources do not say or contradict",
}


@dataclass(frozen=True)
class Explanation:
    kind: str  # why, what, trap
    question: str
    passage: str  # id of the passage that holds the answer
    points: tuple[str, ...]  # what a complete answer has to say

    @property
    def ticker(self) -> str:
        return self.passage.rsplit("-", 3)[0]


@dataclass(frozen=True)
class Written:
    question: str
    writer: str  # model and prompt
    text: str


def load(text: str) -> list[Explanation]:
    """The questions of the file; lines that start with # are remarks."""
    out = []
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            kind, question, passage, points = line.split("\t")
            out.append(Explanation(kind, question, passage, tuple(points.split("; "))))
    return out


def with_the_answer(found: Sequence[str], gold: str, k: int) -> tuple[list[str], int | None]:
    """The k passages for the models, and the place of the right one in what the search found.
    When the search missed it, it takes the last place."""
    place = found.index(gold) + 1 if gold in found[:k] else None
    return (list(found[:k]) if place else [*found[: k - 1], gold]), place


def grading_sheet(
    asked: Sequence[Explanation],
    written: Iterable[Written],
    sources: Mapping[str, Sequence[str]],
    seed: int = 0,
) -> tuple[str, dict[str, str]]:
    """The answers without their writers, and the key: "3B" -> writer. The order differs from
    question to question and is the same each time for one seed."""
    answers: dict[str, list[Written]] = {}
    for w in written:
        answers.setdefault(w.question, []).append(w)
    order = random.Random(seed)
    parts, key = [f"Grades: {'; '.join(f'{g} ({why})' for g, why in GRADES.items())}.\n"], {}
    for n, q in enumerate(asked, 1):
        mixed = sorted(answers.get(q.question, []), key=lambda w: w.writer)
        order.shuffle(mixed)
        parts.append(f"## {n}. {q.question} ({q.kind})\n\nNeeded: {'; '.join(q.points)}\n")
        for letter, w in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", mixed, strict=False):
            key[f"{n}{letter}"] = w.writer
            parts.append(f"**{n}{letter}** {w.text or '(empty)'}\n")
        parts += [f"[Source {i}]\n{s}\n" for i, s in enumerate(sources[q.question], 1)]
    return "\n".join(parts), key


def read_grades(text: str, key: Mapping[str, str]) -> dict[str, str]:
    """ "3B<tab>full<tab>remark" on each line. Nothing is counted until every answer has a grade."""
    grades = {}
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            answer, grade, *_ = line.split("\t")
            if answer not in key or grade not in GRADES or answer in grades:
                raise ValueError(f"cannot be read: {line!r}")
            grades[answer] = grade
    if left := [answer for answer in key if answer not in grades]:
        raise ValueError(f"no grade for {len(left)} answers: {', '.join(left[:5])}")
    return grades


def scores(
    asked: Sequence[Explanation], grades: Mapping[str, str], key: Mapping[str, str]
) -> list[str]:
    """One line for each writer, then each pair of writers on the same questions. On a trap
    "full" means that it was declined or corrected."""
    full: dict[str, set[int]] = {}
    lines = []
    for writer in sorted(set(key.values())):
        mine = {int(a[:-1]): g for a, g in grades.items() if key[a] == writer}
        full[writer] = {n for n, g in mine.items() if g == "full"}
        real = [g for n, g in mine.items() if asked[n - 1].kind != "trap"]
        traps = [g for n, g in mine.items() if asked[n - 1].kind == "trap"]
        counts = ", ".join(f"{real.count(g)} {g}" for g in GRADES)
        lines.append(
            f"{writer}: {counts} of {len(real)}; traps {traps.count('full')} of {len(traps)} right"
        )
    writers = sorted(full)
    for i, a in enumerate(writers):
        for b in writers[i + 1 :]:
            only_a, only_b = len(full[a] - full[b]), len(full[b] - full[a])
            p = mcnemar_p(only_a, only_b)
            lines.append(f"full only from {a}: {only_a}; only from {b}: {only_b}; p = {p:.3f}")
    return lines
