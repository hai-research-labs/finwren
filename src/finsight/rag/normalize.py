"""Question clean-up before search: terms, metrics, company names and years.

Why: visitors type quickly ("What is apples Marin % in 2026?"). Keyword search and
the model both need the exact term ("margin"), so a misspelt term leads to a decline
even when the report holds the answer. Four narrow rules, all shown to the user:

1. Spelling. A correct word is never changed, also not to its plural ("asset value" is a
   row of a report, "assets value" is not). Any other word is replaced by the closest finance term
   when the two are very similar (difflib ratio >= 0.85, same first letter, length
   within one letter, so "Costco" does not become "cost"), or when it is the start
   of exactly one term and at least half of it ("reve" -> "revenue"). Company names in the
   library are never changed. The answer shows "Interpreted as: ...".
2. Ambiguity. "margin" alone can mean gross, operating or net margin, which differ
   by tens of percentage points. Instead of guessing, the user is offered the three
   precise questions to choose from.
3. Company. When no listed company is named, names that look like a word of the question
   ("oeing" -> "Boeing") are offered as questions to choose from. They are never filled in
   by themselves: a right figure of the wrong company is worse than no answer.
4. Year. A year that cannot be meant ("2918") is not searched. The closest possible year
   and the years of the company's reports are offered instead.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Collection, Iterable

from finsight.sec.years import years_in

# Terms that questions about 10-K reports use, the targets of spelling correction.
_FINANCE_WORDS = """
    revenue revenues sales income gross operating margin margins profit profits earnings
    expense expenses cost costs assets liabilities equity cash flow flows debt dividend
    dividends inventory inventories receivable receivables payable payables depreciation
    amortization capital expenditure expenditures ratio growth interest taxes effective
    shares outstanding buyback buybacks repurchase repurchases segment segments research
    development goodwill impairment liquidity current total fiscal annual quarter percent
    percentage return investment investments acquisition acquisitions risk risks factors
    employees headcount guidance operations statement balance sheet compensation leases
    borrowings ebitda diluted basic share stock subscription services products
"""
_TARGETS: frozenset[str] = frozenset(_FINANCE_WORDS.split())
# The other number of terms above, as people type it: "total asset". No targets.
_SINGULAR = {"asset", "liability", "sale", "lease", "employee", "service", "borrowing", "factor"}
FINANCE_TERMS: frozenset[str] = _TARGETS | _SINGULAR | {"earning"}

# Question words that are corrected too, so that the question shown reads well.
_QUESTION_TERMS: frozenset[str] = frozenset({"compare", "describe", "explain"})

# Ordinary question words, never corrected (they are close to some finance terms).
_KEEP_WORDS = """
    what which when where does were was have has had their there this that these those
    with from into about over under than then much many more most less least main major
    largest biggest highest lowest compare compared between change changed changes
    increase increased decrease decreased year years company companies report reports
    latest last previous next each per according average describe explain list show give tell
    business model market markets customers customer competition competitors strategy
    plan plans primary key name named used uses using also only both other same
    grow earn product
"""
_KEEP: frozenset[str] = frozenset(_KEEP_WORDS.split())

# Correct words close to a finance term or the start of one, which would be "corrected". Found
# by running the rule over all words of 42 annual reports.
_CORRECT_WORDS = """
    asserts balanced balances borrow coast compensating debit develop developments dilute
    dilutes divide divided effect employ employers expend expends expensed fact factories
    factory good inter internet inventor invest line lines liquid micro operation operational
    produces repurchased returns risky scales serviced servicer servicers shared state states
    wasted impair applies capita analogy
