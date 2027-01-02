"""Yes/no questions about standard figures: "Is Boeing's gross margin improving?".

A small model declines such questions, or gives the figure and forgets to answer. What they
need is a comparison, so this is done here: the words that ask for a judgment are taken away,
finsight.sec.formulas or finsight.sec.asked must read all the rest as one standard item, and
the filed figures decide.

Only judgments that figures settle are made: up or down, above or below zero, the largest of
three cash flows, and a liquidity ratio against its usual mark of 1. "Is it a good company?" or
"Is it capital-intensive?" are opinions and are left to the report.

Both years come from one 10-K. After a company sells a business, its next report restates the
year before; compared with the figure first reported, growing sales would look like a fall.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal

from finsight.schemas import CalculationInfo
from finsight.sec.asked import asked_item
from finsight.sec.facts import METRICS
from finsight.sec.formulas import EACH_YEAR, OPERAND, Query, Unit, evaluate_with, read
from finsight.sec.ratios import Result, calculation_info, written
from finsight.sec.years import YEAR, in_full, is_a_range, several_years, since, years_in

Claim = Literal["up", "down", "better", "worse", "changed"]

_FLAGS = re.IGNORECASE
_OPENER = r"(?:does|do|did|is|are|was|were|has|have|had)"
_YES_NO = re.compile(rf"^(?:(?:and|so|ok|okay|hi|hey|please|then)[, ]+)*{_OPENER}\b", _FLAGS)
_MOVES: tuple[tuple[str, Claim], ...] = (
    (r"improv(?:e|es|ed|ing)|(?:get(?:s|ting)? |got )?(?:better|healthier|stronger)", "better"),
    (r"worsen(?:s|ed|ing)?|deteriorat(?:e|es|ed|ing)"
     r"|(?:get(?:s|ting)? |got )?(?:worse|weaker)", "worse"),
    (r"increas(?:e|es|ed|ing)|gr[eo]w(?:s|n|ing)?|r[io]se[ns]?|rising|higher|(?:go|went|gone|going)"
     r" up|up|expand(?:s|ed|ing)?|climb(?:s|ed|ing)?", "up"),
    (r"decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|f[ae]ll(?:s|en|ing)?|dropp?(?:s|ed|ing)?|lower"
     r"|shr[aiu]nk(?:s|ing)?|(?:go|went|gone|going) down|down|reduc(?:e|es|ed|ing)", "down"),
)  # fmt: skip
_MOVE = re.compile("|".join(rf"\b(?P<{claim}>{words})\b" for words, claim in _MOVES), _FLAGS)
_CHANGED = re.compile(
    r"^how (?:much )?(?:has|have|did) (?P<item>.+?) chang(?:e|ed)\b(?P<rest>.*)$"
    r"|^how (?:does|did|do) (?P<item2>.+?) compare\b(?P<rest2>.*)$",
    _FLAGS,
)
# "Revenue growth since 2018", "by how much has revenue fallen since 2018": no yes or no is
# asked, but the same comparison. "Average growth" and "growth in each year" are other figures.
_BY_HOW_MUCH = re.compile(
    r"^(?:(?:and|so|ok|okay)[, ]+)*(?:by )?how (?:much|far|fast) (?:has|have|did|is|are) ", _FLAGS
)
_SIZE_OF_MOVE = re.compile(
    r"(?<!average )(?<!annual )(?<!yearly )(?<!mean )"
    r"\b(?:(?:the|total|overall|cumulative|percent(?:age)?|%) )*"
    r"(?:growth(?: rate)?|change|increase|decrease|decline|drop|fall|rise|reduction)"
    r"(?: (?:in|of)(?: the)?)?\b(?! in each)",
    _FLAGS,
)
# "annual revenue growth" can be the growth of each year or the average one, not the total.
_A_YEAR = re.compile(r"\b(?:annual|yearly|average|mean)\b(?! reports?\b)", _FLAGS)
_IN_PERCENT = re.compile(r"(?: in)? (?:percent(?:age)?(?: terms)?|%)(?=[ ?.]|$)", _FLAGS)
_COMPARED = re.compile(
    r"\b(?:compared (?:to|with)|relative to|versus|vs\.?|than|against|from the (?:prior|previous)"
    r" year|(?:over|on|than|from) (?:the )?(?:prior|previous|last) year|year[- ](?:over|on)[- ]year"
    r"|yoy|or not)\b",
    _FLAGS,
)
# "since 2018", "than in 2018", "2018 to now": the year is where the comparison starts.
_START = re.compile(
    r"\b(?:since|than|from|versus|vs\.?|against|relative to|compared? (?:to|with))"
    r" (?:(?:the|it|they|was|were|is|did|back|in|at|end|of|fiscal|year|fy) )*"
    r"(?P<year>(?:19|20)\d{2})\b"
    r"|\b(?P<year2>(?:19|20)\d{2}) ?(?:to|until|till|through|-|\u2013)"
    r" ?(?:now|today|date|present)\b",
    _FLAGS,
)
# With these a year is neither the year asked about nor where a comparison starts.
_ELSEWHERE = re.compile(
    r"\b(?:before|after|until|till|through|by|as in|past|beyond|prior to|up to)"
    r" (?:(?:the|end|of|fiscal|year|fy) )*(?:19|20)\d{2}\b",
    _FLAGS,
)
_FY = re.compile(r"\bfy\s?(?=(?:19|20)\d{2}\b)", _FLAGS)
# A word of comparison that stands by neither a year nor "the year before": "since at least 2018".
_LEFT_OPEN = re.compile(
    r"\b(?:since|than|versus|vs\.?|against|relative to|compared? (?:to|with))(?!\w)"
    r"(?! (?:the |its )?(?:prior|previous|last|preceding|year before)\b)",
    _FLAGS,
)
_EACH = re.compile(
    r"\b(?:19|20)\d{2} ?(?:,|&|and|or)(?: (?:in|or|and|fiscal|year))* ?(?:19|20)\d{2}", _FLAGS
)
_OVER = re.compile(r"\b(?:over|(?<!based )on) (?:(?:the|fiscal|year|fy) )*(?:19|20)\d{2}\b", _FLAGS)
_NOW = re.compile(r"\b(?:(?:to|until|till|through|up to|as of) )?(?:now|today|to date)\b", _FLAGS)
# "Less profitable" compares with a year that is not named, and "less" alone is read as a minus.
_MORE_OR_LESS = re.compile(r"\b(?:more|less|most|least|fewer|minus|as profitable)\b", _FLAGS)
_THAN = re.compile(r"\bthan\b", _FLAGS)
_SIGN = re.compile(r"\b(?P<sign>positive|negative)\b", _FLAGS)
_PROFITABLE = re.compile(
    r"\bprofitable\b|\b(?:make|made|making|have|had|report(?:ed)?|post(?:ed)?|turn(?:ed)?)"
    r" (?:a |any )?(?:net )?(?:(?P<loss>loss)|profit|money)\b",
    _FLAGS,
)
_LOSS = re.compile(r"\bloss(?:es)?\b", _FLAGS)
_LIQUIDITY = re.compile(
    r"\b(?:a )?(?:reasonably )?(?:healthy|good|solid|sound|strong) liquidity(?: (?:profile"
    r"|position))?,? (?:based on|judging by|going by) (?:its |the )?(?P<ratio>(?:quick|current)"
    r" ratio)\b",
    _FLAGS,
)
_LARGEST = re.compile(
    r"^(?:among|between|of|out of) (?:its |the )?operat(?:ions|ing),? invest(?:ing|ments?),?"
    r" (?:and|or) financing(?: activities)?, which (?:one |activity )?(?:brought in|generated"
    r"|provided|made) the most(?: \(or lost the least\)| or lost the least)?"
    r"(?: cash)?(?: ?flows?)?\b(?P<rest>.*)$",
    _FLAGS,
)
# "If gross margin is not a useful metric for a company like this, then state that."
_CAVEAT = re.compile(
    r"(?:(?<=[.?;!])|^)\s*if [^?]*?\bnot (?:a |an )?(?:useful|relevant|meaningful|something)\b.*$",
    _FLAGS,
)
_SHAPE = re.compile(
    r"\b(?:profile|trend(?:ing)?|overall|at all|become"
    r"|(?:based on|judging by)(?=.* (?:data|figures)\b)|(?<=\d )(?:data|figures))\b",
    _FLAGS,
)
_DIVIDENDS = re.compile(r"\bdividends?(?: payments?)?\b(?! (?:paid|payout))", _FLAGS)
_PERIOD_WORDS = re.compile(
    r"\b(?:as of|as at|at|in|for|of|by|between|from|to|and|during|since|the|over)?\s*"
    r"(?:the )?(?:end of |year ended )?(?:the )?(?:fiscal (?:year )?|fy ?)?(?:19|20)\d{2}\b"
    r"(?: (?:fiscal )?(?:period|year)s?\b)?(?: (?:year[- ])?end\b)?",
    _FLAGS,
)
_STRAY = re.compile(r"(?:\b(?:and|or|to|from|between|as of|the|in|of|for)\b|[\s,.?!;:-])+$", _FLAGS)

# Whether more of an item is better. Those not named here (capex, a tax rate, inventory) are
# neither: "improving" says nothing certain about them.
_MORE_IS_BETTER = frozenset(
    {"total revenue", "gross profit", "operating income", "net income", "free cash flow"}
    | {"cash from operating activities", "gross margin", "operating margin", "net profit margin"}
    | {"free cash flow margin", "return on assets", "EBITDA", "current ratio", "quick ratio"}
    | {"operating cash flow ratio", "net working capital", "asset turnover ratio"}
    | {"inventory turnover ratio", "receivables turnover ratio", "fixed asset turnover ratio"}
)
_LESS_IS_BETTER = frozenset(
    {"cash conversion cycle", "days sales outstanding", "days inventory outstanding"}
)
_ACTIVITIES = {
    "operating_cash_flow": "operating activities",
    "investing_cash_flow": "investing activities",
    "financing_cash_flow": "financing activities",
}


@dataclass(frozen=True)
class Judgment:
    kind: Literal["move", "sign", "mark", "largest"]
    query: Query  # what has to be calculated
    label: str  # "gross margin"
    claim: str = "changed"  # what the question supposes: "up", "positive", ...
    now: str = ""  # moves: the formulas of the two years
    before: str = ""
    years: tuple[int, int] = (0, 0)
    in_percent: bool = False  # say by how many percent an amount rose or fell

    @property
    def item(self) -> tuple[str, int] | None:
        """The one filed item, when there is nothing to calculate: ("net_income", 2022)."""
        m = OPERAND.fullmatch(self.query.formulas[0][1])
        return (m[1], int(m[2])) if m else None


@dataclass(frozen=True)
class _Measure:
    label: str
    unit: Unit
    decimals: int
    formula: str  # for one year

    def of(self, year: int, asked: int) -> str:
        """The formula of another year; "average" reaches back to the year before."""
        return OPERAND.sub(lambda m: f"<{m[1]}@{int(m[2]) - asked + year}>", self.formula)


def _measure(item: str, year: int, ticker: str, companies: Mapping[str, str]) -> _Measure | None:
    """The one standard item or ratio that `item` names, and nothing else."""
    question = f"{item} in {year}"
    asked = asked_item(question, ticker, companies)
    if asked is not None and asked.key in METRICS:
        return _Measure(METRICS[asked.key].label, "usd", 0, f"<{asked.key}@{year}>")
    found = read(question, ticker, companies)
    if found is None or len(found.formulas) != 1 or found.points or found.root or found.bases:
        return None  # a growth rate: "is revenue growth improving" compares three years
    return _Measure(found.label, found.unit, found.decimals, found.formulas[0][1])


def _plain(question: str) -> str:
    """The question with every year as four digits alone: "since FY2018" is "since 2018"."""
    return _FY.sub("", in_full(question.replace("\u2019", "'")))


def starts_at(question: str) -> int | None:
    """The one year of a question that a comparison with the last filed year starts from:
    2018 in "Has Boeing's revenue grown since 2018?"."""
    text = _plain(question)
    m = _START.search(text)
    return int(m["year"] or m["year2"]) if m and len(years_in(text)) == 1 else None


def judge(
    question: str, ticker: str, companies: Mapping[str, str], latest: int | None = None
) -> Judgment | None:
    """The judgment a question asks for, or None if any of its words is not understood.
    `latest`: the year meant when the question names none, or only where it starts."""
    text = _CAVEAT.sub("", _plain(question)).strip()
    if m := _LARGEST.match(text):
        return _largest(m["rest"], ticker, companies, latest)
    start = starts_at(text)
    elsewhere = _ELSEWHERE.search(text)
    changed = _CHANGED.match(text)
    if changed:
        text = (changed["item"] or changed["item2"]) + " " + (changed["rest"] or changed["rest2"])
    elif not _YES_NO.match(text):
        return _size_of_move(text, ticker, companies, latest)
    if _MORE_OR_LESS.search(text):
        return None
    moves = {m.lastgroup for m in _MOVE.finditer(text)}
    liquidity = _LIQUIDITY.search(text)
    sign = _SIGN.search(text)
    profit = _PROFITABLE.search(text)
    if sum((bool(moves or changed), bool(liquidity), bool(sign), bool(profit))) != 1:
        return None
    several = several_years(text)
    named = sorted(several[0] if several else years_in(text))
    if not named and latest is None:
        return None
    unsure = elsewhere or any(p.search(text) for p in (_OVER, _NOW, _LEFT_OPEN))
    if start is None and len(named) == 1 and unsure:
        return None
    last = latest if start or not named else named[-1]
    if last is None or (start and last <= start):
        return None

    if moves or changed:
        if _LOSS.search(text):
            return None  # a loss that "grows" goes down
        if len(named) > 1 and not is_a_range(text):
            # "in 2021 and 2022" asks about each year, not about the way from one to the other.
            compared = any(p.search(text) for p in (_COMPARED, _START, _OVER))
            compared = compared and not _EACH.search(text)
            if elsewhere or len(named) > 2 or not (compared or (changed and changed["item2"])):
                return None
        if named[2:] and last - named[0] != len(named) - 1:
            return None  # "2018 to 2020 and 2022"
        first = start or (named[0] if len(named) > 1 else last - 1)
        claim = "changed"
        if len(moves) == 1 and not changed:
            claim = str(next(iter(moves)))
        spoken = [int(y[0][-4:]) for y in YEAR.finditer(text)]
        if _THAN.search(text) and len(spoken) > 1 and spoken[0] < spoken[-1]:
            claim = "changed"  # "higher in 2021 than in 2022": say what happened
        rest = _NOW.sub(" ", _START.sub(" ", text)) if start else text
        item = _without_period(_COMPARED.sub(" ", _MOVE.sub(" ", rest)))
        item = _DIVIDENDS.sub("dividends paid", item)
        return _move(item, first, last, claim, ticker, companies)

    if len(named) > 1 or start:
        return None
    if liquidity:
        kind: Literal["mark", "sign"] = "mark"
        claim, item = "above", _without_period(_LIQUIDITY.sub(f" {liquidity['ratio']} ", text))
    elif sign:
        kind, claim = "sign", sign["sign"].lower()
        item = _without_period(_SIGN.sub(" ", text))
    else:
        assert profit is not None
        kind, claim = "sign", "negative" if profit["loss"] else "positive"
        item = _without_period(_PROFITABLE.sub(" net income ", text))
    measure = _measure(item, last, ticker, companies)
    if measure is None or (kind == "sign" and _LOSS.search(item)):
        return None
    query = Query(
        ticker,
        companies[ticker],
        measure.label,
        ((last, measure.formula),),
        measure.unit,
        measure.decimals,
        f"fiscal {last}",
    )
    return Judgment(kind, query, measure.label, claim, years=(last, last))


def _size_of_move(
    text: str, ticker: str, companies: Mapping[str, str], latest: int | None
) -> Judgment | None:
    """How much an item changed from the year after "since" to the last one filed."""
    first = since(text)
    if first is None or latest is None or latest <= first:
        return None
    text = _IN_PERCENT.sub(" ", _START.sub(" ", text))
    asked = _BY_HOW_MUCH.match(text)
    words = _MOVE if asked or not _SIZE_OF_MOVE.search(text) else _SIZE_OF_MOVE
    if not asked and (words is _MOVE or _A_YEAR.search(text)):
        return None
    item, found = words.subn(" ", text[asked.end() :] if asked else text)
    if found != 1 or _LOSS.search(item) or EACH_YEAR.search(item):
        return None
    item = _DIVIDENDS.sub("dividends paid", _without_period(re.sub(r"\bby\b", " ", item)))
    move = _move(item, first, latest, "changed", ticker, companies)
    return replace(move, in_percent=True) if move else None


def _without_period(text: str) -> str:
    text = re.sub(rf"^(?:(?:and|so|ok|okay|hi|hey|please|then)[, ]+)*{_OPENER}\b", " ", text,
                  flags=_FLAGS)  # fmt: skip
    text = _PERIOD_WORDS.sub(" ", _SHAPE.sub(" ", text))
    return _STRAY.sub("", re.sub(r"\s+", " ", text)).strip()


def _move(
    item: str, first: int, last: int, claim: str, ticker: str, companies: Mapping[str, str]
) -> Judgment | None:
    m = _measure(item, last, ticker, companies)
    if m is None:
        return None
    if claim in ("better", "worse") and m.label not in _MORE_IS_BETTER | _LESS_IS_BETTER:
        return None
    now, before = m.formula, m.of(first, last)
    query = Query(
        ticker,
        companies[ticker],
        f"change in {m.label}",
        ((last, f"{now} - {before}"),),
        m.unit,
        m.decimals,
        f"fiscal {first} to {last}",
        points=m.unit == "pct",
    )
    return Judgment("move", query, m.label, claim, now, before, (first, last))


def _largest(
    rest: str, ticker: str, companies: Mapping[str, str], latest: int | None
) -> Judgment | None:
    named = years_in(rest)
    year = next(iter(named)) if len(named) == 1 else latest if not named else None
    # Only the company and the year may follow.
    left = asked_item(f"{_without_period(rest)} net income {year}", ticker, companies)
    if year is None or left is None or left.key != "net_income":
        return None
    formula = " + ".join(f"<{key}@{year}>" for key in _ACTIVITIES)
    label = "cash flow by activity"
    query = Query(ticker, companies[ticker], label, ((year, formula),), "usd", 0, f"fiscal {year}")
    return Judgment("largest", query, label, years=(year, year))


# ---- the verdict ------------------------------------------------------------------------


def _first_upper(text: str) -> str:
    return text[0].upper() + text[1:]


def verdict(judgment: Judgment, result: Result, question: str = "") -> str | None:
    """The answer in one or two sentences, or None when the figures don't settle it."""
    line = result.lines[0]
    if line.value is None:
        return None
    values = {(k, str(y)): r.value for (k, y), r in line.figures.items()}
    query = judgment.query
    label = _first_upper(judgment.label)
    if judgment.kind == "largest":
        return _which(judgment, values)
    if judgment.kind == "sign":
        return sign_verdict(judgment, line.value, written(line.value, query, question))
    if judgment.kind == "mark":
        above = line.value >= 1
        return (
            f"{'Yes' if above else 'No'}, by the usual mark of 1. {label} was "
            f"{written(line.value, query, question)} in fiscal {judgment.years[1]}. "
            f"{'At or above' if above else 'Below'} 1, these assets "
            f"{'cover' if above else 'do not cover'} what is due within a year."
        )
    first, last = judgment.years
    apart = len({r.accession for r in line.figures.values()}) != 1
    if apart and last - first == 1:
        return None  # the later report may have restated the first year
    one = Query(
        query.ticker, query.company, judgment.label, (), query.unit, query.decimals, query.period
    )
    scale = 100 if query.unit == "pct" else 1
    before, now = (
        written(evaluate_with(f, values) * scale, one, question)
        for f in (judgment.before, judgment.now)
    )
    if before == now:
        answer = "" if judgment.claim == "changed" else "No. "
        return f"{answer}{label} stayed about the same: {before} in fiscal {first} and {last}."
    rose = line.value > 0
    amounts = [evaluate_with(f, values) for f in (judgment.before, judgment.now)]
    by = ""
    if judgment.in_percent and query.unit == "usd" and min(amounts) > 0:
        by = f" by {abs(amounts[1] / amounts[0] - 1) * 100:,.1f}%,"
    good = rose if judgment.label in _MORE_IS_BETTER else not rose
    holds = {"up": rose, "down": not rose, "better": good, "worse": not good}.get(judgment.claim)
    answer = "" if holds is None else "Yes. " if holds else "No. "
    return (
        f"{answer}{label} {'rose' if rose else 'fell'}{by} from {before} in fiscal {first} "
        f"to {now} in fiscal {last}"
        f"{', each as first reported' if apart else ''}."
    )


