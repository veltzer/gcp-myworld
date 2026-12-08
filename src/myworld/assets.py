"""
The site's own scripts and stylesheet, named by their content, so that a
browser keeps them for a year and never asks for them again, and loads all
of a page's modules at once instead of one level of imports at a time.

Each page (html/) names /static/style.css, /static/js/theme.js and the
module /static/app.js. As it is served, those become versioned addresses
(/static/app.js?v=<the first 12 hex digits of its SHA-256>), and the page
gets in its head:

  - an import map, which sends every module address a script imports
    (./js/cards.js, resolved to /static/js/cards.js) to its versioned one:
    the modules import each other by their plain names and need no build
  - a modulepreload link for every module, so the browser fetches all of
    them together, as soon as the page arrives, rather than learning of
    each level of imports only when the level above has come

A versioned address is served "immutable, for a year" (cache_control):
another deploy that changes a file changes its address, and the page,
which is asked for again every time, names the new one. An address
without the version, or with an old one, is served as before (no-cache).

The import map is an inline script; the content security policy allows it
by its hash (csp_hash).
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
# what a versioned address is kept for
IMMUTABLE = "public, max-age=31536000, immutable"
# the files the pages name, as they name them
STYLESHEET = "/static/style.css"
THEME = "/static/js/theme.js"
ENTRY = "/static/app.js"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


class Assets:
    """The versions of the static files, taken once, when the app starts: a deploy is a new start."""

    def __init__(self, static: Path = STATIC) -> None:
        self.static = static
        files = [static / "style.css", static / "app.js", *sorted((static / "js").glob("*.js"))]
        # "/static/js/cards.js" -> its version
        self.versions = {f"/static/{path.relative_to(static).as_posix()}": _digest(path) for path in files if path.is_file()}
        # theme.js is a classic script, run before the page is drawn; the rest are modules
        self.modules = [address for address in self.versions if address.endswith(".js") and address != THEME]
        imports = {address: self.versioned(address) for address in self.modules}
        self.import_map = json.dumps({"imports": imports}, separators=(",", ":"))
        self.csp_hash = "'sha256-" + base64.b64encode(hashlib.sha256(self.import_map.encode()).digest()).decode() + "'"
        self._pages: dict[Path, str] = {}

    def versioned(self, address: str) -> str:
        """The address with its version, which may be kept for a year; one that is not a versioned file, as it is."""
        version = self.versions.get(address)
        return f"{address}?v={version}" if version else address

    def is_current(self, address: str, version: str | None) -> bool:
        """Whether address?v=version is the file as it is now: what may be kept for a year."""
        return version is not None and self.versions.get(address) == version

    def head(self) -> str:
        """What a page's head gets in place of its module script: the import map, the preloads, the entry module."""
        preloads = "".join(f'\n\t\t<link rel="modulepreload" href="{self.versioned(address)}">' for address in self.modules)
        return (
            f'<script type="importmap">{self.import_map}</script>'
            f"{preloads}"
            f'\n\t\t<script type="module" src="{self.versioned(ENTRY)}"></script>'
        )

    def page(self, path: Path) -> str:
        """A page of html/ with its scripts and stylesheet at their versioned addresses (made once a page)."""
        made = self._pages.get(path)
        if made is None:
            text = path.read_text(encoding="utf-8")
            module = f'<script type="module" src="{ENTRY}"></script>'
            if module in text:
                text = text.replace(module, self.head())
            text = text.replace(f'href="{STYLESHEET}"', f'href="{self.versioned(STYLESHEET)}"')
            text = text.replace(f'src="{THEME}"', f'src="{self.versioned(THEME)}"')
            made = self._pages[path] = text
        return made
