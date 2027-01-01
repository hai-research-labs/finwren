"""The unit of a figure: as the report prints it, and in the unit the question asks for.

`in_printed_scale` runs before the checks. The model sometimes turns a printed "$573.1 million"
into "$573,100 thousand". That is the same amount, but its digits are not in the report, so it
is written as printed first and then checked like any other figure.

`as_printed` corrects a unit that the model made up. The model learned to write amounts of
money, and puts "$" and "million" on days, customers and prices per ton too. The row of the
figure and the heading of its table say what the unit is:

    Rental car days, fiscal year 2025: $88 million [Source 1]     ->  88 million
    Diluted earnings per share, fiscal 2025: $12.49 million ...   ->  $12.49

`in_asked_unit` adds a second unit. FinanceBench-style questions often name a unit ("in USD
billions"), while 10-Ks mostly state amounts in millions or thousands. The model copies the
report's unit, which is right for checking against the source, so the cited value is kept and
the asked-for unit is added:

    Answer: $94,827 million [Source 1]   ->   Answer: $94,827 million ($94.83 billion) [Source 1]

The last two run after every check, so an added value is never mistaken for an ungrounded figure.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}

_ASKED = re.compile(
    r"\b(?:in|as|using)\s+(?:(?:usd|us\$|\$|u\.s\. dollars|dollars)\s+)?"
    r"(thousand|million|billion)s?\b",
    re.IGNORECASE,
)
_ANSWER_LINE = re.compile(r"^(?P<head>\s*Answer:\s*)(?P<body>.*)$", re.IGNORECASE | re.MULTILINE)
_AMOUNT = re.compile(
    r"(?P<cur>\$|USD\s?)?(?P<num>-?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>thousand|million|billion)s?\b",
    re.IGNORECASE,
)


_WRITTEN = re.compile(r"\d\)?\s*(thousand|million|billion)s?\b", re.IGNORECASE)
_SHORT = re.compile(r"\d\)?\s*(?:trillions?|[kmbt]|mm|[mbt]n)\b", re.IGNORECASE)

# "Net income (loss)" is the name of the line, not a statement that there was a loss.
_LINE_NAME = re.compile(r"\((?:loss|losses|decrease)\)", re.IGNORECASE)
_LOSS = re.compile(r"\bloss|negative", re.IGNORECASE)
_FALL = re.compile(r"decreas|declin|\bfell\b|\bdown\b|shrank|shrunk", re.IGNORECASE)


def says_negative(text: str, *, growth: bool) -> bool:
    """The words make the figure negative: "net loss of $5 million". A fall does so only for
    growth ("sales fell by 5%"): "net income decreased to $5 million" is still a profit."""
    text = _LINE_NAME.sub(" ", text)
    return bool(_LOSS.search(text) or (growth and _FALL.search(text)))


def written_unit(amount: str) -> str | None:
    """'$1.2 billion' -> 'billion', '$(56) million' -> 'million'."""
    m = _WRITTEN.search(amount)
    return m.group(1).lower() if m else None


def has_other_unit(amount: str) -> bool:
    """'$1.2B', '300 mn' and '$1.2 trillion' have a unit that is not read as one of SCALES."""
    return bool(_SHORT.search(amount))


def asked_unit(question: str) -> str | None:
    """'What was revenue in USD billions?' -> 'billion'."""
    m = _ASKED.search(question)
    return m.group(1).lower() if m else None


def _format(value: float) -> str:
    if abs(value) >= 100:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def in_asked_unit(question: str, answer: str) -> str:
    """Add the amount in the question's unit after the first amount on the Answer line."""
    unit = asked_unit(question)
    if unit is None:
        return answer
    line = _ANSWER_LINE.search(answer)
    if line is None:
        return answer
    body = line.group("body")
    amount = _AMOUNT.search(body)
    if amount is None or amount.group("unit").lower() == unit:
        return answer
    value = float(amount.group("num").replace(",", ""))
    converted = value * SCALES[amount.group("unit").lower()] / SCALES[unit]
    currency = "$" if amount.group("cur") else ""
    added = f" ({currency}{_format(converted)} {unit})"
    new_body = body[: amount.end()] + added + body[amount.end() :]
    start, end = line.span("body")
    return answer[:start] + new_body + answer[end:]


# ---- the scale that the report prints ----------------------------------------------------

_CITED = re.compile(r"\[Source (\d+)")
_PRINTED = re.compile(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?![\d%]|[.,]\d| ?%| \| ?%)")


