#!/usr/bin/env python
"""
How long each list the site serves takes to make, on the database at hand,
for one account: every GET of /api/ that takes no argument, asked as that
account through the app itself (Flask's test client, no network), timed,
with the bytes it sent (gzipped, as to a browser) and the SQL statements it made. For finding
where the time of a page goes on the server; run it beside the live
database: scripts/cloud_run.sh scripts/time_api.py --email ... Only reads.
"""

import argparse
import collections
import statistics
import sys
import time
import warnings
from typing import TYPE_CHECKING

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from myworld import create_app
from myworld.models import Login, User, make_engine

if TYPE_CHECKING:
    import flask

# not lists: the backup, the old database's rows, the search that goes out to IMDb
SKIPPED = ("/api/admin/dump", "/api/admin/legacy", "/api/movies/search")


def paths_of(app: flask.Flask, only: str) -> list[str]:
    """The GETs of /api/ that take no argument, but those SKIPPED, that contain only."""
    return sorted(
        rule.rule
        for rule in app.url_map.iter_rules()
        if rule.rule.startswith("/api/")
        and "GET" in (rule.methods or ())
        and not rule.arguments
        and rule.rule not in SKIPPED
        and only in rule.rule
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip() if __doc__ else None)
    parser.add_argument("--email", required=True, help="the account to ask as")
    parser.add_argument(
        "--repeat", type=int, default=3, help="ask each that many times, keeping the fastest and the median (default 3)"
    )
    parser.add_argument("--only", default="", help="only the paths that contain this")
    parser.add_argument(
        "--statements",
        action="store_true",
        help="also say, for each path, the statements it made most often: where it loads row by row",
    )
    args = parser.parse_args()
    engine = make_engine()
    made: collections.Counter[str] = collections.Counter()

    @event.listens_for(engine, "before_cursor_execute")
    def count(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        made[" ".join(statement.split())] += 1

    with Session(engine) as session:
        login = session.scalars(select(Login).join(User).where(User.email == args.email).order_by(Login.id)).first()
        if login is None:
            print(f"time_api: no account for {args.email}", file=sys.stderr)
            return 1
        login_id = login.id
    with warnings.catch_warnings():
        # the app would have a SECRET_KEY to keep sessions across restarts; this one lives for one run
        warnings.simplefilter("ignore")
        app = create_app(engine)
    client = app.test_client()
    # asked on the site's own name, as a browser asks: another is sent there (redirect_to_canonical_host)
    base = f"https://{app.config['CANONICAL_HOST'] or 'localhost'}"
    with client.session_transaction(base_url=base) as cookie:
        cookie["login_id"] = login_id
    print(f"{'path':<28} {'fastest ms':>10} {'median ms':>10} {'sent kB':>8} {'statements':>10}")
    rows = []
    for path in paths_of(app, args.only):
        times = []
        size = status = 0
        for _ in range(max(1, args.repeat)):
            made.clear()
            start = time.perf_counter()
            # as a browser asks: what is long comes gzipped, and its size is what is sent
            response = client.get(path, base_url=base, headers={"Accept-Encoding": "gzip"})
            times.append((time.perf_counter() - start) * 1000)
            size, status = len(response.data), response.status_code
        rows.append((path, min(times), statistics.median(times), size, made.total(), status, made.most_common(3)))
    for path, fastest, median, size, total, status, most in sorted(rows, key=lambda row: row[2], reverse=True):
        flag = "" if status == 200 else f"  (status {status})"
        print(f"{path:<28} {fastest:>10.0f} {median:>10.0f} {size / 1000:>8.0f} {total:>10}{flag}")
        if args.statements:
            for statement, times_made in most:
                if times_made > 1:
                    print(f"    {times_made:>6} x {statement[:300]}")
    print(
        f"{len(rows)} paths, {sum(row[2] for row in rows) / 1000:.1f} s in all (medians), {sum(row[3] for row in rows) / 1e6:.1f} MB"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
