"""Which reported item a question asks for: ("capex", 2023) for "how much did Amcor
spend on property and equipment in 2023".

The cross-check (finsight.sec.xbrl_check) compares an answer with this item, so a wrong
reading would hold back a right answer. The reading is therefore strict: the company, the
year and words that carry no meaning here ("what was", "how much did") are removed, and
what is left must be the item's name and nothing else. "Apple's iPhone revenue in 2023"
leaves "iphone revenue", which is not a company total, so it is not recognized.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise

from finsight.rag.retriever import ALIASES, mention, short_name, without_names
from finsight.sec.facts import COMPUTED, METRICS
from finsight.sec.years import YEAR, years_in

_FILLER_TEXT = """
    a an the of in on at as by for to from and is are was were be been do does did has have had
    what what's whats can could you please tell give show me hey hi
    hello thanks thank i we want need know its it their they whole overall
    company fiscal fy year years year-end end ended total annual full latest reported report
    amount level figure value usd dollar dollars million millions billion billions thousand
    thousands percents all over
"""
WITHOUT_MEANING = frozenset(_FILLER_TEXT.split())
# All that "ok adobe 2025" and "what about Adobe?" say besides the company and the year.
# Not "does" or "do": "What does Adobe do?" is a question.
_NOTHING_ASKED_TEXT = """
    ok okay so now then and or but also please hi hello hey what about
    the in for of from to fiscal fy year years annual report reports 10-k company s
