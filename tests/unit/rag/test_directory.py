"""Which listed company a question means, also when its name is misspelt."""

from __future__ import annotations

import pytest

from finsight.rag.directory import Directory, ListedCompanies, question_about

# As the SEC lists them: the largest first, one line for each class of shares.
LISTED = [
    ("GOOGL", 1, "Alphabet Inc."),
    ("GOOG", 1, "Alphabet Inc."),
    ("BAC", 2, "BANK OF AMERICA CORP /DE/"),
    ("GE", 3, "GENERAL ELECTRIC CO"),
    ("GEV", 4, "GE Vernova Inc."),
    ("ORCL", 5, "ORACLE CORP"),
    ("SBUX", 6, "STARBUCKS CORP"),
    ("DIS", 7, "Walt Disney Co"),
    ("XOM", 8, "EXXONMOBIL CORP"),
    ("C", 9, "CITIGROUP INC"),
    ("TGT", 10, "TARGET CORP"),
    ("YUM", 11, "YUM BRANDS INC"),
    ("HPQ", 12, "HP INC"),
    ("HP", 13, "Helmerich & Payne, Inc."),
    ("DLTR", 14, "DOLLAR TREE, INC."),
    ("DG", 15, "DOLLAR GENERAL CORP"),
    ("DPZ", 16, "DOMINOS PIZZA INC"),
    ("D", 17, "DOMINION ENERGY, INC"),
    ("GAP", 18, "GAP INC"),
    ("NOW", 19, "ServiceNow, Inc."),
    ("STT", 20, "STATE STREET CORP"),
    ("SCHW", 21, "SCHWAB CHARLES CORP"),
    ("MS", 22, "MORGAN STANLEY"),
    ("SWK", 23, "STANLEY BLACK & DECKER, INC."),
    ("YUMC", 24, "Yum China Holdings, Inc."),
    ("CBDY", 25, "Target Group Inc."),
    ("SPY", 26, "SPDR S&P 500 ETF TRUST"),
    ("EWBC", 27, "EAST WEST BANCORP INC"),
    ("T", 28, "AT&T INC."),
    ("BRK-B", 29, "BERKSHIRE HATHAWAY INC"),
    ("BRK-A", 29, "BERKSHIRE HATHAWAY INC"),
    ("NAMELESS", 30, ""),
]
DIRECTORY = Directory(LISTED)


def tickers(question: str) -> list[str]:
    return [found.company.ticker for found in DIRECTORY.find(question)]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What was Oracle's revenue in 2025?", ["ORCL"]),
        ("oracles revenue 2025", ["ORCL"]),
        ("ORACLE REVENUE 2025", ["ORCL"]),
        ("bank of america net income 2024", ["BAC"]),
        ("disney revenue 2024", ["DIS"]),  # the last word of its name
        ("Exxon revenue 2024", ["XOM"]),  # the beginning of it
        ("charles schwab net income 2024", ["SCHW"]),  # listed the other way round
        ("sbux revenue 2024", ["SBUX"]),
        ("GE revenue 2024", ["GE"]),  # not GE Vernova
        ("hp revenue 2024", ["HPQ"]),  # not the company with this ticker
        ("citi net income 2024", ["C"]),
        ("dollar tree sales 2024", ["DLTR"]),  # two ordinary words, together a name
        ("Yum revenue 2025", ["YUM", "YUMC"]),
        ("AT&T revenue 2024", ["T"]),
    ],
)
def test_a_name_as_people_write_it(question: str, expected: list[str]) -> None:
    assert tickers(question) == expected
    assert all(found.sure for found in DIRECTORY.find(question)) or "disney" in question


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Starbuks revenue 2025", ["SBUX"]),
        ("what did starbuckss earn in 2025", ["SBUX"]),
        ("oracel net income 2024", ["ORCL"]),
        ("oralce net income 2024", ["ORCL"]),  # two letters swapped
        ("morgen stanley net income 2024", ["MS"]),  # not the other Stanley
        ("What was Domnio's revenue in 2024?", ["DPZ", "D"]),  # as close to both
    ],
)
def test_a_misspelt_name(question: str, expected: list[str]) -> None:
    assert tickers(question) == expected


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How much did Target earn in 2024?", ["TGT", "CBDY"]),
        ("What was the target for revenue?", []),
        ("Gap's revenue in 2024", ["GAP"]),
        ("what is the gap in revenue", []),
        ("What is the revenue now?", []),
        ("WHAT IS THE REVENUE NOW", []),  # capitals say nothing when all are capitals
    ],
)
def test_an_everyday_word_is_a_name_only_with_a_capital(question: str, expected: list[str]) -> None:
    assert tickers(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "",
        "????",
        "hello",
        "What was revenue in 2024?",
        "What was the revenue in the United States in 2024?",
        "revenue in the Middle East in 2024",
        "sales in Dominion",  # where, not whose
        'What does "Oracle" mean?',
        "what drove the growth of net income",
        "SPDR S&P 500 ETF",  # a fund files no 10-K
        "\U0001f4b0\U0001f4c8",
    ],
)
def test_no_company_is_made_up(question: str) -> None:
    assert tickers(question) == []


