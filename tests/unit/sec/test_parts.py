"""finsight.sec.parts: figures of segments, products and regions, without the model."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from finsight.llm import FakeLLM
from finsight.schemas import AskRequest, AskResponse
from finsight.sec.edgar import EdgarError, FilingRef
from finsight.sec.inline import TaggedFact
from finsight.sec.parts import (
    Found,
    Kind,
    PartFigure,
    PartsLookup,
    find,
    part_figures,
    parts_info,
    read,
)
from finsight.sec.series import SeriesLookup
from finsight.service import AnswerService

COMPANIES = {"NUE": "NUCOR CORP"}
SALES = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
AXES = {
    "segment": "us-gaap:StatementBusinessSegmentsAxis",
    "product": "srt:ProductOrServiceAxis",
    "region": "srt:StatementGeographicalAxis",
}
OWN = '<xbrldi:explicitMember dimension="srt:ConsolidationItemsAxis">us-gaap:OperatingSegmentsMember</xbrldi:explicitMember>'  # noqa: E501
LABELS = {
    "Mills": "Steel Mills",
    "Products": "Steel Products",
    "Raw": "Raw Materials",
    "US": "U.S.",
    "Medical": "Bars and Wire",
    "Global": "Global Tubes Division",
    "Service": "Services",
    "Phone": "iBeam",
    "Club": "Club",
    "Trade": "Business Group",
}
MEASURES = {SALES: "Net sales", "us-gaap:Revenues": "Total revenues"}
# (kind, member, tag, million dollars, the segment's own measure)
Row = tuple[str, str, str, int, bool]
ROWS: list[Row] = [
    ("segment", "Mills", SALES, 20_003, False),
    ("segment", "Mills", "us-gaap:OperatingIncomeLoss", 2_100, True),
    ("segment", "Products", SALES, 9_500, False),
    ("segment", "Raw", SALES, 1_800, False),
    ("segment", "Raw", SALES, 11_000, True),
    ("region", "US", SALES, 28_000, False),
    ("product", "Medical", SALES, 700, False),
    ("segment", "Global", SALES, 640, False),
    ("product", "Service", SALES, 55, False),
    ("segment", "Global", "us-gaap:OperatingIncomeLoss", -19, True),
    ("product", "Phone", SALES, 20, False),
    ("segment", "Club", SALES, 480, True),
    ("segment", "Trade", SALES, 77, False),
    ("segment", "Club", "us-gaap:Revenues", 490, True),
]


def report(year: int, scale: int = 1, rows: Sequence[Row] = ROWS) -> str:
    """A 10-K that gives each figure for three years; the earlier ones are 1 or 2 million more."""
    contexts, figures = [], []
    for i, (kind, member, tag, value, own) in enumerate(rows):
        for back in range(3):
            contexts.append(
                f'<xbrli:context id="c{i}-{back}"><xbrli:entity><xbrli:segment>'
                f'<xbrldi:explicitMember dimension="{AXES[kind]}">x:{member}'
                f"</xbrldi:explicitMember>{OWN if own else ''}</xbrli:segment></xbrli:entity>"
                f"<xbrli:period><xbrli:startDate>{year - back}-01-01</xbrli:startDate>"
                f"<xbrli:endDate>{year - back}-12-31</xbrli:endDate></xbrli:period></xbrli:context>"
            )
            amount = abs(value) * scale + back
            figures.append(
                f'<ix:nonFraction name="{tag}" contextRef="c{i}-{back}" unitRef="usd" scale="6"'
                f"{' sign="-"' if value < 0 else ''}>{amount:,}</ix:nonFraction>"
            )
    unit = '<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
    return f"<html>{''.join(contexts)}{unit}{''.join(figures)}</html>"


class Reports:
    """The SEC's site, with 10-Ks for fiscal 2024 and 2025."""

    def __init__(self) -> None:
        self.downloads = 0

    def find_10k(self, ticker: str, fiscal_year: int | None = None) -> FilingRef:
        year = fiscal_year or 2025
        if year not in (2024, 2025):
            raise EdgarError(f"No 10-K found for {ticker} (fiscal year {year})")
        return FilingRef(
            ticker, "NUCOR CORP", 73309, f"a-{year}", "a.htm", "", year, f"{year + 1}-02-27"
        )

    def fetch_html(self, ref: FilingRef) -> str:
        self.downloads += 1
        return report(ref.fiscal_year, 1 if ref.fiscal_year == 2025 else 2)

    def fetch_labels(self, ref: FilingRef) -> dict[str, Any]:
        tags = {f"x_{m}": {"lang": {"en-us": {"role": {"label": n}}}} for m, n in LABELS.items()}
        for name, words in MEASURES.items():
            tags[name.replace(":", "_")] = {"lang": {"en-us": {"role": {"terseLabel": words}}}}
        return {"instance": {"a.htm": {"tag": tags}}}

    def lookup(self, ticker: str) -> tuple[int, str]:
        raise EdgarError("offline")

    def company_facts(self, cik: int) -> dict[str, Any]:
        raise EdgarError("offline")


