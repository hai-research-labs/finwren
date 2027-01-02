"""What the help chat knows: the pages of the site, the README and the documents in docs/,
cut into sections that each have an address. guide.md holds short answers to common questions;
the rest is read from the pages themselves, so the help and the pages cannot disagree."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import numpy as np
from bs4 import BeautifulSoup, Tag
from rank_bm25 import BM25Okapi

from finsight.brand import render
from finsight.config import Settings

DOCUMENTS = (
    "README.md",
    "docs/results.md",
    "docs/running.md",
    "docs/product.md",
    "docs/data.md",
    "docs/engineering-log.md",
)
LOG = "Engineering log"
MAX_CHARS = 1_600  # a longer section is cut between its lines


@dataclass(frozen=True)
class Section:
    title: str
    page: str  # "How it works", "Engineering log"
    url: str
    text: str
    guide: bool = False


def load_sections(settings: Settings, pages: Mapping[str, str]) -> list[Section]:
    """`pages`: the rendered pages of the site by address."""
    guide = files("finsight").joinpath("help").joinpath("guide.md").read_text(encoding="utf-8")
    found = read_guide(_fill(guide, settings))
    for path, html in pages.items():
        found += read_page(html, path)
    for name in DOCUMENTS:
        document = settings.help_dir / Path(name)
        if document.is_file():  # an installed package has the pages only
            address = f"{settings.repo_url}/blob/main/{name}"
            found += read_document(document.read_text(encoding="utf-8"), address)
    return found


def _fill(guide: str, settings: Settings) -> str:
    values = {
        "max_added": str(settings.max_added_companies),
        "loads_per_hour": str(settings.company_loads_per_hour),
    }
    for key, value in values.items():
        guide = guide.replace("{{" + key + "}}", value)
    return render(guide, settings)


def read_guide(text: str) -> list[Section]:
    sections = []
    for part in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        title, _, body = part.partition("\n")
        body, _, link = body.rpartition("Link: ")
        sections.append(Section(title.strip(), "Guide", link.strip(), body.strip(), guide=True))
    return sections


_HEADINGS = ("h1", "h2", "h3")
_BLOCKS = (*_HEADINGS, "p", "li", "tr", "dt", "dd", "pre", "figcaption")


def read_page(html: str, path: str) -> list[Section]:
    """The text of a page by heading. The address leads to the nearest heading with an id."""
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main")
    if not isinstance(main, Tag):
        return []
    for hidden in main.find_all(["script", "style", "svg", "form", "nav"]):
        hidden.decompose()
    top = main.find("h1")
    page = _text(top) if isinstance(top, Tag) else path
    title, anchor, lines = page, "", list[str]()
    sections: list[Section] = []

    def close() -> None:
        sections.extend(_cut(title, page, path + anchor, lines))

    for block in main.find_all(_BLOCKS):
        if block.find_parent(_BLOCKS):  # its text is in the one around it
            continue
        if block.name in _HEADINGS:
            close()
            title, lines = _text(block), []
            if block.get("id"):
                anchor = f"#{block['id']}"
            elif block.name == "h2":
                anchor = ""
        elif block.name == "tr":
            lines.append(" | ".join(_text(cell) for cell in block.find_all(["td", "th"])))
        else:
            lines.append(_text(block))
    close()
    return sections


def _text(tag: Tag) -> str:
    return " ".join(tag.get_text(" ").split())


def read_document(text: str, url: str) -> list[Section]:
    """The sections of a Markdown document, with the addresses that GitHub gives them."""
    name = url.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ")
    page = name if name.isupper() else name.capitalize()
    title, address, lines, code = page, url, list[str](), False
    sections: list[Section] = []
    for line in text.splitlines():
        code ^= line.startswith("```")
        heading = None if code else re.match(r"#{1,4} (.+)", line)
        if heading:
            sections += _cut(title, page, address, lines)
            title, lines = heading[1].strip(), []
            address = f"{url}#{_anchor(title)}"
        elif not re.fullmatch(r"[\s|:-]*|```\w*", line):
            lines.append(re.sub(r"\]\([^)]*\)", "]", line))  # the reply has links of its own
    return sections + _cut(title, page, address, lines)


def _anchor(title: str) -> str:
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


def _cut(title: str, page: str, url: str, lines: Sequence[str]) -> list[Section]:
    parts, size = [list[str]()], 0
    for line in filter(None, lines):
        if size and size + len(line) > MAX_CHARS:
            parts.append([])
            size = 0
        parts[-1].append(line[:MAX_CHARS])
        size += len(line)
    return [Section(title, page, url, "\n".join(part)) for part in parts if part]


# --------------------------------------------------------------------------- #
# Search
# --------------------------------------------------------------------------- #

_WORD = re.compile(r"[a-z0-9]+")
_COMMON_TEXT = """
    a an and are as at be been by can could did do does for from had has have how i if in into is
    it its me my of on or so that the their them there these this those to was we were what when
    where which who why will with would you your about tell please
