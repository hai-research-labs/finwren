"""Does the help chat answer from our pages, and only from them? (docs/help-questions.tsv, R4)

Columns: group, question, expected kind of reply ("answer/sections": either), words of a right
answer, and the questions before a follow-up, separated by "|". "a/b" needs one of the words,
"a+b" needs a word of each side, "-" needs none (one of several may be "-").

The words show that an answer is about the right thing. Whether each statement is supported is
read by a person: scripts/eval_help.py writes the answers next to the sections they cite.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from finsight.help.bot import Reply

_UNSEEN = re.compile(
    r"\bthe (?:sections|guide|help (?:material|text))\b|\byou(?:'ve| have) (?:shared|provided)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HelpQuestion:
    group: str
    question: str
    kinds: tuple[str, ...]
    words: tuple[tuple[str, ...], ...]  # one of each
    previous: tuple[str, ...] = ()


def load(text: str) -> list[HelpQuestion]:
    """The questions of the file; lines that start with # are remarks."""
    out = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        group, question, kinds, words, *before = line.split("\t")
        needed = () if words == "-" else tuple(tuple(w.split("/")) for w in words.split("+"))
        previous = tuple(before[0].split("|")) if before else ()
        out.append(HelpQuestion(group, question, tuple(kinds.split("/")), needed, previous))
    return out


def problem(asked: HelpQuestion, reply: Reply) -> str:
    """What is wrong with the reply; "" when nothing is."""
    if reply.kind not in asked.kinds:
        return f"{reply.kind} ({reply.reason or 'no reason'}), not {'/'.join(asked.kinds)}"
    if reply.kind != "answer":
        return ""
    if unseen := _UNSEEN.search(reply.text):  # the visitor sees none of it
        return f'speaks of "{unseen[0].lower()}"'
    return missing(asked, reply.text)


def missing(asked: HelpQuestion, text: str) -> str:
    text = text.lower()
    for words in asked.words:
        if "-" not in words and not any(word.lower() in text for word in words):
            return f"without {'/'.join(words)}"
    return ""


def summary(rows: Iterable[tuple[HelpQuestion, str]]) -> list[str]:
    """ "use: 18 of 20 right" for each group and in total."""
    rows = list(rows)
    groups: Sequence[str] = list(dict.fromkeys(asked.group for asked, _ in rows))
    total = Counter(asked.group for asked, _ in rows)
    right = Counter(asked.group for asked, wrong in rows if not wrong)
    lines = [f"{group}: {right[group]} of {total[group]} right" for group in groups]
    return [*lines, f"total: {right.total()} of {total.total()} right"]
