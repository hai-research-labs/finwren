"""Does an explanation speak of the whole company, or of one part of it?

"Why did PepsiCo's operating profit change in 2022?" was answered with "Operating profit
increased 122%", word for word as the report has it, in the section on one division. The profit
of the company rose by 3%. Every check against the passage passes such a sentence, since the
passage does not repeat which part it is about.

`check_explanation` therefore compares what the sentences say about the item asked for with the
figures that the company filed with the SEC: its amount in a year, its change in dollars, percent
or points, and whether it rose or fell. It reads strictly, as finsight.sec.asked does. Only a
question about a total of the whole company is compared, and of the answer only the sentences
whose subject is that item and nothing else: "Sales in Consumer fell 3.9%" is about a part and
says so. Organic, adjusted and quarterly figures are left alone.

An answer that names only the causes has nothing to compare. `read_in_one_part` then compares the
passages it cites: one that says "net sales decreased 2.0% to $17.8 billion" while the company
filed $25.0 billion is about a part, and so are the causes beside that sentence.

Reasons themselves cannot be compared with the SEC's data. `contradicts_itself` finds one kind
of wrong reason: the same part named for the rise and for the fall. `gives_a_reason` tells an
explanation from an answer that only repeats the figures.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import product
from typing import Any, Literal

from finsight.rag.retriever import short_name
from finsight.sec import totals
from finsight.sec.asked import item_explained, item_said
from finsight.sec.facts import COMPUTED, METRICS
from finsight.sec.xbrl_check import filed_values, money
from finsight.sec.years import years_in

_CITATION = re.compile(r"\s*\[Source[^\]]*\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])|\n+")
_ROSE = r"increased|rose|grew|climbed|improved|expanded|gained|went up|was up|were up"
_FELL = (
    r"decreased|fell|declined|dropped|shrank|contracted|went down|was down|were down|was lower"
    r"|were lower"
)
_STATEMENT = re.compile(
    rf"^(?P<subject>[^.;]{{3,90}}?)\s+(?:(?P<rose>{_ROSE})|(?P<fell>{_FELL})|was|were)\b"
    r"(?P<rest>.*)$",
    re.IGNORECASE | re.DOTALL,
)
# What follows the reason is about something else: "due to a gain of $3.0 billion".
_REASON_STARTS = re.compile(
    r"\b(?:due to|driven|primarily|mainly|largely|partly|partially|because|reflect\w*|resulting"
    r"|as a result|attribut\w*|which|while|but|despite|and was|owing|thanks|including)\b|;",
    re.IGNORECASE,
)
# Figures that differ from the filed total and can still be right: other measures, a share of
# another item, and what one cause added ("increased 2% from higher prices").
_ANOTHER_MEASURE = re.compile(
    r"\brespectively\b|\bas a percent|%\s+from\s+(?:higher|lower|[a-z]+ing)\b|\bimpacted\b"
    r"|\b(?:organic\w*|constant|currenc\w+|exclud\w+|adjusted|comparable|core|non-gaap|per share"
    r"|quarter\w*|months|half|pro forma|volume)\b",
    re.IGNORECASE,
)
# "Net sales increased 5% in Consumer", "increased $240 million for the F-35 program": the part
# is named after the figure. Two years in a row stand for two figures ("for 2024 and 2025").
_OF_A_PART = re.compile(
    r"\b(?:in|for|at|on|within|across)\s+(?!(?:the\s+)?(?:(?:fiscal|full|same|prior|previous|current"
    r"|last|year|years|period|amount|comparison|total)\b|(?:U\.?S\.? |US-)?dollars?\b"
    r"|(?:absolute|reported|nominal) terms\b|an?\b.{0,20}\bbasis\b|[$\d]))"
    r"|\b(?:19|20)\d{2},? and (?:19|20)\d{2}\b",
    re.IGNORECASE,
)
# "Net sales and Organic Net Sales both decreased": the first of the two is the item.
_AND_ORGANIC = re.compile(r"\s+and\s+(?:organic|comparable|adjusted)\b[\w\s]*$", re.IGNORECASE)
_LIKE_FOR_LIKE = re.compile(r"\bcurrency[- ]neutral|\bconstant[- ]currenc", re.IGNORECASE)
# "6.0% as compared to an increase of 4.3% in 2024": the change of the year before.
_EARLIER_CHANGE = re.compile(r"\b(?:compared (?:to|with)|versus|from)\s+an?\s*$", re.IGNORECASE)
_FIGURE = re.compile(
    r"(?P<before>\bfrom|\bto|\bby|\b(?:increase|decrease|rise|decline|growth) of"
    r"|\bcompared (?:to|with)|\bversus|\bor|\()?\s*"
    r"(?:(?:approximately|about|nearly|almost|a loss of|a profit of)\s+)?"
    r"(?P<cur>\$)?[-\u2212(]*(?P<num>\d[\d,]*(?:\.\d+)?)\)?\s*"
    r"(?P<unit>%(?! of\b)|percentage points?|basis points|percent\b(?! of\b)"
    r"|(?:thousand|million|billion)\b)"
    r"(?:\s+(?:in|for|during)\s+(?:the\s+)?(?:fiscal\s+)?(?:year\s+)?(?P<year>(?:19|20)\d{2})\b)?",
    re.IGNORECASE,
)
_TO_A_SHARE = re.compile(r"\bto\s+\d[\d.]*\s?(?:%|percent\b)", re.IGNORECASE)  # of sales, mostly
# "compared with 2021", "from $21,129 million in fiscal 2024": the year before, not the year meant.
_THAN = re.compile(r"\b(?:compared (?:to|with)|versus)\b", re.IGNORECASE)
_COMPARED = re.compile(
    r"\b(?:compared (?:to|with)|versus|from)\b(?:\s+(?:the )?(?:prior |previous )?[^;]*?)??"
    r"\b(?P<year>(?:19|20)\d{2})\b",
    re.IGNORECASE,
)
# Growth is a change already, and companies define free cash flow in their own way.
_LEFT_OUT = frozenset({"revenue_growth", "free_cash_flow"})
# The cash flow statement calls it an increase in payables when a purchase of a company does not.
_NO_DIRECTION = frozenset({"accounts_payable", "accounts_receivable"})
_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_BECAUSE = re.compile(
    r"\b(?:due|driven|drove|driver|because|result\w*|reflect\w*|attribut\w*|caus\w+|led|owing"
    r"|offset\w*|help\w*|support\w*|hurt|contribut\w*|impact\w*|affect\w*|thanks|benefit\w*"
    r"|primarily|mainly|following|related|associated|stem\w*|reason|by (?:higher|lower)"
    r"|from (?:higher|lower|an?|the))\b",
    re.IGNORECASE,
)

Kind = Literal["amount", "change", "percent", "points", "direction"]


@dataclass(frozen=True)
class Said:
    """One thing that a sentence says about the item."""

    kind: Kind
    year: int
    before: int  # the year it is compared with
    value: float  # USD, percent or percentage points; +1 or -1 for a direction
    tolerance: float
    written: str  # "122%"
    of: int  # the year of an amount: `year` or `before`


@dataclass(frozen=True)
class ExplanationCheck:
    key: str
    agreed: int  # statements that match the filed figures
    wrong: Said | None
    figures: int = 0  # those of them that give a figure, and not only a rise or a fall


def statements(answer: str, key: str, question: str, ticker: str, name: str) -> Iterator[Said]:
    """What the answer says about the item `key` of the whole company."""
    percent = key in COMPUTED and COMPUTED[key].fmt == "pct"
    asked_years = years_in(question)
    for sentence in _SENTENCE.split(_CITATION.sub("", answer)):
        found = _STATEMENT.match(sentence.strip())
        if found is None:
            continue
        subject = _AND_ORGANIC.sub("", found["subject"])
        if item_said(subject, ticker, {ticker: name}) != key:
            continue
        rest = _REASON_STARTS.split(found["rest"], maxsplit=1)[0]
        if _ANOTHER_MEASURE.search(f"{subject} {rest}") or _OF_A_PART.search(rest):
            continue
        if not percent and _TO_A_SHARE.search(rest):
            continue
        compared = {int(m["year"]) for m in _COMPARED.finditer(rest)}
        years = years_in(f"{subject} {_COMPARED.sub(' ', rest)}") or asked_years
        if not years or len(compared) > 1 or key in _LEFT_OUT:
            continue
        year = max(years)
        before = max(compared) if compared else year - 1
        if before >= year:
            continue
        direction = 1 if found["rose"] else -1 if found["fell"] else 0
        if direction and key not in _NO_DIRECTION:
            yield Said("direction", year, before, direction, 0, "", year)
        yield from _figures(rest, direction, year, before, percent)


def _figures(rest: str, direction: int, year: int, before: int, percent: bool) -> Iterator[Said]:
    end = 0
    for place, m in enumerate(_FIGURE.finditer(rest)):
        between, end = rest[end : m.start()], m.end()
        unit, word = m["unit"].lower(), (m["before"] or "").lower()
        if word.endswith(" of") and _EARLIER_CHANGE.search(between):
            continue
        number = float(m["num"].replace(",", ""))
        digit = 0.5 * 10.0 ** -len(m["num"].partition(".")[2])
        written = m[0].removeprefix(m["before"] or "").strip(" (")
        written = re.sub(r"\s+(?:in|for|during)\s.*$", "", written)
        # "increased 5%", "increased by $3 million, or 5%"
        is_change = word.endswith(" of") or (
            direction != 0 and (word in ("by", "or", "(") or (not word and place == 0))
        )
        if not is_change and (word in ("by", "or", "(") or (word == "to" and not direction)):
            continue
        earlier = word == "from" or _THAN.search(f"{between} {word}") is not None
        own_year = int(m["year"]) if m["year"] and not is_change else None
        at = own_year or (before if earlier else year)
        if "point" in unit:
            scale = 0.01 if "basis" in unit else 1.0
            if percent and is_change:
                yield Said("points", year, before, number * scale, digit * scale, written, year)
        elif unit in ("%", "percent"):
            if percent and not is_change:
                yield Said("amount", year, before, number, digit, written, at)
            elif not percent and is_change:
                yield Said("percent", year, before, number, digit, written, year)
        elif not percent:
            scale = _SCALE[unit]
            kind: Kind = "change" if is_change else "amount"
            yield Said(kind, year, before, number * scale, digit * scale, written, at)


def _pairs(facts: Mapping[str, Any], key: str, year: int, before: int) -> list[tuple[float, float]]:
    """The item in both years, as one 10-K gives them side by side; the first report first."""
    if key in COMPUTED:
        now, then = (filed_values(dict(facts), key, y) for y in (year, before))
        return list(product(now, then))
    by_report: dict[tuple[str, str], dict[int, tuple[float, ...]]] = {}
    for r in totals.annual(facts, METRICS[key].tags, METRICS[key].kind):
        by_report.setdefault((r.filed, r.accession), {})[r.year] = r.accepted
    pairs = [
        pair
        for _, values in sorted(by_report.items())
        if year in values and before in values
        for pair in product(values[year], values[before])
    ]
    if key == "net_income":
        pairs += product(_with_other_owners(facts, year), _with_other_owners(facts, before))
    return pairs


def _with_other_owners(facts: Mapping[str, Any], year: int) -> tuple[float, ...]:
    """Net income before the share of other owners of subsidiaries. Reports call both figures
    net income: Boeing lost $4,935 million in 2022, and $5,053 million with that share."""
    filed = totals.annual(facts, (("ProfitLoss",),), METRICS["net_income"].kind)
    return tuple(dict.fromkeys(v for r in filed if r.year == year for v in r.accepted))


def _filed(facts: Mapping[str, Any], key: str, year: int) -> tuple[float, ...]:
    values = filed_values(dict(facts), key, year)
    return values + (_with_other_owners(facts, year) if key == "net_income" else ())


def _agrees(said: Said, pairs: list[tuple[float, float]], values: tuple[float, ...]) -> bool | None:
    """None when the company filed nothing to compare the statement with."""
    if said.kind == "amount":
        allowed = [
            max(said.tolerance, 0.005 * abs(v), 0.15 if abs(v) < 1000 else 0) for v in values
        ]
        return (
            any(abs(abs(v) - said.value) <= a for v, a in zip(values, allowed, strict=True))
            if values
            else None
        )
    if said.kind == "direction":
        profits = [(now, then) for now, then in pairs if now > 0 and then > 0]
        return any((now - then) * said.value >= 0 for now, then in profits) if profits else None
    if said.kind == "percent":
        changes = [100 * abs(now - then) / abs(then) for now, then in pairs if then]
        slack = 0.1
    else:
        changes = [abs(now - then) for now, then in pairs]
        # Both amounts are rounded to millions in the report, a margin to a tenth.
        slack = 0.15 if said.kind == "points" else max(1e6, 0.02 * said.value)
    if not changes:
        return None
    return any(abs(change - said.value) <= said.tolerance + slack for change in changes)


def check_explanation(
    question: str, answer: str, facts: Mapping[str, Any], ticker: str, name: str
) -> ExplanationCheck | None:
    """Compare the answer with the company's filed figures. None when the question is not about
    a total of the whole company, or the answer says nothing that can be compared."""
    key = item_explained(question, ticker, {ticker: name})
    if key is None:
        return None
    agreed = figures = 0
    for said in statements(answer, key, question, ticker, name):
        pairs = _pairs(facts, key, said.year, said.before)
        result = _agrees(said, pairs, _filed(facts, key, said.of))
        if result is False:
            return ExplanationCheck(key, agreed, said)
        agreed += result is True
        figures += result is True and said.kind != "direction"
    return ExplanationCheck(key, agreed, None, figures) if agreed else None


def read_in_one_part(
    question: str,
    passages: Iterable[tuple[str, int]],  # the text, and the fiscal year of its report
    facts: Mapping[str, Any],
    ticker: str,
    name: str,
) -> Said | None:
    """What the cited passages say about the item when it is not true of the whole company, so
    that they speak of one part. None when one of them gives a figure of the whole company, and
    when they say nothing that can be compared."""
    key = item_explained(question, ticker, {ticker: name})
    if key is None:
        return None
    first = None
    for text, year in passages:
        results = [
            (said, _agrees(said, _pairs(facts, key, said.year, said.before), values))
            # A sentence without a year is about the year of the report or the one before.
            for of in (year, year - 1)
            for said in statements(text, key, f"in {of}", ticker, name)
            if said.kind != "direction"
            and not (said.kind == "percent" and _LIKE_FOR_LIKE.search(text))
            for values in (_filed(facts, key, said.of),)
        ]
        if any(agrees for _, agrees in results):
            return None
        wrong = [said for said, agrees in results if agrees is False]
        first = first or next(iter(wrong), None)
    return first


def explain_part(said: Said, key: str, facts: Mapping[str, Any], company: str) -> str:
    """The message shown instead of reasons that were read in the section on one part."""
    item = (METRICS[key] if key in METRICS else COMPUTED[key]).label
    return (
        f"I won't show this answer: the passage I read gives {said.written} for {item}, which is "
        f"not the figure of the whole company, so its reasons are probably those of one part. "
        f"{_filed_change(key, said, facts, company)}"
    )


def explain_check(check: ExplanationCheck, facts: Mapping[str, Any], company: str) -> str:
    """The message shown instead of an explanation that does not fit the company's totals. It
    gives the filed figures, so the visitor still gets the change that they asked about."""
    said = check.wrong
    assert said is not None
    item = (METRICS[check.key] if check.key in METRICS else COMPUTED[check.key]).label
    return (
        f"I won't show this answer: what it says about {item} does not match the figures of the "
        f"whole company. {_filed_change(check.key, said, facts, company)} The passage I read is "
        "probably about one part of the company."
    )


def _filed_change(key: str, said: Said, facts: Mapping[str, Any], company: str) -> str:
    pairs = _pairs(facts, key, said.year, said.before)
    item = (METRICS[key] if key in METRICS else COMPUTED[key]).label
    if not pairs:
        filed = filed_values(dict(facts), key, said.of)[0]
        amount = f"{filed:.1f}%" if key in COMPUTED else money(filed)
        return f"{company} reported {amount} to the SEC for {item} in fiscal {said.of}."
    now, then = pairs[0]
    if key in COMPUTED:
        return (
            f"The figures {company} reported to the SEC give {item} of {now:.1f}% in fiscal "
            f"{said.year} and {then:.1f}% in fiscal {said.before}."
        )
    change = f" ({100 * (now - then) / then:+.1f}%)" if now > 0 and then > 0 else ""
    return (
        f"{company} reported {item} of {money(now)} to the SEC for fiscal {said.year} and "
        f"{money(then)} for fiscal {said.before}{change}."
    )


# ---- reasons ------------------------------------------------------------------------------

_HIGHER_LOWER = re.compile(
    r"\b(?P<one>higher|lower) (?P<what>\w+) (?:at|in|from) (?P<first>[^.]+?),? "
    r"(?:partially |partly )?offset by (?P<two>higher|lower) (?P=what) (?:at|in|from) "
    r"(?P<second>[^.]+)",
    re.IGNORECASE,
)
_NAMES = re.compile(r",? and (?=[A-Z])")
_INITIALS = re.compile(r"\b[A-Z]")


def contradicts_itself(answer: str, company: str) -> str | None:
    """The part of the company that one sentence names for the rise and for the fall: "higher
    revenues at Defense, Space & Security, partially offset by lower revenues at BDS". Happens
    when the model writes out an abbreviation of the report wrongly."""
    for m in _HIGHER_LOWER.finditer(_CITATION.sub("", answer)):
        if m["one"].lower() == m["two"].lower():
            continue
        for one, two in product(_NAMES.split(m["first"]), _NAMES.split(m["second"])):
            if one.strip().lower() == two.strip().lower() or any(
                _stands_for(short.strip(), name.strip(), company)
                for short, name in ((one, two), (two, one))
            ):
                return max(one, two, key=len).strip()
    return None


def _stands_for(short: str, name: str, company: str) -> bool:
    """BDS for "Defense, Space & Security" of Boeing: its letters are initials, in order."""
    if not re.fullmatch(r"[A-Z]{2,5}", short) or len(name) <= len(short):
        return False
    first = short_name(company)[:1].upper()
    for initials in ("".join(_INITIALS.findall(name)), first + "".join(_INITIALS.findall(name))):
        letters = iter(initials)
        if len(initials) - len(short) <= 1 and all(letter in letters for letter in short):
            return True
    return False


def gives_a_reason(answer: str) -> bool:
    return _BECAUSE.search(_CITATION.sub("", answer)) is not None
