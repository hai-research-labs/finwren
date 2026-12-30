"""Find the company a question means in the SEC's list of about 8,000 companies.

The library holds a few of them. For a question that names none of these, `Directory.find`
says which listed company was probably meant, also when its name is misspelt, so that the
visitor can add its report without knowing the ticker. It only proposes: a wrong company would
give a wrong answer, so the visitor always confirms. `ListedCompanies` fetches the list.
"""

from __future__ import annotations

import difflib
import logging
import math
import re
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from finsight.rag.normalize import ORDINARY_WORDS, misspelt, one_slip
from finsight.rag.retriever import ALIASES, BRANDS, SHORT_WORDS, short_name
from finsight.sec.asked import FRAMING, WITHOUT_MEANING

log = logging.getLogger(__name__)

# Everyday words that are also (the beginning of) a company's name or a ticker: they count
# as a name only with a capital letter. Found by looking for the names of the SEC's list, in
# small letters, in the reports of the library.
_EVERYDAY_TEXT = """
    able above accredited achieve acres activate adaptive advance advanced advantage advent
    aesthetic affiliated agility agree align alignment alliance allied alternative aluminum
    ambitions amplify analog apartment applied apps array arrive artificial assembly
    associated assured authentic auto automatic aware awareness banc band bandwidth bank bath
    benchmark better beyond bill bitcoin black blend block blue bold booking boost brand
    builders cable caps care caring carrier cars cell central chain champion charter check
    chemical choice circuit citizens city clean clear click coastal coffee cold collective
    comfort commerce commercial community complete comprehensive concrete conduit connect
    consensus conservative consolidated construction consumer consumers context copper core
    cornerstone covenant creative credit critical cross crown crypto curb custom cyber daily
    data deep definitive design designer destination digital direct disciplined discount
    district diversified driven drug drugs dynamic earth edge edit educational electric
    electricity electronic element else emergent emerging employers enact encompass endeavor
    energy enhanced enterprise entertainment enthusiast equitable essential establishment euro
    ever everything evolution expand extra extreme fact fair family farmers farmland fast
    federal feed fifth fifty finance first fitness five flexible floor focus forefront
    foremost form formula forty forum forward foster founder four free freedom freight
    frequency fresh frontier frontline fuel functional fund fusion future gain game games
    gaming general generate generation genuine gift glass global globe go golf good grace
    grand graphic gray great green grid grocery group grown guided hacker happen happy health
    healthcare healthier healthy help heritage high highway hold holistic home honest horizon
    host hour house hub hyperscale impact independence independent industrial inhibitor
    innovate innovation innovative insight inspire inspired installed integrated intelligent
    intensity inter interactive interface international intrusion intuitive invest investors
    joint journey knowledge land launch lead leaders legacy lens lien life lifetime light
    linear link lithium live loan local logistic long longevity loop love lung macro made
    magnitude mask mass match matrix medical merchants merit metals metro metropolitan mid
    milestone military mind minerals mission mixed mobile mobility modern modular move moving
    music myriad nation national natural neighborhood news nexus nine non northeast northern
    note ocean office once onto open opportunity optical option or orange orbit origin outdoor
    outlook outset pack packaging paid par path pattern pays people perfect performance
    pioneer planet play plus pool popular port post power precision preferred premier premium
    price prime principal priority private professional profound progress progressive prospect
    prosperity pulse pump pursuit quality quantum race rand range rank rapid rare reading
    ready real recharge reflect regional regions reinsurance relevant reliability reliance
    rely renew rent repay reserve resolution resources restaurant revolve rich right ring rise
    rising river road root royalty safe safeguard safety science scientific scientist screen
    seat securitize security select selective self serve seven sharing ship shoe shop sight
    silicon simply site sixth skin smart social software solid sound source southeast southern
    space special spectrum spirit sports spot spring standard star start steel stem step
    sterling stewards stitch strategic strive structure structured super superior surge
    surgery table tactical tailored take tandem target task team tech telecom telephone third
    three tier tour tower track trade transact transit translational transportation travel
    turn turning twelve twenty twin union unit universal universe unlimited unusual up
    upstream us variant velocity venture versa vertical video virgin vision vital waste waters
    wave wealth wearable well wells western white winning work world worldwide zone
"""
EVERYDAY = frozenset(_EVERYDAY_TEXT.split())
# Other words of ordinary questions, which look like a name but are spelt right.
_OTHER_WORDS_TEXT = """
    about after again against ago almost already also always among answer anything around away
    back bad banks because become before began being believe below best big both bring buy buying
    call called came can cannot caused close come comes coming could country day days deal did
    does doing done down during early effect either end enough even event events every example
    explains far feel few find findings follow found friend from full get gets getting give given
    goes going gone got great had half hand hard hear held hello help here high him himself hope
    how however idea important inflation inside instead its itself just keep kept kind knew know
    known large last later learn leave left less let like likely list little long look looking
    lost lot made make makes making many maybe mean means meant might moment money month months
    morning mostly must myself near nearly need needed needs never new night nobody nothing now
    off often old once one ones only other others our out own part people perhaps person place
    please poem point president problem problems put question questions quite rather reach read
    really reason recent recession recipe right said same say says second see seem seems seen
    send several shall she should show shown side since small some someone something sometimes
    soon still stop story such sure table talk tariffs thank thanks thing things think thinking
    though thought through time times today together told tomorrow tonight too took toward tried
    true try trying two type under understand until upon use used useful user users very wait
    want wants war was water way ways weather week weeks well went were what when where whether
    which while who whole whom whose why will wish with within without woman women wonder words
    worker workers would write writing written wrong yesterday yet young your yours
    america american australia britain brazil canada china chinese europe european france french
    german germany india italy japan japanese korea mexico russia spain states ukraine
    january february march april june july august september october november december
    covid pandemic employee insurance university students teacher doctor hospital
    americas automation banker card connection east equipment extract instruments mills middle
    operate plant property safety sciences securities sells surgical west
"""
_OTHER_WORDS = frozenset(_OTHER_WORDS_TEXT.split())
_NO_REPORT = re.compile(r"\b(?:etf|fund|funds)\b|/ADR\b", re.IGNORECASE)  # these file no 10-K
# Capitals that are no ticker in a question about a report.
_SHORT_FORMS_TEXT = """
    eps ceo cfo coo cto usa us uk eu ai it hr esg gaap sec ipo roe roa roi roic ebit ebitda fcf
    dcf pe pb ev cogs capex opex sga rnd rd ytd yoy qoq fy q1 q2 q3 q4 usd eur gbp tax irs etf
    reit ma mda pl bs cf ar ap ppe nol ltd inc llc plc corp co dio dso dpo ccc cash net a i ip
    pcb
"""
_SHORT_FORMS = frozenset(_SHORT_FORMS_TEXT.split())
_NAME_WORD = re.compile(r"[^\W_]+(?:[&'\u2019.-][^\W_]+)*")
_LONGEST = 4  # words of a name that are compared
_ANY, _MORE, _ONE = range(_LONGEST, 0, -1), range(_LONGEST, 1, -1), range(1, 2)
_RARE = 8  # a word in more names than this says too little: "energy", "american"
_LIKENESS = 0.82  # difflib: "starbuks" 0.94, "domnio's" 0.86, "oracel" 0.83; "drove", "Dover" 0.8.
# "telsa" and "cisko" have 0.8 too, but are one slip away from the name.
# How far down the list, which begins with the largest company, a name is looked for when
# the question has less than the whole name.
_LARGE, _LARGEST = 3000, 800
# "revenue in Japan", "its Rail segment", "the Free Flow plan": not whose revenue it is.
_NOT_THE_OWNER = re.compile(
    r"\b(?:in|its|their|from|on|by|per|(?:in|from|on|of|by) the)\s+$", re.IGNORECASE
)
_QUOTED = re.compile(r"[\"\u201c][^\"\u201c\u201d]*[\"\u201d]|\([^)]*\)")


