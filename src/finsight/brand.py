"""The product's name, logo and addresses, in one place.

They are settings (product_name, site_url, repo_url in finsight.config), so a new name or
address is one change there. The pages write {{head}}, {{header}}, {{product}}, {{logo}},
{{product_id}}, {{assistant_name}}, {{help_name}}, {{help_days}}, {{site_url}}, {{repo_url}}
and {{repo}}, and the pages of Design also {{subjects}} and {{old_anchors}}; render() and
site_pages() fill them in when the app starts.
The pictures are the files of static/brand; a new logo replaces them under the same names
(docs/brand/README.md). A logo that spells another name than product_name is not shown.
The Python package, the FINSIGHT_ settings, the container image and the published model
keep the project's first name, which visitors do not see.
"""

from __future__ import annotations

import json
import re
from functools import cache
from html import escape
from importlib.resources import files

from finsight import __version__
from finsight.config import Settings


def product_id(settings: Settings) -> str:
    """The name as an identifier, for MCP clients: "FinWren" -> "finwren"."""
    return re.sub(r"[^a-z0-9]+", "-", settings.product_name.lower()).strip("-")


# The pages of the site by address, and the files they use.
PAGE_FILES = {
    "/": "index.html",
    "/design": "design.html",
    "/design/how-it-works": "how.html",
    "/design/parts": "parts.html",
    "/design/help": "help.html",
    "/design/decisions": "decisions.html",
    "/design/development": "story.html",
    "/integrations": "connect.html",
    "/performance": "status.html",
    "/site.css": "site.css",
    "/design.css": "design.css",
    "/theme.js": "theme.js",
    "/help.js": "help.js",
}
# The menu at the top of every page: address and name.
MENU = (
    ("/", "{{assistant_name}}"),
    ("/integrations", "MCP Integration"),
    ("/design", "Design"),
    ("/performance", "Performance"),
)
# The pages below Design, in a second menu on each of them.
SUBJECTS = (
    ("/design", "Overview"),
    ("/design/how-it-works", "How it works"),
    ("/design/parts", "Parts"),
    ("/design/help", "{{help_name}}"),
    ("/design/decisions", "Decisions"),
    ("/design/development", "Development"),
)
MEDIA_TYPES = {"svg": "image/svg+xml", "png": "image/png", "ico": "image/x-icon"}


@cache
def pictures() -> dict[str, bytes]:
    """The logo and the icons by file name, as they are served under /brand/."""
    folder = files("finsight") / "static" / "brand"
    return {f.name: f.read_bytes() for f in folder.iterdir() if media_type(f.name)}


def media_type(name: str) -> str:
    return MEDIA_TYPES.get(name.rpartition(".")[2], "")


def drawn_name() -> str:
    """The name that the logo spells: the title inside its file."""
    title = re.search(r"<title[^>]*>([^<]*)</title>", pictures()["logo.svg"].decode("utf-8"))
    return title[1].strip() if title else ""


def has_logo(name: str) -> bool:
    return drawn_name().lower() == name.lower()


def logo(name: str) -> str:
    """The logo for a light and a dark page; site.css shows one of them. The name is its text
    for screen readers, and what is shown when the picture does not load. Without a logo that
    spells this name: the name with its second part in the accent colour,
    Fin<span>Wren</span>."""
    if has_logo(name):
        size = f'alt="{escape(name)}" width="135" height="30"'
        return (
            f'<img class="light" src="/brand/logo.svg" {size}>'
            f'<img class="dark" src="/brand/logo-dark.svg" {size}>'
        )
    parts = re.fullmatch(r"(.[^A-Z]*)([A-Z].*)", name)
    return f"{escape(parts[1])}<span>{escape(parts[2])}</span>" if parts else escape(name)