def ask(
    question: str, reports: Reports | None = None, directory: Path | None = None
) -> AskResponse:
    reports = reports or Reports()
    service = AnswerService(FakeLLM(reply="should not be called"))
    service.series = SeriesLookup(lambda: reports, lambda: COMPANIES)
    service.parts = PartsLookup(lambda: reports, directory)
    return service.answer(AskRequest(question=question))


@pytest.mark.parametrize(
    ("question", "figure"),
    [
        ("What was Nucor's revenue in its Steel Mills segment in fiscal 2025?", "$20,003 million"),
        ("nucor steel mill sales FY25", "$20,003 million"),
        ("how much net sales did Nucor make from steel mills in 2024", "$40,006 million"),
        ("Nucor steel mills operating profit 2025", "$2,100 million"),
        ("Nucor's revenue in the United States in 2025", "$28,000 million"),
        ("Nucor US sales 2025", "$28,000 million"),
        ("Nucor global tubes revenue", "$640 million"),  # no year: the latest report
        ("Nucor tubes revenue 2025", "$640 million"),  # "Global Tubes Division"
        ("Nucor services revenue 2025", "$55 million"),
        ("Nucor steel mills net sales for the year ended December 31, 2024", "$40,006 million"),
        ("Nucor Steel Mills business unit sales 2025", "$20,003 million"),
        ("Nucor Business revenue 2025", "$77 million"),  # as "Verizon Business revenue"
    ],
)
def test_a_part_is_answered_from_the_reports_tags(question: str, figure: str) -> None:
    result = ask(question)
    assert not result.refused and result.verification == "sec_verified"
    assert figure in result.answer
    assert result.series is not None
    assert result.series.points[0].filing_url is not None


def test_a_part_given_in_two_ways_shows_both() -> None:
    result = ask("Nucor raw materials revenue 2025")
    assert "FY2025: $1,800 million (its part of the company's total revenue)" in result.answer
    assert "FY2025: $11,000 million (before eliminations)" in result.answer
    assert "fiscal 2025, as" in result.answer


def test_a_word_shared_with_the_companys_name_is_not_lost() -> None:
    """Found on staging: "CVS Health Services segment" showed the product line "Services"."""
    end = "2023-12-31"
    figures = [
        PartFigure("revenue", "Services", "Services", "product", 2023, end, 12.0, False),
        PartFigure("revenue", "Health Services", "", "segment", 2023, end, 187.0, False),
    ]
    companies = {"CVS": "CVS HEALTH Corp"}

    def found(question: str) -> tuple[list[float], tuple[str, ...]] | None:
        reading = read(question, "CVS", companies)
        hit = find(reading, figures, 2023, companies) if reading else None
        return ([f.value for f in hit.figures], hit.parts) if hit else None

    assert found("CVS Health Services segment revenue 2023") == ([187.0], ())
    assert found("CVS Health Services revenue 2023") == ([], ("Services", "Health Services"))
    # The questions offered then, and a name that ends before the part begins.
    assert found("CVS Health Corp Services revenue 2023") == ([12.0], ())
    assert found("CVS Health Corp Health Services revenue 2023") == ([187.0], ())
    assert found("CVS Health's services revenue 2023") == ([12.0], ())
    assert found("CVS services segment revenue 2023") == ([], ("Health Services",))


