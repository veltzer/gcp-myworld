#!/usr/bin/env python

"""
Say how far the import of the old MySQL database is, for one user (plan.md).

  scripts/check_mysql_import.py --email me@example.com

For every table of the old database: how many rows it has there (source),
how many of them are here in each state (landed: here as it was, and no
more yet; imported; merged; kept), how many are not here yet (missing), and
how many are here that the old database does not have (unknown). The last
line is all the tables together.

It ends with 0 only when the import is whole: every row of the old database
is here, none is left merely landed, and nothing is here that is not there.
Otherwise it ends with 1. It changes nothing, in either database.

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


def check(engine: Engine, source: legacy.Source, email: str) -> int:
    """ Print the tallies of the account of email; 0 when the import is whole, 1 when it is not or cannot be told. """
    with Session(engine) as session:
        try:
            owner = legacy.find_owner(session, email)
            found = legacy.tallies(session, owner, source)
        except legacy.LegacyError as e:
            print(f"check_mysql_import: {e}", file=sys.stderr)
            return 1
        who = f"{owner.email} (account {owner.id})"
    print(f"{source.describe()} in {engine.url.render_as_string(hide_password=True)}, for {who}")
    for line in legacy.table_lines(found):
        print(line)
    unfinished = [tally.table for tally in found if not tally.whole]
    if unfinished:
        print(f"not whole: {len(unfinished)} of {len(found)} tables have rows that are missing, merely landed or unknown")
        return 1
    print(f"whole: every row of the {len(found)} tables is here and accounted for")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="email of the account the old database is of")
    legacy.add_source_arguments(parser)
    args = parser.parse_args()
    try:
        source = legacy.open_source(args)
    except legacy.LegacyError as e:
        print(f"check_mysql_import: {e}", file=sys.stderr)
        return 1
    try:
        return check(make_engine(), source, args.email)
    finally:
        source.close()


if __name__ == "__main__":
    sys.exit(main())
