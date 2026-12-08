#!/usr/bin/env python

"""
Reconcile the import of the old MySQL database with what it became here,
for one user (plan.md, stage 15).

  scripts/with_cloud_db.sh scripts/reconcile_mysql.py --email me@example.com
  scripts/cloud_run.sh scripts/reconcile_mysql.py --landed --email me@example.com

Three parts (scripts/reconcile.py says each): whether every old row that
points at a row of ours points at one that is here (found); the totals the
plan asks to agree, counted there and here (totals); and works picked at
random, field by field (spot checks: --seed picks them, --spots none
skips them). A line that does not agree is marked "≠". It ends with 0 when
everything agrees, with 1 otherwise. It changes nothing, in either
database.

The old database is the local MySQL one, or with --landed its rows as they
landed here (the same rows: scripts/check_mysql_import.py says so).
"""

import argparse
import sys
from pathlib import Path

# the myworld package is in src/, not installed: find it from any directory, no PYTHONPATH needed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy.orm import Session

import legacy
import reconcile
from myworld.models import make_engine


def _lines(title: str, lines: list[reconcile.Line]) -> int:
    """Print counted lines under a title; how many do not agree."""
    print(f"\n{title}")
    width = max((len(line.what) for line in lines), default=0)
    for line in lines:
        mark = " " if line.ok else "≠"
        print(f"{mark} {line.what:<{width}}  {line.old:>9,}  {line.here:>9,}  {line.note}".rstrip())
    return sum(not line.ok for line in lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="email of the account the old database is of")
    parser.add_argument("--seed", type=int, default=15, help="what picks the works of the spot checks (default 15)")
    parser.add_argument("--spots", choices=("some", "none"), default="some", help="none: no spot checks")
    legacy.add_source_arguments(parser)
    args = parser.parse_args()
    engine = make_engine()
    try:
        source = legacy.open_source(args, engine)
    except legacy.LegacyError as e:
        print(f"reconcile_mysql: {e}", file=sys.stderr)
        return 1
    try:
        with Session(engine) as session:
            owner = legacy.find_owner(session, args.email)
            check = reconcile.Reconciler(session, owner.id, source)
            print(
                f"{source.describe()} and {engine.url.render_as_string(hide_password=True)}, for {owner.email} (account {owner.id})"
            )
            print("(each line: what, there, here)")
            wrong = _lines("Found: old rows that point at a row of ours, and those whose row is here", check.found())
            wrong += _lines("Totals", check.totals())
            if args.spots == "some":
                spots = check.spots(args.seed)
                print(f"\nSpot checks (seed {args.seed}): each field there, and here")
                for spot in spots:
                    mark = " " if spot.ok else "≠"
                    print(f"{mark} {spot.work} | {spot.field} | {spot.old} | {spot.here}")
                wrong += sum(not spot.ok for spot in spots)
    except legacy.LegacyError as e:
        print(f"reconcile_mysql: {e}", file=sys.stderr)
        return 1
    finally:
        source.close()
    print(f"\n{'everything agrees' if not wrong else f'{wrong:,} lines do not agree'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
