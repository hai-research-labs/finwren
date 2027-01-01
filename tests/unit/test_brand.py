import re
import struct
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from finsight import __version__, brand
from finsight.api import create_app
from finsight.brand import logo, manifest, pictures, product_id, render, robots, sitemap
from finsight.config import Settings
from finsight.llm import FakeLLM
from finsight.service import NoRetriever

SITEMAP = "http://www.sitemaps.org/schemas/sitemap/0.9"
PATHS = (
    "/",
    "/architecture",
    "/architecture/help",
    "/development",
    "/integrations",
    "/performance",
)


def test_one_setting_renames_every_page() -> None:
    settings = Settings(
        backend="fake",
        product_name="Other Name",
        site_url="https://other.example",
        repo_url="https://github.com/someone/other",
        experiments_url="https://data.example/experiments",
    )
    app = create_app(settings, llm=FakeLLM(), retriever=NoRetriever())
    with TestClient(app) as client:
        for path in PATHS:
            text = client.get(path).text
            assert "Other Name" in text, path
            assert "finwren" not in text.lower(), path
            assert "{{" not in text, path
            assert "share.png" not in text, path  # it shows the old name
            assert f'content="https://other.example{path}"' in text
        setup = client.get("/integrations").text
        assert "--transport http other-name https://other.example/mcp" in setup
        assert client.get("/openapi.json").json()["info"]["title"] == "Other Name"
        assert client.get("/site.webmanifest").json()["name"] == "Other Name"


def test_no_page_writes_the_name_or_address_itself() -> None:
    for page in files("finsight").joinpath("static").iterdir():
        if page.name == "brand":  # the pictures spell it
            continue
        text = page.read_text(encoding="utf-8")
        assert "finwren" not in text.lower(), page.name
        assert "yogasuhas.com" not in text, page.name


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("finScope", "fin<span>Scope</span>"),
        ("FinScope", "Fin<span>Scope</span>"),
        ("Finscope", "Finscope"),
        ("A&B", "A&amp;<span>B</span>"),
    ],
)
def test_a_name_without_a_logo_is_written(name: str, shown: str) -> None:
    assert logo(name) == shown


@pytest.mark.parametrize("name", ["FinWren", "Finwren"])
def test_the_logo_has_a_dark_version_and_the_name_as_its_text(name: str) -> None:
    assert f'class="light" src="/brand/logo.svg" alt="{name}"' in logo(name)
    assert f'class="dark" src="/brand/logo-dark.svg" alt="{name}"' in logo(name)


def test_a_logo_file_that_names_nothing_is_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brand, "pictures", lambda: {"logo.svg": b"<svg/>"})
    assert logo("FinWren") == "Fin<span>Wren</span>"


@pytest.fixture
def site() -> Iterator[TestClient]:
    app = create_app(Settings(backend="fake"), llm=FakeLLM(), retriever=NoRetriever())
    with TestClient(app) as client:
        yield client


def test_every_page_has_the_logo_the_icons_and_a_picture_for_shared_links(
    site: TestClient,
) -> None:
    for path in PATHS:
        text = site.get(path).text
        own = f"https://finwren.yogasuhas.com{path}"
        shared = dict(re.findall(r'<meta property="(og:[\w:]+)" content="([^"]*)">', text))
        assert shared["og:url"] == own
        assert shared["og:title"] in text.split("<title>")[1].split("</title>")[0]
        assert len(shared["og:description"]) > 50, path
        assert shared["og:image"] == "https://finwren.yogasuhas.com/brand/share.png"
        assert 'src="/brand/logo.svg"' in text
        used = set(re.findall(r'"(/(?:brand/|theme|favicon|site\.web)[^"]*)"', text))
        bird = {"/brand/bird.svg", "/brand/bird-dark.svg"}  # beside the name on the main page
        assert bird <= used if path == "/" else not bird & used
        assert len(used - bird) == 7, used
        for address in used:
            assert site.get(address).status_code == 200, address


def test_search_engines_get_one_address_for_each_page(site: TestClient) -> None:
    for path in PATHS:
        # Also when an old name of the site or staging serves the page.
        text = site.get(f"{path}?from=mail", headers={"host": "old.example"}).text
        own = re.findall(r'<link rel="canonical" href="([^"]*)">', text)
        assert own == [f"https://finwren.yogasuhas.com{path}"]
    robots = site.get("/robots.txt")
    assert robots.headers["content-type"].startswith("text/plain")
    assert "Disallow" not in robots.text
    assert "Sitemap: https://finwren.yogasuhas.com/sitemap.xml" in robots.text.splitlines()


def test_the_sitemap_lists_every_page_and_nothing_else(site: TestClient) -> None:
    answer = site.get("/sitemap.xml")
    assert answer.headers["content-type"].startswith("application/xml")
    listed = [
        loc.text or "" for loc in ElementTree.fromstring(answer.text).iter(f"{{{SITEMAP}}}loc")
    ]
    assert listed == [f"https://finwren.yogasuhas.com{path}" for path in PATHS]
    for address in listed:
        page = site.get(
            address.removeprefix("https://finwren.yogasuhas.com"), follow_redirects=False
        )
        assert page.status_code == 200 and "x-robots-tag" not in page.headers


