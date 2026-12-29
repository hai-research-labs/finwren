"""How often do the rules that read a table get it right: year and row, and the unit?

    uv run python scripts/eval_tables.py --seed 4

Takes tagged figures of the 42 development reports in data/reports (scripts/build_breakdown.py)
and finds the passage that prints each. A made-up answer gives the figure once with its own year
and once with the year beside it. The first must pass, the second should be stopped
(finsight.checks.tables). Then each amount is given with its own unit, which must stay, and with
another one, which should be corrected (finsight.checks.units). Prints the counts and each right
figure or unit that was lost. No network and no model; about a minute.
"""

from __future__ import annotations

import argparse
import random
import re
from collections import Counter
from functools import partial
from multiprocessing import Pool

from eval_breakdown import StoredReports
from finsight.checks.tables import misplaced
from finsight.checks.units import as_printed
from finsight.rag.parse import chunk_text, html_to_text, split_sections
from finsight.sec.inline import TaggedFact, read_facts
from finsight.sec.parts import year_names

PER_REPORT = 70
SCALES = (("million", 1e6), ("thousand", 1e3), ("", 1.0))
# Their report calls the year after the one it starts in; filings.json has the one it ends in.
NAMED_AFTER_START = {"ROST"}
Outcome = tuple[str, str, int, str, str]  # company, item, year, figure, "" or the fault


def printed_in(passages: list[str], item: str, figure: str) -> str | None:
    """The passage that prints the figure in or right below the row of the item."""
    for passage in passages:
        for m in re.finditer(re.escape(item[:40]), passage):
            if figure in passage[m.start() : m.start() + len(item) + 60]:
                return passage
    return None


def units(facts: list[TaggedFact], passages: list[str]) -> list[tuple[str, str, str, str]]:
    """Kind of figure, whether its unit was right, what became of it, and the answer. Dollars,
    and amounts for one share where the row says so, each with every unit the model writes."""
    out = []
    for fact in facts:
        per_share = fact.unit == "USD/shares"
        if not (fact.unit == "USD" or (per_share and "per share" in fact.row)):
            continue
        printed = [(unit, f"{abs(fact.value) / scale:,.10g}") for unit, scale in SCALES]
        found = (
            (unit, figure, passage)
            for unit, figure in printed
            if len(figure) > 3 and (passage := printed_in(passages, fact.row, figure))
        )
        unit, figure, passage = next(found, ("", "", ""))
        if not passage:
            continue
        right = f"${figure} {unit}".strip()
        for written in dict.fromkeys((right, f"${figure} million", f"${figure} thousand")):
            start = re.sub(r"[:\n]", " ", fact.row[:80]) + ": "
            shown = as_printed(f"{start}{written} [Source 1]", [passage])
            shown = shown.removeprefix(start).removesuffix(" [Source 1]")
            became = "right" if shown == right else "left" if shown == written else "changed"
            kind = "for one share" if per_share else "dollars"
            line = f"{start}{written} -> {shown}"
            out.append((kind, "right" if written == right else "wrong", became, line))
        if len(out) >= 3 * PER_REPORT:
            break
    return out


def check(
    ticker: str, seed: int
) -> tuple[list[tuple[Outcome, Outcome]], list[tuple[str, str, str, str]]]:
    """Each figure with its own year and with the year beside it, and the test of the units."""
    reports = StoredReports()
    html = reports.fetch_html(reports.find_10k(ticker))
    year = int(reports.filings[ticker]["fiscal_year"]) - (ticker in NAMED_AFTER_START)
    sections = split_sections(html_to_text(html, mark_tables=True))
    passages = [p for s in sections for p in chunk_text(s.text, table_headers=True)]
    facts = read_facts(html)
    names = year_names((f.end for f in facts if 350 <= f.days <= 380), year)
    usable = [
        f
        for f in facts
        if re.search("[a-z]{3}", f.row)
        and not re.search("beginning|January 1|opening", f.row, re.IGNORECASE)
        and f.value
        and f.end in names
        and (f.start is None or 350 <= f.days <= 380)
    ]
    random.Random(seed).shuffle(usable)
    out: list[tuple[Outcome, Outcome]] = []
    for fact in usable:
        for _, scale in SCALES:
            figure = f"{abs(fact.value) / scale:,.10g}"
            passage = printed_in(passages, fact.row, figure) if len(figure) > 3 else None
            if passage:
                break
        else:
            continue
        item = re.sub(r"[:\n]", " ", fact.row[:80])
        own = names[fact.end]
        both: list[Outcome] = []
        for asked in (own, own - 1 if own == year else own + 1):
            answer = f"{item}, fiscal year {asked}: ${figure} million [Source 1]"
            fault = misplaced(answer, [passage], [f"{ticker} 10-K FY{year}, Item 8"])
            both.append((ticker, item, asked, figure, fault[0] if fault else ""))
        out.append((both[0], both[1]))
        if len(out) == PER_REPORT:
            break
    return out, units(usable, passages)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1, help="which figures are drawn")
    seed = parser.parse_args().seed
    with Pool() as pool:
        parts = pool.map(partial(check, seed=seed), sorted(StoredReports().filings))
    pairs = [pair for part, _ in parts for pair in part]
    own = Counter(bool(right[4]) for right, _ in pairs)
    other = Counter(bool(wrong[4]) for _, wrong in pairs)
    for right, _ in pairs:
        if right[4]:
            print("stopped by mistake:", *right, sep=" | ")
    print(f"own year:   {own[True]} of {len(pairs)} stopped by mistake")
    print(f"other year: {other[True]} of {len(pairs)} stopped")
    rows = [row for _, part in parts for row in part]
    for kind, was, became, line in rows:
        if was == "right" and became != "right":
            print("right unit lost:", kind, line, sep=" | ")
    counts = Counter(row[:3] for row in rows)
    for kind in ("dollars", "for one share"):
        for was in ("right", "wrong"):
            now = counts[kind, was, "right"]
            total = sum(n for key, n in counts.items() if key[:2] == (kind, was))
            print(f"{kind}, {was} unit written: {now} of {total} shown with the right one")


if __name__ == "__main__":
    main()