def test_two_measures_of_one_segment_are_told_apart() -> None:
    result = ask("Nucor club sales 2025")  # as "Walmart U.S. net sales", found on staging
    assert 'FY2025: $480 million ("Net sales" in the report)' in result.answer
    assert '$490 million ("Total revenues" in the report)' in result.answer


@pytest.mark.parametrize(
    ("second", "notes"),
    [
        (
            "Net sales",
            [
                'as a region, "Total revenues" in the report',
                'as a segment, "Net sales" in the report',
            ],
        ),
        # One name for both: only the way they are given tells them apart.
        (
            "Total revenues",
            [
                "as a region, its part of the company's total revenue",
                "as a segment, its part of the company's total revenue",
            ],
        ),
    ],
)
def test_a_region_and_a_segment_with_one_name_say_what_the_report_calls_them(
    second: str, notes: list[str]
) -> None:
    """Issue #135: "Walmart US net sales 2024" did not say which figure is net sales."""

    def figure(kind: Kind, value: float, named: str) -> PartFigure:
        return PartFigure("revenue", "U.S.", "U.S.", kind, 2024, "2024-01-31", value, False, named)

    figures = (figure("region", 532e9, "Total revenues"), figure("segment", 441e9, second))
    info = parts_info(
        Found("revenue", 2024, figures),
        "Walmart",
        FilingRef("WMT", "Walmart", 1, "1-1", "", "", 2024),
    )
    assert [p.note for p in info.points] == notes


def test_the_figure_of_another_year_in_the_same_report_is_not_shown() -> None:
    """Each report gives three years; only the year asked for may be called SEC verified."""
    answer = ask("Nucor steel mills revenue 2025").answer
    assert "$20,003 million" in answer
    assert "20,004" not in answer and "20,005" not in answer


def fact(member: str, value: float, row: str = "", tag: str = SALES) -> TaggedFact:
    part = ((AXES["segment"], f"x:{member}"),)
    return TaggedFact(tag, value * 1e6, "USD", date(2025, 1, 1), date(2025, 12, 31), part, row)


def figures_of(facts: Sequence[TaggedFact], words: dict[str, str]) -> list[tuple[str, float]]:
    names = {f"x:{k}": v for k, v in words.items()}
    return [(f.part, f.value / 1e6) for f in part_figures(facts, names, 2025)]


def test_a_row_tagged_as_another_part_is_left_out() -> None:
    """Zoetis's report for 2025 tags the row "Horses" as dogs and cats, and the other way round."""
    words = {"Pets": "Dogs and Cats", "Horses": "Horses", "Other": "Other Animals"}
    rows = [
        fact("Pets", 285, "Horses"),
        fact("Horses", 5_993, "Dogs and Cats (a)"),
        fact("Other", 40, "All others"),  # printed in other words, which contradicts nothing
        fact("Pets", 5_993, "Dogs & Cats"),
        fact("Horses", 285),
    ]
    assert figures_of(rows, words) == [
        ("Other Animals", 40.0),
        ("Dogs and Cats", 5_993.0),
        ("Horses", 285.0),
    ]


def test_a_dash_in_the_table_is_not_a_figure() -> None:
    words = {"New": "New Drug"}
    assert figures_of([fact("New", 0)], words) == []


def test_a_companys_own_tag_for_sales_counts_as_revenue() -> None:
    """Nucor files a segment's "Total sales" under a tag of its own."""
    words = {"Mills": "Steel Mills", "TotalSales": "Total sales", "Costs": "Cost of sales"}
    rows = [fact("Mills", 25_000, tag="x:TotalSales"), fact("Mills", 900, tag="x:Costs")]
    assert figures_of(rows, words) == [("Steel Mills", 25_000.0)]


