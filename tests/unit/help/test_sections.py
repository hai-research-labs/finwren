"""What the help chat knows, and that everyday questions find it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from finsight.brand import site_pages
from finsight.config import Settings
from finsight.data.sft import numbers_in
from finsight.help.sections import (
    MAX_CHARS,
    HelpIndex,
    Section,
    load_sections,
    read_document,
    read_page,
)
from finsight.paths import PROJECT_ROOT

SETTINGS = Settings(
    product_name="Wrenly", site_url="https://site.test", repo_url="https://git.test/r"
)
RENDERED = {p: t for p, t in site_pages(SETTINGS).items() if "</html>" in t}
SECTIONS = load_sections(SETTINGS, RENDERED)
INDEX = HelpIndex(SECTIONS)


def test_every_link_leads_to_a_place_that_exists() -> None:
    documents = {s.url.partition("#")[0]: s for s in SECTIONS if "/blob/main/" in s.url}
    assert len(documents) == 4
    for section in SECTIONS:
        address, _, anchor = section.url.partition("#")
        if address in RENDERED:
            assert not anchor or f'id="{anchor}"' in RENDERED[address], section.url
        elif section.guide and "/blob/main/" in address:
            assert any(s.url == section.url for s in SECTIONS if not s.guide), section.url
        else:
            assert address.startswith("https://git.test/r"), section.url


def test_the_settings_are_filled_in_and_nothing_is_too_long() -> None:
    text = "\n".join(f"{s.title}\n{s.text}" for s in SECTIONS if s.guide)
    assert "{{" not in text and "FinWren" not in text and "Wrenly is free to use" in text
    assert "https://site.test/mcp" in text and "for 30 days" in text
    assert all(0 < len(s.text) <= 2 * MAX_CHARS and s.title and s.url for s in SECTIONS)


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("what is this?", "What Wrenly is"),
        ("hi", "What Wrenly is"),
        ("is it free?", "What it costs"),
        ("do i need to login", "What it costs"),
        ("pricing", "What it costs"),
        ("where do the numbers come from?", "Where the figures come from"),
        ("why was my question declined", "Why a question was declined"),
        ("why did it refuse to answer", "Why a question was declined"),
        ("can I trust the answers", "How accurate it is"),
        ("does it hallucinate", "How wrong or made-up numbers"),
        ("who made this", "Who built it"),
        ("how do i add tesla", "How to add a company"),
        ("which llm do you use", "Which model it uses"),
        ("is my data stored", "Privacy"),
        ("can i use this in claude", "Using it from Claude"),
        ("what does sec verified mean", "The labels"),
        ("why is it so slow", "How long an answer takes"),
        ("do you have quarterly reports", "What it cannot do"),
        ("can it compare two companies", "What it cannot do"),
        ("upload pdf", "Asking about your own text"),
        ("roadmap", "What comes next"),
        ("where is the source code", "The source code"),
        ("I found a bug", "Reporting a problem"),
        ("why did you choose gemma", "2. Choosing a base model"),
        ("what was wrong with the first fine tune", "1. A first fine-tune that made"),
        ("financebench score", "Results"),
    ],
)
def test_everyday_questions_find_their_section(question: str, title: str) -> None:
    found = [s.title for s in INDEX.search(question)[:4]]
    assert any(t.startswith(title) for t in found), found


def test_the_results_in_the_guide_are_those_of_the_readme() -> None:
    guide = next(s for s in INDEX.sections if s.title.startswith("How accurate it is"))
    readme = (PROJECT_ROOT / "README.md").read_text("utf-8").split("## Results")[1]
    shares = re.findall(r"(\d+) of (\d+)[a-z ]* \((\d+)%\)", guide.text)
    assert len(shares) == guide.text.count("%") == 6
    assert all(round(100 * int(part) / int(of)) == int(share) for part, of, share in shares)
    stated = set(numbers_in(re.sub(r"\(\d+%\)", "", guide.text)))
    assert {"429", "530", "19", "51"} <= stated <= set(numbers_in(readme.split("\n## ")[0]))


def test_a_question_that_fits_nothing_gets_the_introduction() -> None:
    for question in ("", "???", "xyzzy", "你好"):
        assert INDEX.search(question)[0].title == "What Wrenly is"
    assert HelpIndex([Section("t", "p", "/", "some text")]).search("xyzzy") == []


def test_a_page_is_cut_at_its_headings() -> None:
    html = """
    <nav><p>Menu</p></nav><main><h1>Top</h1><p>Intro <b>bold</b>.</p><script>x()</script>
    <h2 id="a">First</h2><ul><li>One<p>inside</p></li></ul>
    <h3>Deeper</h3><table><tr><th>Year</th><td>2024</td></tr></table>
    <h2>No id</h2><p>Last</p></main>"""
    assert [(s.title, s.url, s.text) for s in read_page(html, "/x")] == [
        ("Top", "/x", "Intro bold ."),
        ("First", "/x#a", "One inside"),
        ("Deeper", "/x#a", "Year | 2024"),
        ("No id", "/x", "Last"),
    ]
    assert read_page("<p>no main part</p>", "/x") == []


def test_a_document_is_cut_at_its_headings_and_not_inside_code() -> None:
    text = "# Name\nIntro [link](x.md).\n\n## Use it: now\n```bash\n# a comment\nrun\n```\n|---|\n"
    text += "long line " * 300 + "\nend\n"
    got = read_document(text, "https://git.test/r/blob/main/docs/engineering-log.md")
    assert (got[0].page, got[0].text) == ("Engineering log", "Intro [link].")
    assert got[1].url.endswith("engineering-log.md#use-it-now")
    assert got[1].text == "# a comment\nrun"
    assert len(got[2].text) == MAX_CHARS and got[3].text == "end"


def test_without_the_documents_the_pages_and_the_guide_are_enough(tmp_path: Path) -> None:
    settings = SETTINGS.model_copy(update={"help_dir": tmp_path})
    found = load_sections(settings, RENDERED)
    assert {s.page for s in found} >= {"Guide", "Performance"}
    assert not [s for s in found if not s.guide and "/blob/" in s.url]


def test_the_image_holds_the_documents() -> None:
    """The documents are read from FINSIGHT_HELP_DIR in the image, where the project is not."""
    from finsight.help.sections import DOCUMENTS

    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text("utf-8")
    allowed = (PROJECT_ROOT / ".dockerignore").read_text("utf-8").splitlines()
    copied = " ".join(re.findall(r"^COPY (.+) /app/about/", dockerfile, re.MULTILINE)).split()
    assert "FINSIGHT_HELP_DIR=/app/about" in dockerfile
    assert set(DOCUMENTS) == set(copied)
    assert {f"!{name}" for name in DOCUMENTS} <= set(allowed)