def in_printed_scale(answer: str, sources: Sequence[str]) -> str:
    """Write an amount whose digits the cited passages lack as they do: in a larger unit.
    Calculations stay as they are: their inputs belong together."""
    if _ANSWER_LINE.search(answer):
        return answer
    out = []
    for line in answer.split("\n"):
        cited = {int(n) - 1 for n in _CITED.findall(line)}
        printed = {n for i in cited if 0 <= i < len(sources) for n in _PRINTED.findall(sources[i])}
        for amount in reversed(list(_AMOUNT.finditer(line))):
            line = line[: amount.start()] + _rescaled(amount, printed) + line[amount.end() :]
        out.append(line)
    return "\n".join(out)


def _rescaled(amount: re.Match[str], printed: Collection[str]) -> str:
    if amount["num"].lstrip("-") in printed:
        return amount[0]
    written = SCALES[amount["unit"].lower()]
    value = float(amount["num"].replace(",", "")) * written
    for unit, scale in SCALES.items():
        # Only with decimals and three digits: "573.1" is this amount, "2.9" can be anything.
        for number in sorted(n for n in printed if scale > written and "." in n and len(n) > 3):
            if math.isclose(float(number.replace(",", "")) * scale, abs(value), rel_tol=1e-9):
                sign = "-" if value < 0 else ""
                return f"{amount['cur'] or ''}{sign}{number} {unit}"
    return amount[0]


# ---- the unit that the report prints ------------------------------------------------------

_CLAIM = re.compile(
    r"^(?P<label>(?!\s*(?:Inputs|Formula|Answer)\b)[^\n:=]*):[ \t]*"
    r"(?P<sign>[-(]*)(?P<cur>\$?)[ \t]*"
    r"(?P<sign2>[-(]*)(?P<num>\d[\d,]*(?:\.\d+)?)(?P<close>\)?)"
    r"(?:[ \t]*(?P<scale>thousand|million|billion)s?\b)?"
    r"(?P<rest>[^\n%]*?\[Source (?P<source>\d+)[^\n]*)$",
    re.MULTILINE | re.IGNORECASE,
)
# An amount for one share or ton is printed in dollars, whatever the heading of the table says.
# "Per store" and "per day" are left out: those can be in thousands.
_RATE = re.compile(
    r"\bEPS\b|\bper (?:[a-z-]+ ){0,3}?(?:share|unit|ton|tonne|barrel|bbl|boe|mcfe?|mmbtu|gallon"
    r"|pound|hour|mile|carload|ounce|foot)\b",
    re.IGNORECASE,
)
_THINGS = (
    r"(?:days|headcount|lives|miles|tons|gtms|rtms|barrels|gallons|carloads|rooms|nights"
    r"|shipments|deliveries|employees|associates)"
)
# "Rental car days", "Store count". Not "Payments to employees".
_PLACE = r"(?: (?:in|at|outside) .*)?$"  # "Retail stores in China"
_COUNT = re.compile(rf"\bcount$|\bnumber of\b|\b{_THINGS}{_PLACE}", re.IGNORECASE)
# These also name a line of a table of sales: "Direct customers | $6,265".
_BUYER = re.compile(
    r"\b(?:customers|subscribers|members|participants|stores|restaurants|warehouses|locations"
    r"|hotels)" + _PLACE,
    re.IGNORECASE,
)
_SHARES = re.compile(
    r"^(?!.*\bpar value\b).*\bshares\b.*\b(?:outstanding|used (?:to|in)|authorized)\b"
    r"|\baverage (?:[a-z]+ ){0,3}shares\b|\bdenominator\b|\banti-?dilutive\b",
    re.IGNORECASE,
)
# "Shares repurchased" is a number of shares in one report and dollars in the next.
_SHARES_OR_DOLLARS = re.compile(
    r"\bshares (?:re)?(?:purchased|issued|acquired|retired|sold|withheld)\b", re.IGNORECASE
)
_AMOUNT_OF = re.compile(
    r"\b(?:from|to|with|by|for|on|value|sales|revenues?(?! (?:ton|passenger)[- ])|costs?"
    r"|expenses?|fees|price|payments?|compensation|proceeds|dividends?|income|profit|loss(?:es)?"
    r"|earnings|assets)\b",
    re.IGNORECASE,
)
# In the label of a row: "Medical customers (in thousands)", "Revenue ton-miles (billions)".
_ROW_SCALE = re.compile(r"\([^()]{0,20}\b(thousand|million|billion)s\)", re.IGNORECASE)
# In a heading: "(In millions, except per share data)", "$ in billions", "($000)".
_HEADING_SCALE = re.compile(
    r"(?:\bin |[($] ?|^)(?P<scale>thousand|million|billion)s\b|(?P<zeros>\$ ?000|\(000)",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r"[,;|]|\band\b")
