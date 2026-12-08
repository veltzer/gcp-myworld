"""
scripts/fetch_film_details.py, against Wikidata and The Movie Database
faked: a film gets only what it is missing, and one neither knows is left
as it is.
"""

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import fetch_film_details
from myworld import movies
from myworld.models import Film, User

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

JPEG = b"\xff\xd8poster"


@pytest.fixture(name="asked")
def fixture_asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Wikidata and TMDB know tt0816692 (Interstellar) only."""
    asked: list[str] = []

    def wikidata_films(imdb_ids: list[str]) -> dict[str, dict[str, Any]]:
        asked.extend(f"wikidata {i}" for i in imdb_ids)
        known = {"wikidata_id": "Q13417189", "title": "Interstellar", "year": 2014, "directors": "Christopher Nolan"}
        return {"tt0816692": known} if "tt0816692" in imdb_ids else {}

    def tmdb_get(path: str, **_params: str) -> dict[str, Any]:
        imdb = path.removeprefix("/find/")
        asked.append(f"tmdb {imdb}")
        found = [{"id": 157336, "release_date": "2014-11-05", "poster_path": "/p.jpg"}] if imdb == "tt0816692" else []
        return {"movie_results": found, "tv_results": []}

    monkeypatch.setattr(movies, "wikidata_films", wikidata_films)
    monkeypatch.setattr(movies, "configured", lambda: True)
    monkeypatch.setattr(movies, "tmdb_get", tmdb_get)

    def poster_of(url: str) -> bytes:
        return JPEG + url.encode()

    monkeypatch.setattr(movies, "poster_bytes", poster_of)
    return asked


def run(engine: Engine, *, dry_run: bool = False) -> None:
    with Session(engine) as session:
        owner = session.scalars(select(User)).one()
        films = fetch_film_details.lacking(session)
        fetch_film_details.from_wikidata(films, fetch_film_details.collections.Counter())
        fetch_film_details.from_tmdb(session, owner, films, fetch_film_details.collections.Counter(), dry_run=dry_run)
        if dry_run:
            session.rollback()
        else:
            session.commit()


def test_a_film_gets_what_it_misses_and_keeps_what_it_has(engine: Engine, asked: list[str]) -> None:
    with Session(engine) as session:
        session.add_all(
            [
                User(email="admin@example.com"),
                Film(name="Interstellar", imdb_id="tt0816692", directors="Nolan, by hand", genres=[]),
                Film(name="Unknown", imdb_id="tt0000001", genres=[]),
                Film(name="No id", genres=[]),
            ]
        )
        session.commit()
    run(engine, dry_run=True)
    with Session(engine) as session:
        assert session.scalars(select(Film.year).where(Film.imdb_id == "tt0816692")).one() is None
    run(engine)
    with Session(engine) as session:
        known = session.scalars(select(Film).where(Film.imdb_id == "tt0816692")).one()
        assert (known.year, known.directors, known.wikidata_id, known.tmdb_id) == (2014, "Nolan, by hand", "Q13417189", 157336)
        assert known.image is not None
        assert known.image.filename == "tmdb-tt0816692.jpg"
        unknown = session.scalars(select(Film).where(Film.imdb_id == "tt0000001")).one()
        assert (unknown.year, unknown.directors, unknown.wikidata_id, unknown.tmdb_id, unknown.image_id) == (
            None,
            "",
            "",
            None,
            None,
        )
    # the film without an IMDb id is never asked about
    assert not any(line.endswith("None") for line in asked)
    asked.clear()
    run(engine)
    # a run again asks only about the film still missing something
    assert asked == ["wikidata tt0000001", "tmdb tt0000001"]