def head(page: str, path: str, settings: Settings) -> str:
    """The theme, the help chat, the icons, the address that search engines list this page under
    (another host may serve the same page), and what another site shows when someone shares a
    link to it: its own title and description, and a picture."""
    title = re.search(r"<title>(.*?)</title>", page)
    description = re.search(r'<meta name="description" content="(.*?)">', page)
    site = escape(settings.site_url.rstrip("/"))
    shared = {
        "og:type": "website",
        "og:site_name": escape(settings.product_name),
        "og:url": site + path,
        "og:title": title[1] if title else "",
        "og:description": description[1] if description else "",
    }
    if has_logo(settings.product_name):
        shared |= {
            "og:image": f"{site}/brand/share.png",
            "og:image:width": "1200",
            "og:image:height": "630",
            "og:image:alt": f"The logo of {escape(settings.product_name)}",
        }
    lines = [
        '<script src="/theme.js"></script>',
        help_chat(settings),
        '<link rel="icon" href="/favicon.ico" sizes="32x32">',
        '<link rel="icon" href="/brand/icon.svg" type="image/svg+xml">',
        '<link rel="apple-touch-icon" href="/brand/apple-touch-icon.png">',
        '<link rel="manifest" href="/site.webmanifest">',
        f'<link rel="canonical" href="{site}{path}">',
        *(f'<meta property="{key}" content="{value}">' for key, value in shared.items()),
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    return "\n".join(lines)


def header(path: str) -> str:
    """The logo, the menu and the theme. A page below an entry of the menu marks that entry."""
    links = []
    for address, name in MENU:
        below = address != "/" and path.startswith(f"{address}/")
        here = "page" if path == address else "true" if below else ""
        current = f' aria-current="{here}"' if here else ""
        links.append(f'      <a href="{address}"{current}>{name}</a>')
    return "\n".join(
        [
            '<header class="top">',
            '  <div class="wrap">',
            '    <a class="logo" href="/">{{logo}}</a>',
            "    <nav>",
            *links,
            "    </nav>",
            '    <select id="theme" aria-label="Theme" title="Theme">',
            '      <option value="">System</option>',
            '      <option value="light">Light</option>',
            '      <option value="dark">Dark</option>',
            "    </select>",
            "  </div>",
            "</header>",
        ]
    )


def subjects(path: str) -> str:
    """The second menu, on the pages below Design."""
    links = []
    for address, name in SUBJECTS:
        current = ' aria-current="page"' if address == path else ""
        links.append(f'<li><a href="{address}"{current}>{name}</a></li>')
    return f'<ul class="tabs" aria-label="Pages of Design">{"".join(links)}</ul>'


def old_anchors(pages: dict[str, str]) -> str:
    """Links from before 2027 lead to /architecture#model or /development#experiments. Only the
    browser sees what follows the "#", so a script goes on to the page that has this part now."""
    places = {
        anchor: path
        for path, page in pages.items()
        if path.startswith("/design/")
        for anchor in re.findall(r'<(?:h\d|dt|div)\b[^>]* id="([^"]+)"', page)
    }
    return (
        f"<script>const PLACES = new Map(Object.entries({json.dumps(places)}));\n"
        "const place = PLACES.get(location.hash.slice(1));\n"
        "if (place && place !== location.pathname) location.replace(place + location.hash);"
        "</script>"
    )


def help_chat(settings: Settings) -> str:
    """The script of the help chat, which every page has. `outside`: a model of another
    provider writes the answers, which the visitor is told."""
    outside = "yes" if settings.help_api_key.get_secret_value().strip() else ""
    return (
        f'<script src="/help.js" data-name="{escape(settings.help_name)}"'
        f' data-product="{escape(settings.product_name)}" data-outside="{outside}"></script>'
    )


def manifest(settings: Settings) -> dict[str, object]:
    """What a phone or browser uses when a visitor adds the site to the home screen."""
    return {
        "name": settings.product_name,
        "short_name": settings.product_name,
        "start_url": "/",
        "display": "browser",
        "icons": [
            {"src": f"/brand/icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"}
            for size in (192, 512)
        ],
    }


def robots(settings: Settings) -> str:
    """robots.txt: search engines may read every page. Staging and the operator's page answer
    with "noindex" instead, which a search engine sees only when it may read them."""
    return f"User-agent: *\nAllow: /\n\nSitemap: {settings.site_url.rstrip('/')}/sitemap.xml\n"


def sitemap(settings: Settings) -> str:
    """sitemap.xml: the address of every page, for search engines."""
    site = escape(settings.site_url.rstrip("/"))
    pages = "".join(
        f"  <url><loc>{site}{path}</loc></url>\n"
        for path, name in PAGE_FILES.items()
        if name.endswith(".html")
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{pages}</urlset>\n"
    )


def label(settings: Settings) -> str:
    """ "Staging 0.5.6" beside the name; nothing on the site itself."""
    if not settings.site_label:
        return ""
    return f'<span class="label">{escape(settings.site_label)} {__version__}</span>'


def render(page: str, settings: Settings, path: str = "/") -> str:
    """The page as served at this path."""
    page = page.replace("{{head}}", head(page, path, settings))
    page = page.replace("{{header}}", header(path)).replace("{{subjects}}", subjects(path))
    values = {
        "product": escape(settings.product_name),
        "logo": logo(settings.product_name) + label(settings),
        "product_id": product_id(settings),
        "assistant_name": escape(settings.assistant_name),
        "help_name": escape(settings.help_name),
        "help_days": str(settings.help_retention_days),
        "site_url": escape(settings.site_url),
        "repo_url": escape(settings.repo_url),
        "experiments_url": escape(settings.experiments_url),
        "repo": escape(settings.repo_url.removeprefix("https://github.com/")),
    }
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    return page


def site_pages(settings: Settings) -> dict[str, str]:
    """Each file of PAGE_FILES by its address, as served."""
    static = files("finsight") / "static"
    pages = {
        path: render((static / name).read_text(encoding="utf-8"), settings, path)
        for path, name in PAGE_FILES.items()
    }
    script = old_anchors(pages)
    return {path: page.replace("{{old_anchors}}", script) for path, page in pages.items()}