_ASIDE = re.compile(r"\s*[\[(][^\])]*[\])]")
_CELL_NUMBER = re.compile(r"[-($\s]*(\d[\d,]*(?:\.\d+)?)[)%\s]*")
_WITH_AMOUNT = re.compile(r"\([^()]*\d[^()]*\)")  # "Dividends ($2.80 per ordinary share)"
_YEAR = re.compile(r"(?:FY ?)?(?:19|20)\d{2}\*?")
_LARGEST = 2e13  # dollars; no company has more of anything, so the heading is for other rows
# The same for shares, and for shops and people: "Retail unit counts | 10,955" in millions?
_MOST_SHARES, _MOST_PLACES = 1e11, 1e8
_PLACES = re.compile(
    r"\bunit counts?\b"
    r"|\b(?:number|count) of (?:[a-z]+ )?(?:stores|restaurants|hotels|employees)\b"
    r"|\b(?:store|restaurant|hotel|warehouse|employee|head) ?count\b",
    re.IGNORECASE,
)


NO_UNIT = "The passage does not say whether this is in thousands or millions."


@dataclass(frozen=True)
class _Row:
    label: str
    money: bool  # "$" stands in the row
    headings: tuple[str, ...]  # the lines above that can name the unit, the nearest first
    columns: bool  # one of them names the years of the columns


def as_printed(answer: str, sources: Sequence[str], question: str = "") -> str:
    """Each line "item, year: $88 million [Source 1]" with the unit of the cited table. A unit
    is changed only when the row or the heading says another one."""
    if re.search(r"^\s*Formula:", answer, re.MULTILINE):
        return answer  # the inputs are brought to one unit by the calculator
    unknown: list[bool] = []
    single = len(_CLAIM.findall(answer)) == 1

    def corrected(m: re.Match[str]) -> str:
        n = int(m["source"])
        if not (m["cur"] or m["scale"]) or not 1 <= n <= len(sources):
            return m[0]
        row = _find_row(m["label"], m["num"], sources[n - 1])[1]
        if row is None:
            return m[0]
        written = (m["scale"] or "").lower()
        money, scale = _unit(m["label"], row, question if single else "")
        if money and not (scale and written):
            scale = "" if scale == "" else written
        elif scale is None:
            scale = ""
            unknown.append(not row.columns)
        if scale and _too_large(m["num"], scale, m["label"]):
            money, scale = row.money, ""
        cur = m["cur"] if money else ""
        if (cur, scale) == (m["cur"], written):
            return m[0]
        amount = f"{m['sign']}{cur}{m['sign2']}{m['num']}{m['close']}"
        return f"{m['label']}: {amount}{' ' + scale if scale else ''}{m['rest']}"

    answer = _CLAIM.sub(corrected, answer)
    return f"{answer}\n\n{NO_UNIT}" if any(unknown) else answer


# A number of times or a share, which no "in millions" of the heading is about.
_PURE = re.compile(
    r"\b(?:ratio|turnover|multiple)\b| / |\bdays (?:sales|payables?|inventory|supply|cash)\b",
    re.IGNORECASE,
)
_TRILLIONS = re.compile(r"\btrillions?\b", re.IGNORECASE)  # not one of SCALES
_SHARE_OF = re.compile(r"\b(?:percent(?:age)?|margin|rate|yield)\b", re.IGNORECASE)
_IN_DOLLARS = re.compile(r"\$|\bdollars\b|\bUSD\b", re.IGNORECASE)


def with_unit(label: str, printed: str, passage: str) -> str | None:
    """A figure of a table with the unit that its row or heading gives: "1,144" -> "1,144
    million". None when the passage does not say it clearly."""
    if printed.endswith("%"):
        return printed
    if "%" in label:
        return f"{printed}%"
    if _SHARE_OF.search(label) or _TRILLIONS.search(label):
        return None
    if _PURE.search(label):
        return printed
    if "(dollars)" in label.lower():
        return f"-${printed[1:]}" if printed.startswith("-") else f"${printed}"
    row = _find_row(label, printed.lstrip("-"), passage)[1]
    if row is None:
        return None
    money, scale = _unit(label, row, "")
    dollars = money and (row.money or any(map(_IN_DOLLARS.search, (label, *row.headings))))
    if money and not scale and not (dollars and scale == ""):
        return None
    if scale and _too_large(printed, scale, label):
        return None  # "$130,000 billion": the "billion" belongs to another row
    if dollars and not row.money and _SHARES_OR_DOLLARS.search(label):
        return None  # only the heading says "dollars"
    amount = printed.replace("-", "-$") if printed.startswith("-") else f"${printed}"
    return f"{amount if dollars else printed}{f' {scale}' if scale else ''}"


