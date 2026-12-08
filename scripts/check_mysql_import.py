#!/usr/bin/env python

"""
Say how far the import of the old MySQL database is, for one user (plan.md).

  scripts/check_mysql_import.py --email me@example.com

For every table of the old database: how many rows it has there (source),
how many of them are here in each state (landed: here as it was, and no
more yet; imported; merged; kept), how many are not here yet (missing), and
how many are here that the old database does not have (unknown), whether
the table itself is recorded with that many rows (recorded), and whether
the rows here are the rows there, value for value (rows: a hash of each
side, blobs told by their own hashes). The last line of the table is all
the tables together.

Then two lines. Whether the old database is safe here: every table
recorded, every row here as it is there, nothing here that is not there
(what stage 2 of the plan asks). And whether the import is whole: that, and
no row left merely landed. It ends with 0 only when the import is whole,
with 1 otherwise; --safe makes it end with 0 when the old database is safe
here. It changes nothing, in either database.

The old database is the local MySQL one (--mysql-socket, --mysql-user,
--mysql-database). The database checked is DATABASE_URL (default: the local
sqlite file); for Cloud SQL run it through the proxy:
scripts/with_cloud_db.sh scripts/check_mysql_import.py ...
"""

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

# the myworld package is in src/, not installed: find it from any directory, no PYTHONPATH needed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy.orm import Session

import legacy
from myworld.models import make_engine

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def check(engine: Engine, source: legacy.Source, email: str, *, safe: bool = False) -> int:
    """Print the tallies of the account of email; 0 when the import is whole (safe: when all of the source is here as it is there), else 1."""
    with Session(engine) as session:
        try:
            owner = legacy.find_owner(session, email)
            found = legacy.tallies(session, owner, source, compare=True)
        except legacy.LegacyError as e:
            print(f"check_mysql_import: {e}", file=sys.stderr)
            return 1
        who = f"{owner.email} (account {owner.id})"
    print(f"{source.describe()} in {engine.url.render_as_string(hide_password=True)}, for {who}")
    for line in legacy.table_lines(found):
        print(line)
    unsafe = [tally.table for tally in found if not tally.safe]
    unfinished = [tally.table for tally in found if not tally.whole]
    if unsafe:
        print(
            f"not safe here: {len(unsafe)} of {len(found)} tables are not recorded, or have rows that are missing, unknown or not as they are there"
        )
    else:
        print(f"safe here: the {len(found)} tables are recorded, and every row of theirs is here as it is there")
    if unfinished:
        print(
            f"not whole: {len(unfinished)} of {len(found)} tables have rows that are not here as they are there or are merely landed"
        )
    else:
        print(f"whole: every row of the {len(found)} tables is here and accounted for")
    return 1 if (unsafe if safe else unfinished) else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="email of the account the old database is of")
    parser.add_argument(
        "--safe",
        action="store_true",
        help="end with 0 when all of the old database is here as it is there, though rows are still merely landed",
    )
    legacy.add_source_arguments(parser)
    args = parser.parse_args()
    engine = make_engine()
    try:
        source = legacy.open_source(args, engine)
    except legacy.LegacyError as e:
        print(f"check_mysql_import: {e}", file=sys.stderr)
        return 1
    try:
        return check(engine, source, args.email, safe=args.safe)
    finally:
        source.close()


if __name__ == "__main__":
    sys.exit(main())