def test_a_new_address_of_the_site_is_one_setting() -> None:
    settings = Settings(backend="fake", site_url="https://new.example/?a=1&b=2")
    assert "Sitemap: https://new.example/" in robots(settings)
    ElementTree.fromstring(sitemap(settings))  # "&" does not break the file
    moved = Settings(backend="fake", site_url="https://new.example/")
    assert "<loc>https://new.example/development</loc>" in sitemap(moved)
    assert 'rel="canonical" href="https://new.example/"' in render("{{head}}", moved)


def test_the_picture_of_the_readme_keeps_its_shape() -> None:
    """It was squeezed when the README gave both a width and a height."""
    root = Path(__file__).parents[2]
    tag = re.search(r"<img [^>]+>", (root / "README.md").read_text(encoding="utf-8"))
    assert tag and "width=" in tag[0] and "height=" not in tag[0]
    source = re.search(r'src="([^"]+)"', tag[0])
    assert source and (root / source[1]).read_bytes()[16:24] == struct.pack(">II", 2400, 680)


def test_the_pictures_are_what_their_names_say(site: TestClient) -> None:
    def size(name: str) -> tuple[int, int]:
        data = site.get(f"/brand/{name}").content
        assert data.startswith(b"\x89PNG"), name
        return struct.unpack(">II", data[16:24])

    icons: Any = manifest(Settings())["icons"]
    for icon in icons:
        width, height = size(icon["src"].removeprefix("/brand/"))
        assert icon["sizes"] == f"{width}x{height}"
    assert size("apple-touch-icon.png") == (180, 180)
    assert size("share.png") == (1200, 630)
    svg = site.get("/brand/logo.svg")
    assert svg.headers["content-type"] == "image/svg+xml"
    assert "max-age" in svg.headers["cache-control"]
    assert site.get("/favicon.ico").content == pictures()["favicon.ico"]
    for wrong in ("none.svg", "..%2Findex.html", "__init__.py"):
        assert site.get(f"/brand/{wrong}").status_code == 404


def test_the_drawings_hold_only_shapes_in_the_agreed_colours() -> None:
    drawings = {n: d.decode("utf-8") for n, d in pictures().items() if n.endswith(".svg")}
    assert {"logo.svg", "logo-dark.svg", "icon.svg"} <= drawings.keys()
    for name, text in drawings.items():
        found = {code.lower() for code in re.findall(r"#[0-9a-fA-F]{3,8}\b", text)}
        assert found <= COLOURS | {"#ffffff"}, name
        assert not re.search(r"<script|<image|<text|href|\son\w+=", text), name


def test_identifier_and_escaping() -> None:
    settings = Settings(product_name="FinWren <2>")
    assert product_id(settings) == "finwren-2"
    assert render("<b>{{product}}</b>", settings) == "<b>FinWren &lt;2&gt;</b>"


def test_only_staging_shows_a_label_with_its_version() -> None:
    assert "label" not in render("{{logo}}", Settings(site_label=""))
    staging = render("{{logo}}", Settings(site_label="Staging"))
    assert staging.endswith(f'<span class="label">Staging {__version__}</span>')


# Midnight Navy, FinWren Blue and Dark Mode Blue, beside white and black.
COLOURS = {"#14283f", "#0b5cad", "#5aa2f0", "#fff", "#000"}
# "#main" in a link is not a colour; "color:red" and "rgb(...)" are.
HEX = re.compile(r"(?:(?<=[:\s,(\"'])#|%23)([0-9a-fA-F]{3,8})\b(?!;?\w)")
OTHER = re.compile(
    r"\b(?:rgb|hsl|hwb|lab|lch|oklab|oklch)a?\(|"
    r"(?:color|background|fill|stroke|border)\s*[:=]\s*\"?(?:\S+ solid )?"
    r"(?:red|green|blue|orange|amber|yellow|gold|gr[ae]y|navy|purple|pink|brown|teal)\b"
)


def test_the_pages_use_only_the_three_colours() -> None:
    static = files("finsight") / "static"
    pages = [f for f in static.iterdir() if f.name.endswith((".html", ".css", ".svg"))]
    assert len(pages) >= 6
    for page in pages:
        text = re.sub(r'(?:href|url)(?:="|\()#[\w-]+', "", page.read_text("utf-8"))
        found = {"#" + code.lower() for code in HEX.findall(text)}
        assert found <= COLOURS, page.name
        assert not OTHER.findall(text), page.name


def test_only_the_stylesheet_names_the_colours() -> None:
    css = (files("finsight") / "static" / "site.css").read_text("utf-8")
    for colour in ("#14283f", "#0b5cad", "#5aa2f0"):
        assert css.lower().count(colour) == 1  # one place to change