"""
_CORRECT: frozenset[str] = frozenset(_CORRECT_WORDS.split())
ORDINARY_WORDS: frozenset[str] = FINANCE_TERMS | _KEEP

_WORD = re.compile(r"[A-Za-z]{4,}")
# "net" is too short for the spelling rule, so it is corrected only before these words.
_NET = re.compile(r"\b(?:nt|ne|nte)(?=\s+(?:income|profit|loss|sales|margin)\b)", re.IGNORECASE)
# Four digits where a year is expected, and no year of a 10-K: 1000-1899 or 2100-2999.
_WRONG_YEAR = re.compile(
    r"(?:\b(?:in|for|during|since|year|fiscal|fy)\s*|(?<![\d$.,])\b)(1[0-8]\d\d|2[1-9]\d\d)\b"
    r"(?=\W*$|\s+(?:in|for|at|of|from|net|gross|operating|total|revenue|sales|income|profit)\b)",
    re.IGNORECASE,
)
_REAL_YEAR = re.compile(r"\b(?:FY\s?)?(?:19|20)\d\d\b", re.IGNORECASE)
_FIRST_YEAR = 2009  # the SEC data starts here
_NAME_WORD = re.compile(r"[A-Za-z0-9&][A-Za-z0-9&.-]*")
_NEXT_WORD = re.compile(r"\s+([A-Za-z][A-Za-z.-]*)")
_NAME_LIKENESS = 0.75  # difflib ratio: "oeing" 0.91, "beoing" 0.83, "netfl" 0.83
_MARGIN = re.compile(r"\bmargins?\b", re.IGNORECASE)
# A qualifier up to three words before "margin" names the margin: "operating
# margin", but also "operating income % margin", "EBITDA % margin", "COGS % margin".
# FinanceBench writes "<item> % margin" for any item as a share of revenue.
_QUALIFIED = re.compile(
    r"\b(gross|operating|net|profit|ebitda|ebit|pre-?tax|contribution|interest|segment"
    r"|cogs|cost|fcf|free\s+cash\s+flow)\b(?:\W+\w+){0,3}?\W+margins?\b"
    r"|%\s*margins?\b",  # "<item> % margin" names its item: "D&A (...) % margin"
    re.IGNORECASE,
)


# Words before "margin" that do not name one: "its highest margin", "how did margins".
_NO_NAME_TEXT = """
    a an the its their his her this that these those of in on at by for to from and or but is are
    was were be been do does did has have had what whats what's which how why when much many about
    can could you please tell give show me us i we want know need find calculate compute explain
    describe compare compared than with between fiscal fy year years annual yearly quarterly full
    total overall average avg mean whole entire company companies company's s corporate group
    consolidated business actual current latest last first previous prior same reported report
    stated high higher highest low lower lowest good better best bad worse worst strong weak big
    small improve improved improving grow grew increase increased decrease decreased decline
    declined declining rise rose rising fall fell falling change changed percent
    percentage pct rate ratio usd dollar
    ok okay hi hello hey so then now also any own final exact approximate