def judgment_info(
    judgment: Judgment, result: Result, question: str, cik: int
) -> CalculationInfo | None:
    """The figures behind the verdict. The largest of three is picked, not summed up."""
    info = calculation_info(result, question, cik)
    if info is not None and judgment.kind == "largest":
        info.formula = f"max({', '.join(info.inputs)})"
        amounts = [r.value for r in result.lines[0].figures.values()]
        info.result = written(max(amounts), judgment.query, question)
    return info


def sign_verdict(judgment: Judgment, value: float, shown: str) -> str | None:
    if value == 0:
        return None
    holds = (value > 0) == (judgment.claim == "positive")
    return (
        f"{'Yes' if holds else 'No'}. {_first_upper(judgment.label)} was "
        f"{'positive' if value > 0 else 'negative'} in fiscal {judgment.years[1]}: {shown}."
    )


def _which(judgment: Judgment, values: Mapping[tuple[str, str], float]) -> str:
    amounts = {name: values[key, str(judgment.years[1])] for key, name in _ACTIVITIES.items()}
    best, *others = sorted(amounts, key=lambda name: -amounts[name])

    def said(name: str) -> str:
        value = amounts[name]
        return f"{'brought in' if value >= 0 else 'used'} ${abs(value) / 1e6:,.0f} million"

    return (
        f"{_first_upper(best)} {said(best)} in fiscal {judgment.years[1]}. "
        f"{_first_upper(others[0])} {said(others[0])} and {others[1]} {said(others[1])}."
    )