# Short names that `ALIASES` does not take, because in a question about another company they
# can mean something else ("gm" for gross margin).
_SHORT_NAMES = {"gm": "GM", "ge": "GE", "hp": "HPQ"}


@dataclass(frozen=True)
class Listed:
    tickers: tuple[str, ...]  # one for each class of shares, the main one first
    name: str  # as the SEC writes it

    @property
    def ticker(self) -> str:
        return self.tickers[0]


@dataclass(frozen=True)
class Found:
    company: Listed
    start: int  # where the question names it
    end: int
    sure: bool  # as it is listed, or most words of it; not one word that only looks like it
    brand: bool = False  # the question names a brand of the company


def _plain(text: str) -> str:
    """ "Domino's" and "DOMINOS" alike; "AT&T" stays one word."""
    return re.sub(r"['\u2019.]", "", text.lower()).replace("-", " ").strip()


def _without_s(name: str) -> str:
    return name[:-1] if name.endswith("s") else name


class Directory:
    def __init__(self, listed: Iterable[tuple[str, int, str]]) -> None:
        """`listed`: (ticker, number, name), the largest company first, as the SEC lists them.
        A company with several share classes counts once, with its first ticker."""
        found: list[tuple[list[str], str]] = []
        self._tickers: dict[str, int] = {}
        numbers: dict[int, int] = {}
        for ticker, number, name in listed:
            if _NO_REPORT.search(name):
                continue
            if number not in numbers:
                numbers[number] = len(found)
                found.append(([], name))
            found[numbers[number]][0].append(ticker)
            self._tickers[ticker.lower()] = numbers[number]
        self._companies = [Listed(tuple(tickers), name) for tickers, name in found]
        names = [_plain(short_name(c.name)).split() for c in self._companies]
        common = Counter(word for words in names for word in set(words))
        self._whole: dict[str, list[int]] = defaultdict(list)
        self._start: dict[str, list[int]] = defaultdict(list)  # "domino's" of "domino's pizza"
        self._inside: dict[str, list[int]] = defaultdict(list)  # "disney" in "walt disney"
        turned: dict[str, int] = {}
        for i, words in enumerate(names):
            if words:
                self._whole[" ".join(words)].append(i)
            if len(words) == 2 and i < _LARGEST:  # listed as "SCHWAB CHARLES CORP"
                turned.setdefault(" ".join(reversed(words)), i)
            for size in range(1, min(len(words), _LONGEST + 1) if i < _LARGE else 0):
                if size > 1 or common[words[0]] <= _RARE:
                    self._start[" ".join(words[:size])].append(i)
            for word in words[1:] if i < _LARGEST else ():
                if common[word] <= 2 and len(word) > 3:
                    self._inside[word].append(i)
        self._nickname = {
            _plain(other): self._tickers[ticker.lower()]
            for ticker, others in ALIASES.items()
            if ticker.lower() in self._tickers
            for other in others
        }
        for short, ticker in _SHORT_NAMES.items():
            if ticker.lower() in self._tickers:
                self._nickname[short] = self._tickers[ticker.lower()]
        self._brand = {
            _plain(brand): self._tickers[ticker.lower()]
            for ticker, brands in BRANDS.items()
            if ticker.lower() in self._tickers
            for brand in brands
        }
        self._by_letter: dict[str, list[str]] = defaultdict(list)
        for name, first in {**self._whole, **self._start}.items():
            if len(name) >= 5 and first[0] < _LARGE:
                self._by_letter[name[0]].append(name)
        for name, i in turned.items():
            self._whole.setdefault(name, [i])

    def by_ticker(self, ticker: str) -> Listed | None:
        i = self._tickers.get(ticker.lower().replace(".", "-"))
        return None if i is None else self._companies[i]

    def find(self, question: str, limit: int = 3) -> list[Found]:
        """The companies the question may mean, the best first. The longest name wins:
        "Bank of America" is not "America Movil"."""
        quoted = [m.span() for m in _QUOTED.finditer(question)]
        words = [
            w
            for w in _NAME_WORD.finditer(question)
            if not any(start <= w.start() < end for start, end in quoted)
        ]
        shouted = question.upper() == question
        looks: list[tuple[Callable[[str], list[int]], bool, range]] = [
            (self._nicknames, False, _ANY),
            (self._brands, False, _ANY),
            (self._as_symbol, False, _ONE),
            (self._as_listed, False, _MORE),
            (self._alike, True, _MORE),  # "morgen stanley" before Stanley Black & Decker
            (self._as_listed, False, _ONE),
            (self._as_ticker, False, _ONE),
            (self._part, True, _ONE),
            (self._alike, True, _ONE),
        ]
        for look, guess, sizes in looks:
            for size in sizes:
                for first, last in zip(words, words[size - 1 :], strict=False):
                    text = question[first.start() : last.end()]
                    if look == self._as_symbol and shouted:
                        continue
                    if _NOT_THE_OWNER.search(question[: first.start()]):
                        continue
                    if not self._can_be_a_name(text, shouted, guess):
                        continue
                    if _plain(text) in EVERYDAY | _OTHER_WORDS and _in_a_longer_name(
                        question[: first.start()]
                    ):
                        continue
                    if found := look(text):
                        return [
                            Found(
                                self._companies[i],
                                first.start(),
                                last.end(),
                                sure=not guess or size > 1,
                                brand=look == self._brands,
                            )
                            for i in list(dict.fromkeys(found))[:limit]
                        ]
        return []

    def _can_be_a_name(self, text: str, shouted: bool, guess: bool) -> bool:
        """`guess`: the text is not a listed name, so a word that is spelt right is no name."""
        low = _plain(re.sub(r"['\u2019]s$", "", text))
        words = low.split()
        if not words or not re.search(r"[a-z]", low) or low == "united states":
            return False
        if all(map(_nothing, words)) or (guess and _nothing(words[-1])):
            return False
        if guess and all(w in EVERYDAY or _nothing(w) or w in _OTHER_WORDS for w in words):
            return False
        if len(words) > 1:
            return True
        everyday = low in EVERYDAY or low in SHORT_WORDS or low in _OTHER_WORDS
        return not everyday or (text[0].isupper() and not shouted and not guess)

    def _forms(self, text: str) -> list[str]:
        """Without the "s" of "Oracle's" or "oracles", but first as it is: "Starbucks"."""
        name = _plain(text)
        return [name, _without_s(name)] if len(name) > 3 else [name]

    def _nicknames(self, text: str) -> list[int]:
        return [self._nickname[n] for n in self._forms(text) if n in self._nickname]

    def _brands(self, text: str) -> list[int]:
        return [self._brand[n] for n in self._forms(text) if n in self._brand]

    def _as_symbol(self, text: str) -> list[int]:
        """A ticker in capitals: "GE" is General Electric, not GE Vernova."""
        symbol = re.sub(r"['\u2019]s$", "", text)
        if len(symbol) < 2 or not symbol.isupper():
            return []
        return self._as_ticker(symbol, shortest=2)

    def _as_listed(self, text: str) -> list[int]:
        for names in (self._whole, self._start):
            for name in self._forms(text):
                if name in names:
                    return names[name]
        return self._cut_off(text)

    def _cut_off(self, text: str) -> list[int]:
        """ "Exxon" for "exxonmobil"."""
        name = _plain(re.sub(r"['\u2019]s$", "", text))
        longer = [n for n in self._by_letter[name[0]] if n.startswith(name) and n in self._whole]
        fits = len(name) >= 5 and len(longer) == 1 and len(longer[0]) <= 2 * len(name)
        return self._whole[longer[0]] if fits and " " not in longer[0] else []

    def _as_ticker(self, text: str, shortest: int = 4) -> list[int]:
        low = re.sub(r"['\u2019]s$", "", text).lower()
        if len(low) < shortest or low in _SHORT_FORMS or low not in self._tickers:
            return []
        return [self._tickers[low]]

    def _part(self, text: str) -> list[int]:
        return next((self._inside[n] for n in self._forms(text) if n in self._inside), [])

    def _alike(self, text: str) -> list[int]:
        found: dict[str, float] = {}
        owner = re.search(r"['\u2019]s$", text)  # "Domnio's": the "s" can belong to the name
        for name in self._forms(text) if owner else [_plain(text)]:
            if len(name) < 5:
                continue
            near = [n for n in self._by_letter[name[0]] if abs(len(n) - len(name)) <= 2]
            for close in difflib.get_close_matches(name, near, n=3, cutoff=0.8):
                likeness = difflib.SequenceMatcher(None, name, close).ratio()
                if likeness < _LIKENESS and not one_slip(name, close):
                    continue
                found[close] = max(likeness, found.get(close, 0.0))
        best = max(found.values(), default=0.0)
        return [
            (self._whole.get(n) or self._start[n])[0]
            for n, likeness in sorted(found.items(), key=lambda item: -item[1])
            if likeness >= best - 0.05
        ]