"""
_NO_NAME = frozenset(_NO_NAME_TEXT.split())


def _names_a_margin(word: str) -> bool:
    """ "Restaurant", but not "what", also typed as "whta" or "wht". No other slips: "fuel" is
    one letter away from "full", and a fuel margin is a real one."""
    word = word.lower()
    if word in _NO_NAME:
        return False
    letters = sorted(word)
    return not any(
        sorted(known) == letters or word in {known[:i] + known[i + 1 :] for i in range(len(known))}
        for known in _NO_NAME
        if len(known) >= 4 and known[0] == word[0]
    )


def correct_spelling(
    question: str, keep: Iterable[str] = (), names: Iterable[str] = ()
) -> tuple[str, list[tuple[str, str]]]:
    """The question with misspelt finance terms (and one-word company names, such as
    "aple" -> "apple") fixed, and the (old, new) pairs."""
    protected = {w.lower() for w in keep}
    targets = _TARGETS | _QUESTION_TERMS | {n.lower() for n in names if len(n) >= 5 and n.isalpha()}
    changes: list[tuple[str, str]] = []

    def fix(m: re.Match[str]) -> str:
        word = m.group(0)
        low = word.lower()
        stem = low[:-1] if low.endswith("s") else low  # "apples" -> also protect "apple"
        if low in FINANCE_TERMS or low in _KEEP or low in protected or stem in protected:
            return word
        if low in _CORRECT or _other_number(low, targets):
            return word
        if low.startswith(tuple(_QUESTION_TERMS)):  # "explains", "compared"
            return word
        match = difflib.get_close_matches(low, targets, n=1, cutoff=0.85)
        if not match or match[0][0] != low[0] or abs(len(match[0]) - len(low)) > 1:
            done = _completion(low)
            match = [done] if done else []
        if not match:
            return word
        changes.append((word, match[0]))
        return match[0]

    def net(m: re.Match[str]) -> str:
        changes.append((m.group(0), "net"))
        return "net"

    return _NET.sub(net, _WORD.sub(fix, question)), changes


def correct_names(question: str, names: Iterable[tuple[str, str]]) -> str:
    """The question with the misspelt rest of a company's name corrected: "YUM brnads". The
    first word, or the ticker, says which company it is; `names` holds (ticker, name)."""
    for ticker, name in names:
        words = name.split()
        if len(words) < 2:
            continue
        start = re.search(rf"\b(?:(?i:{re.escape(words[0])})|{re.escape(ticker)})(?=\s)", question)
        end = start.end() if start else len(question)
        for word in words[1:]:
            typed = _NEXT_WORD.match(question, end)
            if typed is None or not misspelt(typed[1].lower(), word):
                break
            meant = _in_case(word, typed[1])
            question = question[: typed.start(1)] + meant + question[typed.end(1) :]
            end = typed.start(1) + len(meant)
    return question


def misspelt(typed: str, word: str) -> bool:
    """Meant as `word`, or already right."""
    if _is_name(typed, word):
        return True
    if typed in FINANCE_TERMS or typed in _KEEP or typed in _CORRECT:
        return False
    likeness = difflib.SequenceMatcher(None, typed, word).ratio()
    return typed[0] == word[0] and likeness >= _NAME_LIKENESS


def _in_case(word: str, typed: str) -> str:
    if _is_name(typed.lower(), word):
        return typed
    return word if typed.islower() else word.title()


def _is_name(typed: str, word: str) -> bool:
    """Also "best buys" and "general millss", for "Best Buy's" and "General Mills'"."""
    return typed in (word, f"{word}s")


def _other_number(word: str, terms: Collection[str]) -> bool:
    """One of the terms in the singular or plural: "impairments". Not "gros" for "gross"."""
    return word[:-1] in terms if word.endswith("s") else f"{word}s" in terms


def _completion(word: str) -> str | None:
    """A cut-off finance term ("reve", "reven" -> "revenue"): the word starts one
    term, and its singular and plural, only, and is at least half of it."""
    found = sorted((t for t in _TARGETS if t.startswith(word) and t != word), key=len)
    if not found or 2 * len(word) < len(found[0]):
        return None
    base = found[0]
    if any(t not in (base + "s", base + "es") for t in found[1:]):
        return None  # "oper" -> operating or operations: do not guess
    return base


# "3-year average diluted shares" and "average of the shares" do ask for a calculation.
_AVERAGE_SHARES = re.compile(
    r"(?<!weighted )(?<!weighted-)(?<!year )(?<!years )(?<!yr )(?<!-year )\b(?:average|avg\.?)"
    r"(?= (?:number of )?(?:(?:fully|basic|diluted|common|and) )+(?:shares?|stock)\b"
    r"(?! (?:price|repurchase|buyback|issue|sold|bought|compensation)))",
    re.IGNORECASE,
)


_SHARES_COUNTED = re.compile(
    r"\b(fully diluted|diluted|basic|common)(?: shares?(?: count| number)?| stock)\b"
    r"(?! outstanding)",
    re.IGNORECASE,
)


def name_average_shares(question: str) -> str:
    """ "Average diluted shares in 2022" is the name of one figure: every report gives the
    weighted average of the year. Without "weighted" the model averaged three years, and
    without "outstanding" it divided the net income by them."""
    if len(years_in(question)) != 1 or not _AVERAGE_SHARES.search(question):
        return question
    named = _AVERAGE_SHARES.sub("weighted average", question)
    return _SHARES_COUNTED.sub(r"\1 shares outstanding", named)


def clarify_margin(question: str, without_company: str = "") -> list[str]:
    """For a question about an unqualified "margin", the three precise questions.

    `without_company`: the question without the name of the company it is about. The word
    before "margin" then names it ("restaurant margin"), and the report is searched for it.
    When no company is recognised, that word can be a misspelt company."""
    word = _MARGIN.search(question)
    if word is None or _QUALIFIED.search(question):
        return []
    before = re.search(r"([^\W\d_][\w&'.-]*)[\s%]+margins?\b", without_company, re.IGNORECASE)
    if before and not re.fullmatch(r"fy\d+", before[1].lower()) and _names_a_margin(before[1]):
        return []
    start, end = word.span()
    term = word.group(0).lower()
    return [
        f"{question[:start]}{kind} {term}{question[end:]}"
        for kind in ("gross", "operating", "net profit")
    ]


def suggest_companies(
    question: str,
    names: Iterable[Iterable[str]],
    common: Collection[str] = (),
    limit: int = 3,
) -> list[str]:
    """The question with a misspelt company name replaced by each listed name that looks
    like it, the closest first. `names` holds, for each company, the names it goes by;
    `common` holds short ordinary words, which are not taken for a name."""
    words = list(_NAME_WORD.finditer(question))
    found: list[tuple[float, str]] = []
    for company in names:
        best = (0.0, "")
        for name in company:
            size = len(name.split())
            for first, last in zip(words, words[size - 1 :], strict=False):
                text = question[first.start() : last.end()].lower()
                if len(text) < 3 or text in FINANCE_TERMS or text in _KEEP or text in common:
                    continue
                likeness = difflib.SequenceMatcher(None, text, name.lower()).ratio()
                if likeness > best[0]:
                    best = likeness, question[: first.start()] + name + question[last.end() :]
        if best[0] >= _NAME_LIKENESS:
            found.append(best)
    return [q for _, q in sorted(found, key=lambda item: -item[0])[:limit]]


def suggest_years(question: str, held: Iterable[int], latest: int, limit: int = 3) -> list[str]:
    """For a question with an impossible year and no other, the same question with possible
    years: one typing error away first, then those of the reports `held`, newest first."""
    found = _WRONG_YEAR.search(question)
    if not found or _REAL_YEAR.search(question):
        return []
    typed = found.group(1)
    reports = sorted(set(held), reverse=True)
    near = [y for y in range(latest, _FIRST_YEAR - 1, -1) if one_slip(typed, str(y))]
    near.sort(key=lambda y: y not in reports)
    years = list(dict.fromkeys([*near[:1], *reports, *near]))[:limit]
    return [question[: found.start(1)] + str(y) + question[found.end(1) :] for y in years]


def one_slip(typed: str, meant: str) -> bool:
    """One wrong character, or two neighbouring ones swapped."""
    if len(typed) != len(meant):
        return False
    wrong = [i for i in range(len(typed)) if typed[i] != meant[i]]
    if len(wrong) == 2 and wrong[1] == wrong[0] + 1:
        return typed[wrong[0]] == meant[wrong[1]] and typed[wrong[1]] == meant[wrong[0]]
    return len(wrong) == 1


def name_words(names: Iterable[str]) -> set[str]:
    """Words of company names and tickers, protected from spelling correction."""
    words: set[str] = set()
    for name in names:
        words.update(w.lower() for w in _WORD.findall(name))
    return words
