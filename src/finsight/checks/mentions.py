"""Names in a question that a report does not mention.

"What was Boeing's revenue on Mars in 2022?" cannot be answered from a report without the word
"Mars". The words of a name are looked up in the text, so the model is not needed for this.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

_ASIDE = re.compile(r"\([^)]*\)")  # "(formerly known as Square)" explains, and names nothing
_QUOTED = re.compile(r"[\"\u201c]([^\"\u201c\u201d]{3,80})[\"\u201d]")
_SENTENCE = re.compile(r"(?<=[.?!:;])\s+|\n+")
_WORD = re.compile(r"[^\W\d_][\w'\u2019-]*")
# A capital letter here does not make a name.
_COMMON_WORDS = """
    january february march april may june july august september october november december
    form item items part note notes section report reports annual inc corp corporation company
    the and for from with not i i'm i've i'd what which who how when where why is are was were
    did does do can could please tell give show compare fiscal year quarter usd dollars million
    billion thousand non-gaap
"""
_COMMON = frozenset(_COMMON_WORDS.split())
# Ordinary words of business: a report can use another one, "paid memberships" for "Subscribers".
# They can be a part of a name ("Jordan Brand"), but not a name alone.
_BUSINESS_WORDS = """
    revenue revenues sales income profit profits loss losses margin margins earnings cash debt
    assets liabilities equity inventory inventories expense expenses cost costs dividend dividends
    tax taxes interest goodwill backlog capital expenditures buyback buybacks turnover growth
    gross net operating total average free flow ratio return balance statement segment segments
    subscriber subscribers customer customers member members user users employee employees
    headcount workforce store stores shop shops product products service services brand brands
    price prices share shares stock shareholder shareholders investor investors competitor
    competitors supplier suppliers partner partners risk risks strategy lawsuit lawsuits
    acquisition acquisitions merger layoffs ceo cfo management board business market markets
"""
_BUSINESS = frozenset(_BUSINESS_WORDS.split())
# "What Was Boeing's Backlog In 2022?" has capitals everywhere, so they say nothing.
_TITLE = re.compile(r"(?<!^)\b(?:Was|Were|Is|Are|In|Of|For|On|To|Did|Does|By|From)\b")


def _is_name(word: str) -> bool:
    """ "Mars", "iPhone" and "Asia-Pacific", but not "EBITDA": the report may write a short
    form in full."""
    letters = _stem(word)
    return not letters.isupper() and letters != letters.lower() and letters.lower() not in _COMMON


def _stem(word: str) -> str:
    return re.sub(r"['\u2019]s?$", "", word)


def names_in(question: str) -> list[str]:
    """The names in a question from which the company's own name was taken out: quoted words,
    and words with a capital inside a sentence. Neighbours are one name: "Jordan Brand"."""
    question = _ASIDE.sub(" ", question)
    quotes = [quoted.strip(" ,.?!") for quoted in _QUOTED.findall(question)]
    names: list[str] = []
    for sentence in _SENTENCE.split(_QUOTED.sub(" , ", question)):
        words = list(_WORD.finditer(sentence))
        if _TITLE.search(sentence.strip()):
            continue
        end = -1
        for word in words[1:]:
            if not _is_name(word[0]):
                continue
            if sentence[end : word.start()] == " " and end > 0:
                names[-1] += f" {_stem(word[0])}"
            else:
                names.append(_stem(word[0]))
            end = word.end()
    names = [n for n in names if not set(n.lower().split()) <= _BUSINESS]
    return list(dict.fromkeys(quotes + names))


def _pattern(word: str) -> str:
    """Also other forms of a longer word: "European" for "Europe", "Japanese" for "Japan"."""
    word = _stem(word).lower()
    if len(word) <= 4:
        return rf"(?<!\w){re.escape(word)}s?(?!\w)"
    return rf"(?<!\w){re.escape(word[: max(4, len(word) - 3)])}"


def _in_other_spelling(name: str) -> str:
    """Signs and spaces between the letters do not count: "Ecommerce" for "e-commerce",
    "Sams Club" for "Sam's Club", "Cardmember" for "Card Member"."""
    letters = re.findall(r"[^\W_]", _stem(name).lower())
    if len(letters) < 6:
        return r"(?!)"  # too short to be sure: matches nothing
    return r"(?<![^\W_])" + r"['\u2019\- ]?".join(map(re.escape, letters))


def not_mentioned(names: Iterable[str], texts: Sequence[str]) -> list[str]:
    """The names with a word that stands in none of the texts."""
    text = "\n".join(texts).lower()
    return [
        name
        for name in names
        if any(not re.search(_pattern(word), text) for word in _WORD.findall(name))
        and not re.search(_in_other_spelling(name), text)
    ]
