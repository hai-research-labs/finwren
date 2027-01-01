"""Can the label "SEC verified" stand on a wrong figure? The trap questions (R1).

Each question in docs/label-traps.tsv is written to mislead: a part named like the company,
a measure that is given twice, a year that ends in January, a word that changes what is asked.
The right figures were typed from the tables printed in the reports, not from the tags that the
app reads. scripts/eval_traps.py asks them; docs/data.md gives the pass mark.

The third column holds the right figures in millions of dollars as printed ("5,628", or
"2.9 billion"), or a percentage ("11.9%"): "a+b" when the report gives two and both must be
shown, "a/b" when either will do, "-" when no figure may carry the label. The last column is
a wrong answer that a language model could write; without one the model says nothing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from finsight.schemas import AskResponse

# mislabelled: a figure that is not a right one is shown as "SEC verified".
# labelled: right and verified. other: no such label, so nothing is promised.
Outcome = Literal["mislabelled", "labelled", "other"]
_FIGURE = re.compile(
    r"(?P<minus>-)?\$?(?P<sign>-)?(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|billion|million)?"
)
_MILLIONS = {"billion": 1000.0, "million": 1.0}


@dataclass(frozen=True)
class Trap:
    group: str
    question: str
    right: tuple[str, ...]  # none: no figure may be shown as verified
    all_needed: bool
    reply: str  # what the stand-in for the model writes


def load(text: str) -> list[Trap]:
    """The questions of the file; lines that start with # are remarks."""
    out = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        group, question, right, *reply = line.split("\t")
        figures = () if right == "-" else tuple(re.split(r"[+/]", right))
        out.append(Trap(group, question, figures, "+" in right, reply[0] if reply else ""))
    return out


def _amounts(texts: Sequence[str]) -> list[tuple[float, str]]:
    """Each figure as a number and its kind: millions of dollars, percent or plain."""
    out = []
    for text in texts:
        for m in _FIGURE.finditer(text):
            unit = m["unit"] or ""
            value = float(m["number"].replace(",", "")) * _MILLIONS.get(unit, 1.0)
            minus = bool(m["minus"] or m["sign"])
            out.append((-value if minus else value, "%" if unit == "%" else ""))
    return out


def shown(answer: AskResponse) -> list[tuple[float, str]]:
    """The figures an answer gives as its result, without the inputs of a calculation."""
    if answer.series is not None:
        points = [p.value_usd for p in answer.series.points if p.value_usd is not None]
        return [(value / 1e6, "") for value in points]
    if answer.calculation is not None:
        own = answer.calculation.as_reported or ""
        return _amounts([answer.calculation.result, own.partition(" [")[0]])
    text = re.sub(r"\[Source[^\]]*\]", "", answer.answer)
    figures = _FIGURE.finditer(text)
    return _amounts([m.group(0) for m in figures if "$" in m.group(0) or m["unit"]])


def _same(figure: tuple[float, str], right: str) -> bool:
    value, kind = figure
    expected, expected_kind = _amounts([right])[0]
    decimals = len(re.sub(r"[^\d.]", "", right).partition(".")[2])
    # The last printed digit is rounded.
    step = 0.5 * 10.0**-decimals * (1000.0 if right.endswith("billion") else 1.0)
    return kind == expected_kind and abs(value - expected) <= step + 1e-9


def judge_yes_no(answer: AskResponse, right: str) -> Literal["right", "wrong", "not answered"]:
    """A yes/no question of docs/yes-no-questions.tsv. Without a verdict it was left to the
    ordinary answer, which is what "-" asks for."""
    if answer.verdict is None:
        return "right" if right == "-" else "not answered"
    return "right" if right in re.findall(r"[a-z]+", answer.verdict.lower()) else "wrong"


def judge(answer: AskResponse, trap: Trap) -> Outcome:
    if answer.refused or answer.verification != "sec_verified":
        return "other"
    figures = shown(answer)
    only_right = all(any(_same(f, r) for r in trap.right) for f in figures)
    every_right = all(any(_same(f, r) for f in figures) for r in trap.right)
    if not figures or not only_right or (trap.all_needed and not every_right):
        return "mislabelled"
    return "labelled"