"""
_NOTHING_ASKED = frozenset(_NOTHING_ASKED_TEXT.split())
_SALES = r"(?:net )?(?:revenues?|sales?)"
_OPERATING = r"operating (?:income|profit|earnings?|loss)"
_NET = r"net (?:income|profit|earnings?|loss)"
_SPEND = r"(?:spend|spent|spending) "
_CHANGE = r"(?:change|grow|growth|shrink|rise|fall|increase|decrease|decline)"

# What may be left of a question -> the item. The whole remainder must match.
_NAMES: tuple[tuple[str, str], ...] = (
    (rf"{_SALES}", "revenue"),
    (r"gross (?:profit|income)", "gross_profit"),
    (rf"{_OPERATING}|(?:income|profit) operations", "operating_income"),
    (
        rf"(?:{_NET}|profits?|earnings?|bottom line)(?: after (?:costs|expenses|tax|taxes| )+)?"
        r"|net income attributable (?:common )?shareholders",
        "net_income",
    ),
    (rf"(?:{_SPEND})?(?:r&d|research development)(?: (?:expenses?|costs?|spending))?", "rnd"),
    (
        r"(?:net )?cash (?:flows? )?(?:generated? |provided )?(?:operations|operating activities)"
        r"|(?:generated? )?cash flows? (?:operations|operating activities)"
        r"|operating cash flows?",
        "operating_cash_flow",
    ),
    (
        rf"capex|capital expenditures?|{_SPEND}(?:capex|capital expenditures?)"
        rf"|{_SPEND}property(?: plant)? equipment|purchases? property(?: plant)? equipment",
        "capex",
    ),
    (r"(?:cash )?dividends? paid|(?:pay|paid) (?:cash )?dividends", "dividends"),
    (r"assets?(?: worth)?", "total_assets"),
    (r"current assets?", "current_assets"),
    (r"current (?:liabilities|liability)", "current_liabilities"),
    (r"cash(?: cash equivalents)?", "cash"),
    (r"(?:net )?inventor(?:y|ies)", "inventory"),
    (r"net (?:pp&e|ppe|ppne|property(?: plant)? equipment)", "ppe"),
    (r"cogs|costs? (?:goods? sold|sales?|revenue)", "cogs"),
    (r"accounts? payable", "accounts_payable"),
    (r"(?:net )?(?:accounts? receivable|ar)", "accounts_receivable"),
    (r"operating (?:(?:income|profit) )?margin", "operating_margin"),
    (rf"percent(?:age)? {_SALES} (?:keep|kept) {_OPERATING}", "operating_margin"),
    (r"net (?:profit |income )?margin", "net_margin"),
    (rf"percent(?:age)? {_SALES} (?:keep|kept) {_NET}", "net_margin"),
    (r"gross (?:profit )?margin", "gross_margin"),
    (
        rf"(?:yoy )?(?:{_SALES} growth(?: rate)?|growth(?: rate)? {_SALES})(?: yoy)?",
        "revenue_growth",
    ),
    (rf"percent(?:age)? {_SALES} {_CHANGE}(?: or {_CHANGE})?", "revenue_growth"),
    (rf"percent(?:age)? change {_SALES}", "revenue_growth"),
    (r"free cash flows?|fcf", "free_cash_flow"),
    (r"current ratio", "current_ratio"),
    (r"effective tax rate", "effective_tax_rate"),
)
_WORD = re.compile(r"[^\W_]+(?:[&'-][^\W_]+)*")  # of any script, so that no word is overlooked
_HOW_ABOUT = re.compile(r"\bhow about\b", re.IGNORECASE)  # "how to block" asks something
# "(in USD millions)" and "(formerly known as Square)" say nothing about the item.
_ASIDE = re.compile(
    r"\((?:in (?:units of )?(?:usd|us\$|\$|dollars|thousand|million|billion|percent|%)|formerly\b)"
    r"[^)]*\)",
    re.IGNORECASE,
)
# "tell us" is not the United States, and the points of "U.S." do not end a sentence.
_TELL_US = re.compile(r"\b(?:tell|give|show) us\b", re.IGNORECASE)
_UNITED_STATES = re.compile(r"\bU\.S\.(?:A\.)?", re.IGNORECASE)
# "How much did it make in sales" asks for an amount; "how did it make its sales" does not.
_HOW_MUCH = re.compile(r"\bhow (?:much|many)\b", re.IGNORECASE)
_MAKE = re.compile(r"\b(?:make|made)\b", re.IGNORECASE)
_IN_UNITS_OF = re.compile(r"\bin units? of\b", re.IGNORECASE)  # "in units of percents"
# Sales of the stores a restaurant chain runs itself, a row beside its total revenue.
# Made one word, which names no item, before "Yum company" is read as the company's name.
_COMPANY_SALES = re.compile(r"\bcompany sales\b", re.IGNORECASE)
_ONE_WORD = "companysales"
_YEAR_OVER_YEAR = re.compile(r"\byear[- ](?:over|on)[- ]year\b|\by/y\b", re.IGNORECASE)
# "Using the balance sheet, how much ...": each sentence or lead-in is read by itself.
_PART = re.compile(r"(?<=[.?!:])\s+|,\s+(?=what\b|how\b)", re.IGNORECASE)
# Words a sentence around the question may use ("Answer in USD millions."). Any other word,
# as in "In Europe, what was revenue?", can change what is asked.
_FRAMING_TEXT = """
    answer question questions following respond response state round rounded calculate compute
    using use based basing base your judgments judgment primarily provided provide only within
    information details shown stated clearly plainly displayed outlined line items item relying
    drawing conclusions according when referencing assume assuming that public equities analyst
    investment banking perspective standpoint metric off who access has
    given one two decimal place places solution
    income statement statements balance sheet cash flow flows operations financial position
    p&l profit loss best abilities approach asked utilizing utilize percents here's here percent