@pytest.mark.parametrize(
    ("question", "parts", "values", "choices"),
    [
        # Two parts begin with the word, so neither is meant for sure.
        ("electrical", ["Electrical Americas", "Electrical Global"], [], [0, 1]),
        ("electrical global", ["Electrical Americas", "Electrical Global"], [2.0], []),
        ("trucking", ["Trucking Operating Segment", "Rail"], [1.0], []),
        ("america", ["Americas", "EMEA"], None, []),
        ("americas", ["Americas", "EMEA"], [1.0], []),
        ("autocad lt", ["AutoCAD and AutoCAD LT", "Fusion"], [], [0]),
        ("services", ["Applied Global Services", "Systems"], [], [0]),
    ],
)
def test_a_similar_name_is_not_taken_for_the_part(
    question: str, parts: list[str], values: list[float] | None, choices: list[int]
) -> None:
    figures = [
        PartFigure("revenue", part, part, "segment", 2025, "2025-12-31", value, False)
        for value, part in enumerate(parts, 1)
    ]
    reading = read(f"Nucor {question} revenue 2025", "NUE", COMPANIES)
    hit = find(reading, figures, 2025, COMPANIES) if reading else None
    assert (hit and [f.value for f in hit.figures]) == values
    assert (hit.parts if hit else ()) == tuple(parts[i] for i in choices)


@pytest.mark.parametrize(
    ("question", "kind", "found"),
    [
        ("Nucor other revenue 2025", "region", False),  # the last row of a table of countries
        ("Nucor other region revenue 2025", "region", True),
        ("Nucor other revenue 2025", "product", True),
        ("Nucor other operating income 2025", "segment", False),  # a line of the statements
        ("Nucor other segment operating income 2025", "segment", True),
    ],
)
def test_other_is_a_part_only_when_the_question_says_so(
    question: str, kind: Kind, found: bool
) -> None:
    item = "operating_income" if "operating" in question else "revenue"
    reading = read(question, "NUE", COMPANIES)
    assert reading is not None
    figure = PartFigure(item, "Other", "Other", kind, 2025, "2025-12-31", 7.0, True)
    hit = find(reading, [figure], 2025, COMPANIES)
    assert bool(hit and hit.figures) == found


def test_a_loss_has_its_sign_before_the_dollar() -> None:
    assert "FY2025: -$19 million" in ask("Nucor global tubes operating loss 2025").answer


def test_a_name_keeps_its_capitals() -> None:
    assert ask("Nucor ibeam sales 2025").answer.startswith("iBeam revenue of NUCOR CORP")


@pytest.mark.parametrize(
    ("question", "choices"),
    [
        (
            "Nucor steel revenue 2025",
            ["Nucor Corp Steel Mills revenue 2025", "Nucor Corp Steel Products revenue 2025"],
        ),
        # A larger part of the company than the one asked for is not its figure.
        ("Nucor wire sales 2025", ["Nucor Corp Bars and Wire revenue 2025"]),
    ],
)
def test_an_unclear_name_gets_a_question_back(question: str, choices: list[str]) -> None:
    result = ask(question)
    assert result.refused and result.reason == "ambiguous"
    assert result.suggestions == choices
    for choice in choices:
        assert not ask(choice).refused


@pytest.mark.parametrize(
    "question",
    [
        "Nucor revenue 2025",
        "Nucor steel mills cost of sales 2025",
        "Nucor steel mills share of sales in 2025",
        "growth of Nucor's steel mills sales in 2025",
        "Nucor sales in the US excluding steel mills in 2025",
        "Nucor sales in Canada in 2025",
        "Nucor steel mills tons sold in 2025",
        "How does Nucor recognize revenue?",
        "Nucor steel mills revenue 2019",  # no such report here
        "Nucor steel mills unit sales 2025",  # pieces, not dollars
        "Nucor services segment revenue 2025",  # "Services" is a product line
        "Nucor steel mills sales for the nine months ended September 30, 2025",
        "Nucor steel mills sales for the year ended June 30, 2025",
    ],
)
def test_other_questions_go_to_the_search(question: str) -> None:
    result = ask(question)
    assert result.reason == "no_sources"


