"""The scripts and the stylesheet at versioned addresses, kept a year; the import map and the preloads that load them (assets.py)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import TYPE_CHECKING

import pytest

from myworld import assets

if TYPE_CHECKING:
    import webtest

PAGES = ("/", "/about", "/privacy")
IMPORT_MAP = re.compile(r'<script type="importmap">(.*?)</script>')
# an import of another module of ours: import { x } from "./cards.js";
IMPORTS = re.compile(r'^import [^;]*? from "(\./[^"]+)";', re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize("path", PAGES)
def test_a_page_names_its_files_by_their_versions(app: webtest.TestApp, path: str) -> None:
    page = app.get(path).text
    site = assets.Assets()
    assert f'href="{site.versioned(assets.STYLESHEET)}"' in page
    assert f'src="{site.versioned(assets.THEME)}"' in page
    assert f'<script type="module" src="{site.versioned(assets.ENTRY)}"></script>' in page
    assert f'src="{assets.ENTRY}"' not in page
    # every module is preloaded at its versioned address
    preloaded = re.findall(r'<link rel="modulepreload" href="([^"]+)">', page)
    assert sorted(preloaded) == sorted(site.versioned(module) for module in site.modules)


def test_the_policy_allows_the_import_map_by_its_hash(app: webtest.TestApp) -> None:
    page = app.get("/about")
    [inline] = IMPORT_MAP.findall(page.text)
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    script_src = next(part for part in page.headers["Content-Security-Policy"].split("; ") if part.startswith("script-src "))
    assert f"'sha256-{digest}'" in script_src.split()


def test_every_module_a_script_imports_is_in_the_import_map() -> None:
    """A module left out would load at its plain address, which is not kept: each import must be mapped."""
    site = assets.Assets()
    mapped = json.loads(site.import_map)["imports"]
    for address in site.modules:
        source = (assets.STATIC / address.removeprefix("/static/")).read_text(encoding="utf-8")
        folder = address.rsplit("/", 1)[0]
        for relative in IMPORTS.findall(source):
            target = f"{folder}/{relative.removeprefix('./')}"
            assert target in mapped, f"{address} imports {relative}, which the import map does not name"
            assert mapped[target] == site.versioned(target)


def test_a_versioned_file_is_kept_a_year_and_another_is_asked_again(app: webtest.TestApp) -> None:
    site = assets.Assets()
    cards = "/static/js/cards.js"
    assert app.get(site.versioned(cards)).headers["Cache-Control"] == assets.IMMUTABLE
    assert app.get(site.versioned(assets.STYLESHEET)).headers["Cache-Control"] == assets.IMMUTABLE
    # the plain address, an old version, or a file that is not versioned: asked again every time
    for address in (cards, f"{cards}?v=000000000000", "/static/favicon.svg"):
        assert app.get(address).headers["Cache-Control"] == "no-cache"


def test_a_version_is_the_content_of_the_file() -> None:
    site = assets.Assets()
    content = (assets.STATIC / "js" / "cards.js").read_bytes()
    assert site.versioned("/static/js/cards.js") == f"/static/js/cards.js?v={hashlib.sha256(content).hexdigest()[:12]}"
    assert site.versioned("/static/nothing.js") == "/static/nothing.js"