def _in_a_longer_name(before: str) -> bool:
    """ "East" after "the Middle" and "States" after "the United", but not "Gap" after "Did"."""
    return re.search(r"\S\s+[A-Z][\w'\u2019-]*\s+$", before) is not None


def _nothing(word: str) -> bool:
    return word in ORDINARY_WORDS or word in WITHOUT_MEANING or word in FRAMING


def question_about(question: str, found: Found, name: str) -> str:
    """The question with the company's name as it is listed. A brand stays: the question is
    about it."""
    if found.brand:
        return question
    text = question[found.start : found.end]
    rest = question[found.end :]
    for word in _plain(short_name(found.company.name)).split()[1:]:  # "Yum brnads"
        after = re.match(r"\s+([A-Za-z]{4,})\b", rest)
        if after and misspelt(after[1].lower(), word):
            rest = rest[after.end() :]
    own = "'s" if re.search(r"['\u2019]s$", text) else ""
    return question[: found.start] + name + own + rest


class Source(Protocol):
    def listed(self) -> list[tuple[str, int, str]]: ...


class ListedCompanies:
    """The directory made from the SEC's list, fetched when it is first needed and again after
    a day. While the SEC cannot be reached the old one stays, or there is none."""

    def __init__(
        self, source: Callable[[], Source], keep_s: float = 86_400, retry_s: float = 300
    ) -> None:
        self._source = source
        self._keep_s = keep_s
        self._retry_s = retry_s
        self._directory: Directory | None = None
        self._next = -math.inf  # when to fetch it, by time.monotonic()
        self._lock = threading.Lock()

    def directory(self) -> Directory | None:
        with self._lock:
            if time.monotonic() >= self._next:
                self._fetch()
            return self._directory

    def _fetch(self) -> None:
        try:
            self._directory = Directory(self._source().listed())
            wait = self._keep_s
        except Exception as e:  # without the list the visitor types the ticker
            log.warning("the SEC's list of companies could not be fetched: %s", e)
            wait = self._retry_s
        self._next = time.monotonic() + wait
