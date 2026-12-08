#!/usr/bin/env python

"""
Fill in what the films and series with an IMDb id are missing: the year,
who directed them and their Wikidata item from Wikidata, then the year,
their TMDB id and their poster from The Movie Database (with TMDB_API_KEY
set). Nothing a film has is ever replaced, so a run again asks only about
what is still missing.

  scripts/fetch_film_details.py --email ADMIN            fill them in
  scripts/fetch_film_details.py --email ADMIN --dry-run  only print what it would take
  scripts/cloud_run.sh scripts/fetch_film_details.py --email ADMIN

Films are shared; the posters are images of the admin named by --email, as
those of the Missing covers importer are. It saves every 100 films, so a
run stopped halfway keeps what it found. A film neither source knows, or
one TMDB has no poster of, is said and left as it is: the Checks page
shows what is still missing (film-years, film-posters).

The database is DATABASE_URL (default: the local sqlite file); for Cloud SQL
run it in the ops job (scripts/cloud_run.sh), which has the TMDB key and
the bucket the posters go to.
"""

import argparse
import collections
import sys
from pathlib import Path

# the myworld package is in src/, not installed: find it from any directory, no PYTHONPATH needed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from myworld import movies, storage
from myworld.models import Film, User, make_engine

SAVE_EVERY = 100


def lacking(session: Session) -> list[Film]:
    """The films with an IMDb id that miss a year, their directors, a Wikidata item, a TMDB id or a poster."""
    query = select(Film).where(
        Film.imdb_id.is_not(None),
        or_(Film.year.is_(None), Film.directors == "", Film.wikidata_id == "", Film.tmdb_id.is_(None), Film.image_id.is_(None)),
    )
    return list(session.scalars(query.order_by(Film.id)))


def from_wikidata(films: list[Film], counts: collections.Counter[str]) -> None:
    """What Wikidata says of the films that miss a year, their directors or their item."""
    asked = [f for f in films if f.year is None or not f.directors or not f.wikidata_id]
    said = movies.wikidata_films([f.imdb_id for f in asked if f.imdb_id])
    for film in asked:
        facts = said.get(film.imdb_id or "")
        if facts is None:
            counts["films Wikidata does not know"] += 1
            continue
        took = []
        if film.year is None and facts["year"] is not None:
            film.year = facts["year"]
            took.append(f"year {film.year}")
            counts["years from Wikidata"] += 1
        if not film.directors and facts["directors"]:
            film.directors = facts["directors"]
            took.append(f"directed by {film.directors}")
            counts["directors from Wikidata"] += 1
        if not film.wikidata_id:
            film.wikidata_id = facts["wikidata_id"]
            took.append(f"Wikidata {film.wikidata_id}")
            counts["Wikidata items"] += 1
        if took:
            print(f"ok    {film.name} ({film.imdb_id}), Wikidata: {', '.join(took)}", flush=True)


def from_tmdb(session: Session, owner: User, films: list[Film], counts: collections.Counter[str], *, dry_run: bool) -> None:
    """What TMDB says of the films that miss a year, their TMDB id or a poster; saved every SAVE_EVERY films."""
    asked = [f for f in films if f.year is None or f.tmdb_id is None or f.image_id is None]
    for done, film in enumerate(asked, start=1):
        name = f"{film.name} ({film.imdb_id})"
        try:
            facts = movies.tmdb_find(film.imdb_id or "")
            wanted = bool(facts and facts["poster_url"] and film.image_id is None)
            data = movies.poster_bytes(facts["poster_url"]) if facts and wanted and not dry_run else None
        except (movies.MovieLookupError, OSError, ValueError, KeyError) as e:
            print(f"MISS  {name}, TMDB: {e}", flush=True)
            counts["films TMDB failed on"] += 1
            continue
        if facts is None:
            print(f"MISS  {name}: TMDB does not know it", flush=True)
            counts["films TMDB does not know"] += 1
            continue
        took = []
        if film.year is None and facts["year"] is not None:
            film.year = facts["year"]
            took.append(f"year {film.year}")
            counts["years from TMDB"] += 1
        if film.tmdb_id is None:
            film.tmdb_id = facts["tmdb_id"]
            took.append(f"TMDB {film.tmdb_id}")
            counts["TMDB ids"] += 1
        if data is not None:
            film.image = storage.image(
                owner_id=owner.id, filename=f"tmdb-{film.imdb_id}.jpg", content_type="image/jpeg", data=data
            )
        if wanted:
            took.append("poster")
            counts["posters"] += 1
        elif film.image_id is None:
            counts["films TMDB has no poster of"] += 1
        print(f"{'ok  ' if took else 'MISS'}  {name}, TMDB: {', '.join(took) or 'nothing new'}", flush=True)
        if done % SAVE_EVERY == 0 and not dry_run:
            session.commit()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="the admin whose images the posters are")
    parser.add_argument("--dry-run", action="store_true", help="only print what it would take (fetches no poster)")
    args = parser.parse_args()
    engine = make_engine()
    print(engine.url.render_as_string(hide_password=True))
    counts: collections.Counter[str] = collections.Counter()
    with Session(engine) as session:
        owner = session.scalars(select(User).where(User.email == args.email)).one_or_none()
        if owner is None:
            print(f"fetch_film_details: no account has the email {args.email}", file=sys.stderr)
            return 1
        films = lacking(session)
        print(f"{len(films):,} films miss something", flush=True)
        try:
            from_wikidata(films, counts)
        except (movies.MovieLookupError, OSError, ValueError, KeyError) as e:
            print(f"Wikidata: {e}: going on with TMDB", flush=True)
        if args.dry_run:
            session.flush()
        else:
            session.commit()
        if movies.configured():
            from_tmdb(session, owner, films, counts, dry_run=args.dry_run)
        else:
            print(
                "TMDB_API_KEY is not set: the TMDB ids, the posters and the years only TMDB knows are left for a run that has it"
            )
        if args.dry_run:
            session.rollback()
        else:
            session.commit()
    print(", ".join(f"{n:,} {what}" for what, n in sorted(counts.items())) or "nothing to fill")
    return 0


if __name__ == "__main__":
    sys.exit(main())