def test_whole_company_questions_do_not_load_a_report() -> None:
    assert read("Nucor revenue 2025", "NUE", COMPANIES) is None
    assert read("Nucor total net sales in fiscal 2025", "NUE", COMPANIES) is None


def test_a_report_is_read_once_and_kept(tmp_path: Path) -> None:
    reports = Reports()
    for _ in range(2):  # the second time as after a restart
        assert not ask("Nucor steel mills revenue 2025", reports, tmp_path).refused
    assert reports.downloads == 1
    (kept,) = tmp_path.glob("*.json")
    kept.write_text('{"reader": 0, "figures": []}', "utf-8")  # by an older release
    assert not ask("Nucor steel mills revenue 2025", reports, tmp_path).refused
    assert reports.downloads == 2


def test_the_search_answers_when_the_sec_is_unreachable() -> None:
    class Broken(Reports):
        def find_10k(self, ticker: str, fiscal_year: int | None = None) -> FilingRef:
            raise EdgarError("GET https://data.sec.gov -> HTTP 503")

    result = ask("Nucor steel mills revenue 2025", Broken())
    assert result.reason == "no_sources"
    assert result.trace is not None
    assert "report tags" in [s.name for s in result.trace.steps]


# ---- a part within a part ---------------------------------------------------------------

NIKE = {"NKE": "NIKE, Inc."}
SUBSEGMENT = "us-gaap:SubsegmentsAxis"
NIKE_WORDS = {
    "x:Brand": "NIKE Brand",
    "x:Converse": "CONVERSE",
    "x:China": "GREATER CHINA",
    "x:North": "NORTH AMERICA",
    "x:Shoes": "Footwear",
    "x:Shops": "Sales to Wholesale Customers",
}


def crossed(value: float, tag: str = SALES, **members: str) -> TaggedFact:
    """A figure in millions tagged for several parts at once: segment="Brand", sub="China"."""
    axes = {**AXES, "sub": SUBSEGMENT, "channel": "us-gaap:ContractWithCustomerSalesChannelAxis"}
    where = tuple((axes[kind], m if ":" in m else f"x:{m}") for kind, m in sorted(members.items()))
    return TaggedFact(tag, value * 1e6, "USD", date(2025, 1, 1), date(2025, 12, 31), where, "")


NIKE_FACTS = [
    crossed(44_436, segment="Brand"),
    crossed(2_346, segment="Converse"),
    crossed(7_547, segment="Brand", sub="China"),
    crossed(18_353, segment="Brand", sub="North"),
    crossed(5_416, segment="Brand", sub="China", product="Shoes"),
    crossed(4_081, segment="Brand", sub="China", channel="Shops"),
    crossed(31_237, product="Shoes"),
    crossed(18_749, region="country:US"),
]


def ask_nike(question: str) -> tuple[list[tuple[str, float]], tuple[str, ...]] | None:
    return ask_facts(f"Nike {question} 2025", NIKE_FACTS, NIKE_WORDS, NIKE)


def ask_facts(
    question: str, facts: Sequence[TaggedFact], words: dict[str, str], company: dict[str, str]
) -> tuple[list[tuple[str, float]], tuple[str, ...]] | None:
    (ticker,) = company
    reading = read(question, ticker, company)
    hit = find(reading, part_figures(facts, words, 2025), 2025, company) if reading else None
    return ([(f.title("revenue"), f.value / 1e6) for f in hit.figures], hit.parts) if hit else None


@pytest.mark.parametrize(
    ("question", "title", "value"),
    [
        ("revenue in Greater China", "Greater China revenue (within NIKE Brand)", 7_547),
        ("greater china sales nike brand", "Greater China revenue (within NIKE Brand)", 7_547),
        ("north america sales", "North America revenue (within NIKE Brand)", 18_353),
        (
            "footwear revenue in Greater China",
            "Footwear revenue, Greater China (within NIKE Brand)",
            5_416,
        ),
        # A figure of the part alone comes first.
        ("footwear revenue", "Footwear revenue", 31_237),
        ("Converse revenue", "Converse revenue", 2_346),
        ("United States revenue", "United States revenue", 18_749),
    ],
)
def test_a_part_within_a_segment_is_named_with_the_segment(
    question: str, title: str, value: float
) -> None:
    assert ask_nike(question) == ([(title, value)], ())