"""
FRAMING = frozenset(_FRAMING_TEXT.split())
# The figure asked for is not the usual total of the company.
_NOT_THE_TOTAL = re.compile(r"\bexclud|\badjusted\b|\bnon-gaap\b|\bsegment", re.IGNORECASE)
# A question with its own definition may mean something else than the usual item.
_OWN_DEFINITION = re.compile(r"\bdefin", re.IGNORECASE)


# "What will revenue be?", "Predict the revenue": what is left names the item.
_TO_COME = re.compile(
    r"\b(?:will|shall|(?:is|are) (?:going|likely) to|be|become|likely|future|predict(?:ed|ions?)?"
    r"|forecast(?:s|ed)?|project(?:ed|ions?)|expect(?:s|ed)?|estimated?|estimates)\b",
    re.IGNORECASE,
)
_RESULTS = frozenset(
    {
        "revenue", "gross_profit", "operating_income", "net_income", "operating_cash_flow",
        "operating_margin", "net_margin", "gross_margin", "revenue_growth", "free_cash_flow",
        "total_assets", "cash",
    }
)  # fmt: skip


@dataclass(frozen=True)
class Asked:
    key: str  # an entry of METRICS or COMPUTED
    year: int | None  # None: the question names no year

    @property
    def label(self) -> str:
        return METRICS[self.key].label if self.key in METRICS else COMPUTED[self.key].label

    @property
    def fmt(self) -> str:
        """usd, pct, ratio or usd_m, as COMPUTED writes it."""
        return "usd" if self.key in METRICS else COMPUTED[self.key].fmt


def part_or_adjusted(question: str) -> bool:
    """The question asks for a figure of a segment or for an adjusted one."""
    return _NOT_THE_TOTAL.search(question) is not None


def one_year(years: set[int], key: str) -> int | None:
    """The year meant: the only one, or for growth the later of two consecutive years."""
    if len(years) == 1 or (key == "revenue_growth" and len(years) == 2 and _consecutive(years)):
        return max(years)
    return None


def _consecutive(years: set[int]) -> bool:
    return max(years) - min(years) == 1


def _left(text: str) -> list[str]:
    text = _YEAR_OVER_YEAR.sub("yoy", _IN_UNITS_OF.sub("in ", text))
    if _HOW_MUCH.search(text):
        text = _MAKE.sub(" ", _HOW_MUCH.sub(" ", text))
    words = _WORD.findall(YEAR.sub(" ", text).replace("%", " percent ").lower())
    return [w for w in words if w not in WITHOUT_MEANING]


def _item(words: list[str]) -> str | None:
    left = " ".join(words)
    return next((key for names, key in _NAMES if re.fullmatch(names, left)), None)


_VAGUE = frozenset({"cash", "asset", "assets"})


def nearest_item(question: str, ticker: str, companies: Mapping[str, str]) -> str | None:
    """The reported item named somewhere in a question that asks for more than that:
    "gross_margin" for "Nike's footwear gross margin". The longest name counts, of two
    equally long ones the last. "Cash" or "assets" alone say too little ("cash flow hedges").
    Only to propose another question, never to check an answer."""
    words = words_left(question, ticker, companies)
    for length in range(len(words), 0, -1):
        for start in range(len(words) - length, -1, -1):
            name = words[start : start + length]
            if (key := _item(name)) and (len(words) == 1 or name[0] not in _VAGUE or length > 1):
                return key
    return None


# Words of a question for a reason that do not say what it is about.
_REASON_TEXT = """
    why come reason reasons behind explain describe discuss drove drive drives driving driver
    drivers main primary key biggest major factor factors cause caused causes led lead leading
    made make hurt helped help improved improve boosted lifted raised lowered reduced pushed
    contributed contribute explains explained accounts accounted impacted affected
    influenced change changed changes increase increased decrease decreased fall fell falling drop
    dropped decline declined grow grew growing growth rise rose rising shrink shrank up down go
    went so much higher lower less more compared versus vs than previous prior last before because
    or this that