def _too_large(printed: str, scale: str, label: str) -> bool:
    most = _LARGEST
    if _SHARES_OR_DOLLARS.search(label):
        most = _MOST_SHARES
    elif _PLACES.search(label):
        most = _MOST_PLACES
    return float(re.sub(r"[^\d.]", "", printed)) * SCALES[scale] > most


def _unit(label: str, row: _Row, question: str) -> tuple[bool, str | None]:
    """Whether it is money, and "million", "" (none) or None (the passage does not say)."""
    names = (row.label, label)
    own = next((m[1].lower() for n in names if (m := _ROW_SCALE.search(n))), None)
    shares = not row.money and any(_SHARES.search(n) for n in names)
    counted = shares or (not row.money and any(_counts(n, row.headings) for n in names))
    if not counted and any(_RATE.search(_WITH_AMOUNT.sub("", n)) for n in (*names, question)):
        return True, own or ""
    scale = own or _heading_scale(row, counted, shares)
    return not counted, scale


def _counts(label: str, headings: Sequence[str]) -> bool:
    """The label names things that are counted, in one of its parts: "Administrative services
    only, Medical Customers"."""
    of_sales = any(_AMOUNT_OF.search(h) for h in headings)
    parts = [p.strip() for p in _ASIDE.sub("", label).split(",")]
    return any(
        (_COUNT.search(p) or (_BUYER.search(p) and (_ROW_SCALE.search(label) or not of_sales)))
        and not _AMOUNT_OF.search(p)
        for p in parts
    )


def _heading_scale(row: _Row, counted: bool, shares: bool) -> str | None:
    """The unit named by the nearest heading: for "(Dollars in millions, shares in thousands,
    except store count)" that is "million", "thousand" for shares, and "" for stores."""
    for line in row.headings:
        found: dict[bool, set[str]] = {True: set(), False: set()}  # for shares, for the others
        for clause in _CLAUSE.split(line.replace("per share", "")):
            for m in _HEADING_SCALE.finditer(clause):
                of_shares = bool(re.search(r"\bshares?\b", clause, re.IGNORECASE))
                found[of_shares].add((m["scale"] or "thousand").lower())
        if not (found[True] or found[False]):
            continue
        if shares and len(found[True]) == 1:
            return found[True].pop()
        _, _, exceptions = line.lower().replace("per share", "").partition("except")
        if counted and _stems(exceptions) & _stems(row.label):
            return ""
        return found[False].pop() if len(found[False]) == 1 else None
    return None


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{4,}", text.lower())}


def words_shared_with_row(label: str, number: str, passage: str) -> int:
    """How many words the label has in common with the row that prints the number: 0 when no
    row of the passage does."""
    return _find_row(label, number, passage)[0]


def _find_row(label: str, number: str, passage: str) -> tuple[int, _Row | None]:
    """The row that prints the number and shares most words with the label of the answer, and
    how many they share."""
    lines = [[c.strip() for c in line.split(" | ")] for line in passage.split("\n")]
    asked = _stems(label)
    best: tuple[int, _Row | None] = 0, None
    for i, cells in enumerate(lines):
        if number not in [m[1] for c in cells if (m := _CELL_NUMBER.fullmatch(c))]:
            continue
        # A table with one cell on each line has the label some lines above the figure.
        start = next((j for j in range(i, -1, -1) if _named(lines[j])), None)
        if start is None:
            continue
        name = next(c for c in lines[start] if _is_name(c))
        shared = len(asked & _stems(name))
        if shared > best[0]:
            money = any("$" in c for line in lines[start : i + 1] for c in line if c != name)
            best = shared, _Row(name, money, *_headings(lines[:start]))
    return best


def _is_name(cell: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2}", cell))


def _named(cells: Sequence[str]) -> bool:
    return any(_is_name(c) for c in cells)


def _headings(above: Sequence[Sequence[str]]) -> tuple[tuple[str, ...], bool]:
    """The lines above a row that are no rows themselves, up to the start of its table."""
    out: list[str] = []
    names_columns = False
    for cells in reversed(above):
        numbers = [c for c in cells if _CELL_NUMBER.fullmatch(c)]
        years = [c for c in numbers if _YEAR.fullmatch(c)]
        if len(numbers) > len(years):
            if names_columns:
                break  # a row of the table before
            continue
        names_columns = names_columns or bool(years)
        line = " | ".join(cells)
        if len(line.split()) <= 40:
            out.append(line)
    return tuple(out), names_columns