def test_a_very_long_question_is_read_quickly() -> None:
    import time

    start = time.perf_counter()
    tickers("lorem ipsum dolor " * 55)  # 990 characters
    assert time.perf_counter() - start < 1


def test_no_more_companies_than_asked_for() -> None:
    assert len(DIRECTORY.find("Yum revenue 2025", limit=1)) == 1


def test_a_brand_belongs_to_its_company_and_stays_in_the_question() -> None:
    question = "Taco Bell revenue 2025"
    (found,) = DIRECTORY.find(question)
    assert found.company.ticker == "YUM" and found.brand
    assert question_about(question, found, "Yum Brands Inc") == question


@pytest.mark.parametrize(
    ("question", "name", "expected"),
    [
        ("What was Starbuk's revenue?", "Starbucks Corp", "What was Starbucks Corp's revenue?"),
        ("YUM brnads revenue 2025", "Yum Brands Inc", "Yum Brands Inc revenue 2025"),
        ("YUM revenue 2025", "Yum Brands Inc", "Yum Brands Inc revenue 2025"),
    ],
)
def test_the_question_with_the_listed_name(question: str, name: str, expected: str) -> None:
    assert question_about(question, DIRECTORY.find(question)[0], name) == expected


def test_share_classes_are_one_company() -> None:
    for ticker in ("GOOG", "googl"):
        company = DIRECTORY.by_ticker(ticker)
        assert company is not None and company.tickers == ("GOOGL", "GOOG")
    berkshire = DIRECTORY.by_ticker("BRK.B")  # written with a point outside the SEC
    assert berkshire is not None and berkshire.ticker == "BRK-B"
    assert DIRECTORY.by_ticker("ZZZZ") is None


class Sec:
    def __init__(self) -> None:
        self.down = False
        self.asked = 0

    def listed(self) -> list[tuple[str, int, str]]:
        self.asked += 1
        if self.down:
            raise RuntimeError("HTTP 503")
        return LISTED


def test_the_list_is_fetched_once_and_again_after_a_day(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr("finsight.rag.directory.time.monotonic", lambda: now)
    sec = Sec()
    companies = ListedCompanies(lambda: sec)
    assert sec.asked == 0  # not before it is needed
    first = companies.directory()
    assert first is not None and companies.directory() is first and sec.asked == 1
    now += 86_401
    sec.down = True
    assert companies.directory() is first and sec.asked == 2  # the old one, while the SEC is away
    assert companies.directory() is first and sec.asked == 2  # and not asked again at once
    now += 301
    sec.down = False
    assert companies.directory() is not first and sec.asked == 3


def test_without_the_sec_there_is_no_list() -> None:
    sec = Sec()
    sec.down = True
    companies = ListedCompanies(lambda: sec)
    assert companies.directory() is None and companies.directory() is None
    assert sec.asked == 1  # a visitor does not wait for each failure
