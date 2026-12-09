"""
scripts/fetch_pictures.py: whose photo it looks for.
"""

from typing import TYPE_CHECKING, Any

import fetch_pictures
from myworld.models import Person

if TYPE_CHECKING:
    import pytest


def test_a_person_whose_article_is_about_someone_else_gets_no_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    """Jeremy Fogel the lecturer is not the judge the article of that name is about: no article is even asked for."""
    asked: list[tuple[Any, ...]] = []

    def summary(*found: Any) -> None:
        asked.append(found)

    monkeypatch.setattr(fetch_pictures, "summary", summary)
    person = Person(first_name="Jeremy", surname="Fogel")
    assert fetch_pictures.person_picture(person, {}) is None
    assert asked == []
