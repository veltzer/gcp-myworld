#!/usr/bin/env python

"""
Whether every value of the old MySQL database is in a table of ours, for one
user: every column of every table that holds anything, row by row, set
beside the row of ours the old row became (scripts/audit.py says how).

  scripts/with_cloud_db.sh scripts/audit_mysql.py --email me@example.com
  scripts/cloud_run.sh scripts/audit_mysql.py --landed --email me@example.com

Each line is a column: how many of its rows hold a value, how many of those
are here as they were, and how many are not (with some of them); a column
no table of ours holds says so and why. It ends with 0 when every value is
here as it was, with 1 otherwise. It changes nothing, in either database.
"""

import argparse
import sys
from pathlib import Path

# the myworld package is in src/, not installed: find it from any directory, no PYTHONPATH needed
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy.orm import Session

import audit
import legacy
from myworld.models import make_engine


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="email of the account the old database is of")
    parser.add_argument(
        "--examples",
        type=int,
        default=audit.EXAMPLES,
        help=f"how many of a column's differing rows to show (default {audit.EXAMPLES})",
    )
    legacy.add_source_arguments(parser)
    args = parser.parse_args()
    engine = make_engine()
    try:
        source = legacy.open_source(args, engine)
    except legacy.LegacyError as e:
        print(f"audit_mysql: {e}", file=sys.stderr)
        return 1
    try:
        with Session(engine) as session:
            owner = legacy.find_owner(session, args.email)
            columns = audit.Audit(session, owner.id, source, examples=args.examples).run()
    finally:
        source.close()
    width = max(len(f"{c.table}.{c.column}") for c in columns)
    print(f"{'':2}{'column':<{width}}  {'values':>7}  {'here':>7}  {'not':>7}  how")
    for c in columns:
        mark = " " if c.differ == 0 else "≠"
        print(f"{mark} {c.table + '.' + c.column:<{width}}  {c.filled:>7,}  {c.filled - c.differ:>7,}  {c.differ:>7,}  {c.rule}")
        for example in c.differing:
            print(f"{'':{width + 30}}{example}")
    values = sum(c.filled for c in columns)
    missing = sum(c.differ for c in columns)
    wrong = [c for c in columns if c.differ]
    print(
        f"\n{len(columns)} columns, {values:,} values: {values - missing:,} here as they were, {missing:,} not"
        f" ({len(wrong)} columns: {sum(1 for c in wrong if c.carried)} differing, {sum(1 for c in wrong if not c.carried)} not carried)"
    )
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