def test_a_shorter_name_of_a_part_within_a_segment_is_asked_back() -> None:
    assert ask_nike("China revenue") == ([], ("Greater China NIKE Brand",))


def test_sales_through_one_channel_are_not_the_sales_of_the_part() -> None:
    assert 4_081e6 not in [f.value for f in part_figures(NIKE_FACTS, NIKE_WORDS, 2025)]


def test_a_part_in_one_region_is_never_shown_as_the_whole() -> None:
    company = {"REGN": "REGENERON PHARMACEUTICALS, INC."}
    facts = [crossed(945, product="Libtayo", region="country:US")]
    words = {"x:Libtayo": "Libtayo"}
    assert ask_facts("Regeneron Libtayo revenue 2025", facts, words, company) is None
    assert ask_facts("Regeneron Libtayo revenue in the US 2025", facts, words, company) == (
        [("Libtayo revenue, United States", 945)],
        (),
    )


def test_a_product_of_two_segments_is_asked_back() -> None:
    words = {"x:Water": "Global Water", "x:Care": "Life Care", "x:Gear": "Leased gear"}
    facts = [
        crossed(70, segment="Water", product="Gear"),
        crossed(9, segment="Care", product="Gear"),
    ]
    hit = ask_facts("Ecolab leased gear revenue 2025", facts, words, {"ECL": "ECOLAB INC."})
    assert hit == ([], ("Leased gear Global Water", "Leased gear Life Care"))


def test_the_larger_part_is_named_last_also_when_the_report_tags_it_as_a_product() -> None:
    """Emerson tags Sensors as a segment and the larger Intelligent Devices as a product."""
    words = {"x:Sensors": "Sensors", "x:Devices": "Intelligent Devices"}
    facts = [
        crossed(10_087, product="Devices"),
        crossed(4_135, product="Devices", segment="Sensors"),
    ]
    hit = ask_facts("Emerson sensors sales 2025", facts, words, {"EMR": "EMERSON ELECTRIC CO"})
    assert hit == ([("Sensors revenue (within Intelligent Devices)", 4_135)], ())


@pytest.mark.parametrize(
    ("label", "title"),
    [
        ("Reportable Segment", "Industrial revenue"),  # Union Pacific's only segment
        ("Rail Segment Member", None),  # a name that was never put into words
        ("", None),
    ],
)
def test_the_name_of_the_larger_part_has_to_say_something(label: str, title: str | None) -> None:
    words = {"x:All": label, "x:Industrial": "Industrial"}
    figures = part_figures([crossed(8_604, segment="All", product="Industrial")], words, 2025)
    assert [f.title("revenue") for f in figures] == ([title] if title else [])


def test_a_figure_of_operating_segments_alone_belongs_to_no_part() -> None:
    own = (("srt:ConsolidationItemsAxis", "us-gaap:OperatingSegmentsMember"),)
    total = TaggedFact(SALES, 9e9, "USD", date(2025, 1, 1), date(2025, 12, 31), own, "")
    assert part_figures([total], {}, 2025) == []


def test_a_part_within_a_part_is_answered_with_both_names() -> None:
    """The whole way: tags of the report, answer text, link and trace."""

    class NikeReports(Reports):
        def fetch_html(self, ref: FilingRef) -> str:
            html = report(ref.fiscal_year, rows=[("segment", "Mills", SALES, 20_003, False)])
            inner = f'<xbrldi:explicitMember dimension="{SUBSEGMENT}">x:Raw</xbrldi:explicitMember>'
            return html.replace("</xbrli:segment>", f"{inner}</xbrli:segment>")

    reply = ask("Nucor raw materials revenue 2025", NikeReports())
    assert reply.series is not None
    assert reply.series.metric == "Raw Materials revenue (within Steel Mills)"
    assert "Raw Materials revenue (within Steel Mills) of NUCOR CORP" in reply.answer
    assert "$20,003 million" in reply.answer
    assert reply.verification == "sec_verified"