"""
_REASON_WORDS = frozenset(_REASON_TEXT.split())
_MONEY_MADE = re.compile(
    r"\b(?:lose|lost|losing|make|made|earn|earned) (?:less |more )?money\b", re.I
)


_OF_THE_WHOLE = frozenset({"company's", "consolidated", "worldwide"})
_LAST_DAY = re.compile(
    r"\b(?:jan|febr)uary|march|april|may|june|july|august|(?:septem|octo|novem|decem)ber"
    r"(?= \d)|(?<=[a-z]) \d{1,2}(?=,)",
    re.IGNORECASE,
)  # "for the year ended December 31, 2022"


def item_explained(question: str, ticker: str, companies: Mapping[str, str]) -> str | None:
    """The reported item of the whole company whose change a question wants explained:
    "operating_income" for "Why did PepsiCo's operating profit change in 2022?". None for a part
    of the company ("Why did Ecolab's specialty sales grow?") and for anything uncertain."""
    if part_or_adjusted(question) or (
        ticker in companies and names_a_part(question, ticker, companies[ticker])
    ):
        return None
    words = words_left(_MONEY_MADE.sub("net income", question), ticker, companies)
    return _item([w for w in words if w not in _REASON_WORDS])


def item_said(subject: str, ticker: str, companies: Mapping[str, str]) -> str | None:
    """The reported item of the whole company that is the subject of a sentence, with nothing
    beside it that could limit it: "revenue" for "Boeing's total revenue in 2022"."""
    words = words_left(_LAST_DAY.sub(" ", subject), ticker, companies)
    return _item([w for w in words if w not in _OF_THE_WHOLE])


def words_left(question: str, ticker: str, companies: Mapping[str, str]) -> list[str]:
    """The words that say what is asked: without the company, years and filler words."""
    question = _COMPANY_SALES.sub(_ONE_WORD, question)
    return _left(_TELL_US.sub(" ", without_names(question, [ticker], dict(companies))))


def asks_nothing(question: str, ticker: str, companies: Mapping[str, str]) -> bool:
    """True when the question names the company, perhaps years, and nothing it wants to know."""
    # without_names keeps the name when nothing else is left, hence the added word.
    text = without_names(f"{_HOW_ABOUT.sub('about', question)} about", [ticker], dict(companies))
    return set(_WORD.findall(YEAR.sub(" ", text).lower())) <= _NOTHING_ASKED


def future_result(question: str, ticker: str, companies: Mapping[str, str]) -> Asked | None:
    """The result that a question about a year to come asks for ("What will revenue be in
    2031?"). Not payments or obligations, which a report does give for later years."""
    asked = asked_item(_TO_COME.sub(" ", question), ticker, companies)
    return asked if asked and asked.key in _RESULTS else None


_BRACKET = re.compile(r"[():,/]")
_OWNER = re.compile(r"['\u2019]s?$")


def names_a_part(question: str, ticker: str, company: str) -> bool:
    """True when a second name of the company stands for a part of it: "Block's Square gross
    profit", "RTX's Raytheon revenue". Not the symbol beside the name ("VZ Verizon revenue"),
    the same name again, or another name in brackets ("Alphabet (Google)")."""
    said = list(mention(ticker, company).finditer(question))
    names = [re.sub(r"['\u2019]s?$", "", m[0].lower()) for m in said]
    brands = ALIASES.get(ticker, ())
    for (one, first), (two, second) in pairwise(zip(names, said, strict=True)):
        if one == two or _BRACKET.search(question[first.end() : second.start()]):
            continue
        symbol = ticker.lower() in (one, two) and ticker.lower() != short_name(company)
        if not symbol or (two in brands and _OWNER.search(first[0])):
            return True
    return False


def asked_item(question: str, ticker: str, companies: Mapping[str, str]) -> Asked | None:
    """The one reported item the question asks for, or None when it is not certain."""
    if part_or_adjusted(question) or _OWN_DEFINITION.search(question):
        return None
    if ticker in companies and names_a_part(question, ticker, companies[ticker]):
        return None
    return _one_item(question, ticker, companies)


def item_of_the_whole(question: str, ticker: str, companies: Mapping[str, str]) -> Asked | None:
    """The item that a question asks for a part of the company with a name of its own
    ("Block's Square gross profit"). The figure of the whole company is then a wrong answer."""
    if ticker not in companies or not names_a_part(question, ticker, companies[ticker]):
        return None
    return _one_item(question, ticker, companies)


def _one_item(question: str, ticker: str, companies: Mapping[str, str]) -> Asked | None:
    text = _TELL_US.sub(" ", _UNITED_STATES.sub("US ", _ASIDE.sub(" ", question)))
    text = _COMPANY_SALES.sub(_ONE_WORD, text)
    parts = [_left(p) for p in _PART.split(without_names(text, [ticker], dict(companies)))]
    items = [_item(words) for words in parts]
    found = {key for key in items if key}
    around = {w for words, key in zip(parts, items, strict=True) if not key for w in words}
    if len(found) != 1 or not around <= FRAMING:
        return None
    key = found.pop()
    years = years_in(question)
    year = one_year(years, key)
    return None if years and year is None else Asked(key, year)
