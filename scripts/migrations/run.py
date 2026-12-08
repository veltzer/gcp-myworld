#!/usr/bin/env python
"""
What scripts/migrate.sh does to the database DATABASE_URL names (or the
local sqlite file), one step at a time:

  run.py state    where the database is: "empty", "legacy" (it has tables
                  from before the migrations kept count) or its revision
  run.py upgrade [REVISION]
                  apply the migrations it lacks (up to REVISION, when one is
                  named), make the oldest account an admin when no account
                  is one, and say what was done. Once the bytes of the
                  images have left the table (0043) a PostgreSQL database
                  writes the table afresh, to give back the room they took
  run.py baseline mark a database the legacy script has brought up to date
                  as being at the first migration, then upgrade
  run.py drift    how the database differs from what the models declare
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.orm import Session

from myworld.models import ROLE_ADMIN, Base, User, database_url

HERE = Path(__file__).resolve().parent
BASELINE = "0001"
# the migration that takes the bytes of the images out of their table
IMAGES_GONE = "0043"
STEPS = {
    "state": "where the database is: empty, legacy, or its revision",
    "upgrade": "apply the migrations the database lacks",
    "baseline": "mark a database the legacy script brought up to date, then upgrade",
    "drift": "how the database differs from what the models declare",
}


def config() -> Config:
    return Config(str(HERE / "alembic.ini"))


def head() -> str:
    revision = ScriptDirectory.from_config(config()).get_current_head()
    assert revision is not None
    return revision


def state() -> str:
    engine = create_engine(database_url())
    try:
        tables = set(inspect(engine).get_table_names())
        if not tables:
            return "empty"
        if "alembic_version" not in tables:
            return "legacy"
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision() or "empty"
    finally:
        engine.dispose()


def upgrade(target: str = "head") -> None:
    before = state()
    if before == "legacy":
        sys.exit(
            "run.py upgrade: this database is from before the migrations kept count: scripts/migrate.sh brings it up to date first"
        )
    command.upgrade(config(), target)
    after = state()
    if before != "empty" and before < IMAGES_GONE <= after:
        reclaim()
    made = first_admin()
    said = f"nothing to migrate: the database is at {after}" if before == after else f"migrated from {before} to {after}"
    print(said + (f"; user {made} made the first admin" if made is not None else ""))


def reclaim() -> None:
    """
    Write the images table afresh, without the room its bytes took: only
    PostgreSQL keeps it. VACUUM runs in no transaction, so on a connection
    of its own that begins none.
    """
    engine = create_engine(database_url(), isolation_level="AUTOCOMMIT")
    try:
        if engine.dialect.name == "postgresql":
            with engine.connect() as connection:
                connection.execute(text("VACUUM FULL images"))
    finally:
        engine.dispose()


def first_admin() -> int | None:
    """When there are accounts and none is an admin, the oldest becomes one: there is always someone to delegate from."""
    engine = create_engine(database_url())
    try:
        with Session(engine) as session:
            if session.scalar(select(User.id).where(User.role == ROLE_ADMIN).limit(1)) is not None:
                return None
            # by its id and role only: a database stopped at an earlier step lacks columns the model has since
            oldest = session.scalar(select(User.id).order_by(User.id).limit(1))
            if oldest is None:
                return None
            session.execute(update(User).where(User.id == oldest).values(role=ROLE_ADMIN))
            session.commit()
            return oldest
    finally:
        engine.dispose()


def baseline() -> None:
    if state() != "legacy":
        sys.exit(f"run.py baseline: only a database from before the migrations kept count is marked; this one is {state()}")
    command.stamp(config(), BASELINE)
    print(f"marked as being at {BASELINE}")
    upgrade()


def drift() -> None:
    engine = create_engine(database_url())
    with engine.connect() as connection:
        found = compare_metadata(MigrationContext.configure(connection, opts={"compare_type": True}), Base.metadata)
    engine.dispose()
    for difference in found:
        print(difference)
    print(f"{len(found)} difference{'' if len(found) == 1 else 's'} between the database and the models")


def main() -> None:
    step = sys.argv[1] if len(sys.argv) >= 2 else ""
    # upgrade may name the step to stop at: what is added goes in before a deploy, what is dropped after
    if step not in STEPS or len(sys.argv) > (3 if step == "upgrade" else 2):
        print("run.py: say which step:", file=sys.stderr)
        for name, what in STEPS.items():
            print(f"  {name:9} {what}", file=sys.stderr)
        sys.exit(2)
    if step == "state":
        print(state())
    else:
        {"upgrade": lambda: upgrade(*sys.argv[2:]), "baseline": baseline, "drift": drift}[step]()


if __name__ == "__main__":
    main()
