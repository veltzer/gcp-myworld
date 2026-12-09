#!/usr/bin/env python

"""
Bring the old MySQL database into My World, for one user, in stages (plan.md).

  scripts/import_mysql.py --email me@example.com                 only say what the old database has and what is here
  scripts/import_mysql.py --email me@example.com --land          land every table and row, as it is (stage 2)
  scripts/import_mysql.py --email me@example.com --reference     the reference lists, from what landed (stage 3)
  scripts/import_mysql.py --email me@example.com --organizations organizations and logos, from what landed (stage 4)
  scripts/import_mysql.py --email me@example.com --people        people, their ids on other sites and friends (stage 5)
  scripts/import_mysql.py --email me@example.com --locations     locations and devices (stage 6)
  scripts/import_mysql.py --email me@example.com --films         films, their viewings and reviews (stage 7)
  scripts/import_mysql.py --email me@example.com --youtube       YouTube clips, each viewing a row (stage 8)
  scripts/import_mysql.py --email me@example.com --courses       audio courses (stage 9)
  scripts/import_mysql.py --email me@example.com --books         audio books and the other audio (stage 10)
  scripts/import_mysql.py --email me@example.com --library       books and articles (stage 11)
  scripts/import_mysql.py --email me@example.com --activities    the activity log (stage 12)
  scripts/import_mysql.py --email me@example.com --smaller       music played, courses taught, a graph, colors, calendars, backups (stage 13)
  scripts/import_mysql.py --email me@example.com --last          video courses, talks, the tag group kept (stage 14)
  scripts/import_mysql.py --email me@example.com --every         every value in a table of ours (stage 15; scripts/audit_mysql.py)
  scripts/import_mysql.py --landed ...                           read the rows that landed, not MySQL (the ops job has no MySQL)
  scripts/import_mysql.py --email me@example.com --dry-run ...   do it all and say what was done, then roll it back

Every row of the old database lands first, as it was (legacy_rows), and is
then turned into rows of the tables of My World; scripts/check_mysql_import.py
says how far that is. The stages add what is missing and fill what is empty:
they keep every id, change nothing that was typed in the app, and may be run
again. The old database is only read.

The old database is the local MySQL one (--mysql-socket, --mysql-user,
--mysql-database), read as the user running this. The database written is
DATABASE_URL (default: the local sqlite file), and the images go to the
store that goes with it; for the live site run it through
scripts/with_cloud.sh scripts/import_mysql.py ...
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

# the myworld package is in src/, not installed: find it from any directory, no PYTHONPATH needed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy.orm import Session

import legacy
from myworld import storage
from myworld.models import make_engine

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class Stage:
    """A stage of the plan: the flag that asks for it, what it does in a line, and the function that does it (it does not commit) and counts what it did."""

    flag: str
    what: str
    run: Callable[[legacy.Run], dict[str, int]]


# the stages there are, in the order they are done in
STAGES: tuple[Stage, ...] = (
    Stage("land", "stage 2: land every table and every row of the old database, as it is; its blobs become images", legacy.land),
    Stage(
        "reference",
        "stage 3: the reference lists: kinds of id on other sites, credit roles, ways of knowing, languages, ratings, kinds of work",
        legacy.reference,
    ),
    Stage(
        "organizations",
        "stage 4: organizations and logos: each old organization is merged into the one here, which gets only what it lacks",
        legacy.organizations,
    ),
    Stage(
        "people",
        "stage 5: people: each old person is one here or a new one, with their ids on other sites and who is a friend",
        legacy.people,
    ),
    Stage(
        "locations",
        "stage 6: locations and devices: each old one is the one of its name here, or a new one",
        legacy.locations,
    ),
    Stage(
        "films",
        "stage 7: films: the films by their IMDb id, their titles, directors, how they are known, viewings and reviews",
        legacy.films,
    ),
    Stage(
        "youtube",
        "stage 8: YouTube clips: each viewing a row of youtube_videos (the one here that day, or a new one), with company and review",
        legacy.youtube_clips,
    ),
    Stage(
        "courses",
        "stage 9: audio courses: each the course here or a new one, with its ids, lecturers, makers, files, hearing and review",
        legacy.audio_courses,
    ),
    Stage(
        "books",
        "stage 10: audio books: each the book here or a new one, an MP3 version of it with its files and makers, a listen and a review",
        legacy.audio_books,
    ),
    Stage(
        "library",
        "stage 11: books and articles: each the entry of the library here or a new one, with its authors, ids, readings and reviews",
        legacy.books_and_articles,
    ),
    Stage(
        "activities",
        "stage 12: the activity log: each old activity the one of its name here or a new one, and each thing done a row of the log",
        legacy.activity_log,
    ),
    Stage(
        "smaller",
        "stage 13: the smaller sets: music played, courses taught, the graph and its points, colors, calendars and backups",
        legacy.smaller_sets,
    ),
    Stage(
        "last",
        "stage 14: the works left for the end: the video courses (audio courses marked video) and the talks",
        legacy.last_works,
    ),
    Stage(
        "every",
        "stage 15: every value in a table of ours: exact lengths, refresh dates, sizes, the tag group, old names beside ours",
        legacy.every_value,
    ),
)


def _done(stage: Stage, run: legacy.Run) -> tuple[dict[str, int], list[str]]:
    """Do a stage: what it counted, and what it has to say of single rows."""
    run.notes.clear()
    counts = stage.run(run)
    return counts, list(run.notes)


def import_mysql(engine: Engine, source: legacy.Source, email: str, stages: Sequence[Stage], *, dry_run: bool) -> int:
    """Do the stages for the account of email, say what the old database has and what is here, and commit (or roll back, for a dry run)."""
    with Session(engine) as session:
        try:
            owner = legacy.find_owner(session, email)
            run = legacy.Run(session, owner, source, dry_run=dry_run)
            done = [(stage, *_done(stage, run)) for stage in stages]
            session.flush()
            whole = legacy.total(legacy.tallies(session, owner, source))
        except (legacy.LegacyError, storage.StorageError) as e:
            print(f"import_mysql: {e}", file=sys.stderr)
            return 1
        who = f"{owner.email} (account {owner.id})"
        if dry_run:
            session.rollback()
        else:
            session.commit()
    print(f"{source.describe()} into {engine.url.render_as_string(hide_password=True)}, for {who}")
    for stage, counts, notes in done:
        print(f"--{stage.flag}: {', '.join(f'{count:,} {what}' for what, count in counts.items()) or 'nothing to do'}")
        for note in notes:
            print(f"    {note}")
    if not done:
        print(f"no stage was asked for, so nothing was changed. The stages: {', '.join('--' + stage.flag for stage in STAGES)}")
    print(f"{whole.table}, {legacy.summary(whole)}{' (dry run: rolled back)' if dry_run and done else ''}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="email of the account the old database is of")
    parser.add_argument("--dry-run", action="store_true", help="do it all and print what was done, then roll it back")
    legacy.add_source_arguments(parser)
    for stage in STAGES:
        parser.add_argument(f"--{stage.flag}", action="store_true", help=stage.what)
    args = parser.parse_args()
    if args.landed and args.land:
        print(
            "import_mysql: --land reads MySQL, and --landed says there is none: land from where the MySQL server is",
            file=sys.stderr,
        )
        return 2
    engine = make_engine()
    try:
        source = legacy.open_source(args, engine)
    except legacy.LegacyError as e:
        print(f"import_mysql: {e}", file=sys.stderr)
        return 1
    try:
        return import_mysql(
            engine,
            source,
            args.email,
            [stage for stage in STAGES if getattr(args, stage.flag.replace("-", "_"))],
            dry_run=args.dry_run,
        )
    finally:
        source.close()


if __name__ == "__main__":
    sys.exit(main())