"""
_COMMON = frozenset(_COMMON_TEXT.split())
# What visitors say -> the words of the pages.
_SAME = {
    "price": "costs free paid",
    "pricing": "costs free paid",
    "pay": "costs free paid",
    "money": "costs free paid",
    "free": "costs",
    "login": "account sign-in",
    "signup": "account sign-in",
    "register": "account sign-in",
    "llm": "language model",
    "ai": "language model",
    "chatgpt": "model assistants",
    "slow": "long takes seconds",
    "speed": "long takes seconds",
    "fast": "long takes seconds",
    "trust": "accurate checked wrong numbers",
    "correct": "accurate accuracy",
    "reliable": "accurate accuracy",
    "hallucinate": "made-up invented numbers",
    "hallucination": "made-up invented numbers",
    "refuse": "declined",
    "reject": "declined",
    "data": "stored figures",
    "author": "built",
    "made": "built",
    "creator": "built",
    "github": "source code repository",
    "api": "mcp code",
    "bug": "problem issue",
    "performance": "accurate accuracy result",
    "mistake": "problem issue",
    "error": "problem issue",
    "feedback": "problem idea issue",
    "roadmap": "next plan",
    "future": "next plan",
    "server": "aws processor",
    "hosted": "aws server",
    "gpu": "graphics card",
}


def words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower()) if w not in _COMMON]


def _stem(word: str) -> str:
    """Enough to match "labels" with "label" and "declined" with "decline"."""
    for ending in ("ing", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


_MEANT = {_stem(word): words(meant) for word, meant in _SAME.items()}


class HelpIndex:
    """Keyword search over the sections. A few hundred short texts whose words are known need no
    embeddings, and the model that writes the answer sees more than one of them."""

    def __init__(self, sections: Iterable[Section]) -> None:
        self.sections = [s for s in sections if words(s.text)]
        texts = [words(f"{s.title} " * 3 + s.text) for s in self.sections]
        self._bm25 = BM25Okapi(texts)
        # The log quotes what visitors typed, also what has nothing to do with the product.
        spoken = (t for s, t in zip(self.sections, texts, strict=True) if s.page != LOG)
        self._words = frozenset(w for text in spoken for w in text)
        # The guide is written for visitors; the log is long and about faults.
        weights = {"Guide": 1.5, LOG: 0.8}
        self._weight = np.array([weights.get(s.page, 1.0) for s in self.sections])

    def knows(self, question: str) -> bool:
        """Whether our pages have a word of the question; also for one without a word of its own."""
        asked = [w for w in words(question) if len(w) > 2 and not w.isdigit()]
        return not asked or any(w in self._words or w in _MEANT for w in asked)

    def material(self, question: str, before: str = "") -> list[Section]:
        """What the model reads: the whole guide, which is short and answers most questions
        however they are worded, and the sections of the pages and documents that fit best.
        `before`: the last question, which a follow-up ("can you summarize that?") may be about."""
        guide = [s for s in self.sections if s.guide]
        fit = [s for s in self.search(question, k=8) if not s.guide][:5]
        if before:
            fit += [s for s in self.search(before, k=8) if not (s.guide or s in fit)][:3]
        return guide + fit

    def search(self, question: str, k: int = 6) -> list[Section]:
        """The best sections; what the product is, for a question without a word of its own
        ("What is this?", "hi")."""
        asked = words(question)
        asked += [w for word in asked for w in _MEANT.get(word, [])]
        scores = np.asarray(self._bm25.get_scores(asked)) * self._weight
        best = [i for i in np.argsort(-scores, kind="stable")[: 3 * k] if scores[i] > 0]
        found: list[Section] = []
        for i in best:
            # Two parts of one section would crowd out the others.
            if sum(s.url == self.sections[i].url for s in found) < 2:
                found.append(self.sections[i])
        return found[:k] or [s for s in self.sections if s.guide][:3]
