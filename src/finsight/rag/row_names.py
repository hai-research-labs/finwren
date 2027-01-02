"""Finds the passages whose tables have a row named as the question asks.

The search counts words over a whole passage. "Inside steel shipments" is one row of a long
passage, while other passages of the same report say "steel" and "shipments" many times, so
the row that answers the question can stay out of the few passages the model reads. Here
only the names of the rows are compared with the question.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache

from finsight.rag.index import Chunk

Words = frozenset[str]

# Words that say nothing about which row is meant.
_FILLER_TEXT = """
    a an the of in on at as by for to from and or is are was were be been do does did has have had
    what whats how much many which please tell give show me it its their they fiscal fy year years
    end total annual full report reports reported company amount number usd dollars million millions
    billion billions s under part table adjusted results
"""
_FILLER = frozenset(_FILLER_TEXT.split())
_YEAR = re.compile(r"(?:19|20)\d\d")
# "(a)", "(3)" and "(in thousands)" after a name, and trademark signs, are no part of it.
_NOTE = re.compile(r"\((?:[a-z\d]|in [^)]*)\)|[\u00ae\u2122]")
_US = re.compile(r"\bu\. ?s\.(?: ?a\.)?")
_FIGURE = re.compile(r"\(?-?\$?\s*\(?-?\d[\d,]*(?:\.\d+)?\)?\s*%?\)?")
_MIN_WORDS = 2  # "sales" alone names rows in every other table


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def name_words(text: str) -> Words:
    """The words that tell one row from another: "Room nights (in millions)" -> room, night."""
    found = re.findall(r"[a-z0-9&]+", _NOTE.sub(" ", _US.sub("us", text.lower())))
    return frozenset(_singular(w) for w in found if w not in _FILLER and not _YEAR.fullmatch(w))


@lru_cache(maxsize=8192)
def row_names(passage: str) -> frozenset[Words]:
    """The names of the rows with two figures or more. A line of a table of contents has one."""
    names = set()
    for line in passage.split("\n"):
        first, *cells = (cell.strip() for cell in line.split("|"))
        if sum(_FIGURE.fullmatch(cell) is not None for cell in cells) >= 2:
            names.add(name_words(first))
    return frozenset(names - {frozenset()})


def passages_with_row(question: str, report: Sequence[Chunk]) -> list[Chunk]:
    """The passages of a report that have the row asked for; none when no name fits.

    `question` without the company's name. The longest name whose words are all in the question
    wins: "net sales to outside customers" before "net sales". Without one, a name that holds
    every word of the question counts: "restaurant margin" for "Company restaurant margin"."""
    asked = name_words(question)
    if len(asked) < _MIN_WORDS:
        return []
    names = [(chunk, row_names(chunk.text)) for chunk in report]
    sizes = [len(n) for _, rows in names for n in rows if n <= asked and len(n) >= _MIN_WORDS]
    if sizes:
        longest = max(sizes)
        return [c for c, rows in names if any(n <= asked and len(n) == longest for n in rows)]
    return [c for c, rows in names if any(asked < n for n in rows)]
