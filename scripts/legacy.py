"""
What scripts/import_mysql.py and scripts/check_mysql_import.py share: the
old MySQL database as a source of rows, and the count of what became of
them here (plan.md).

The old database is read and never written. It is the local one, reached
through its socket as the user running the script, with no password (the
server knows who is at the other end of a socket).

The rows land in legacy_rows (LegacyRow), each once by its table and id,
and each with a state: landed (here as it was, and no more yet), imported,
merged or kept. A tally says, for one table, how many rows the source has,
how many are here in each state, how many are not here yet, and how many
are here that the source does not have.
"""

import getpass
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import pymysql
from sqlalchemy import inspect, select

from myworld.models import LEGACY_LANDED, LEGACY_STATES, LegacyRow, User

if TYPE_CHECKING:
    import argparse

    from sqlalchemy.orm import Session

SOCKET = "/var/run/mysqld/mysqld.sock"
DATABASE = "myworld"
# every table of the old database has one: its primary key, an integer
ID = "id"


class LegacyError(Exception):
    pass


class Source(Protocol):
    """ Where the old rows are read from: the MySQL database, or what a test says it has. """

    def describe(self) -> str:
        """ What it is, for the line that says what was read. """
        ...

    def tables(self) -> list[str]:
        """ The names of its tables, in order. """
        ...

    def ids(self, table: str) -> list[int]:
        """ The ids of the rows of a table, in order. """
        ...


def quoted(name: str) -> str:
    """ A table's or a column's name as MySQL takes it, whatever is in it. """
    return "`" + name.replace("`", "``") + "`"


class MySQLSource:
    """ The old database, through the local socket. Only ever reads. """

    def __init__(self, socket: str, user: str, database: str) -> None:
        self.socket = socket
        self.database = database
        try:
            self.connection = pymysql.connect(unix_socket=socket, user=user, database=database, charset="utf8mb4")
        except pymysql.MySQLError as e:
            raise LegacyError(f"cannot read the MySQL database {database} at {socket} as {user}: {e}") from e

    def describe(self) -> str:
        return f"MySQL {self.database} at {self.socket}"

    def tables(self) -> list[str]:
        with self.connection.cursor() as cursor:
            cursor.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
                (self.database,),
            )
            return [str(row[0]) for row in cursor.fetchall()]

    def ids(self, table: str) -> list[int]:
        with self.connection.cursor() as cursor:
            cursor.execute(f"SELECT {quoted(ID)} FROM {quoted(table)} ORDER BY {quoted(ID)}")
            return [int(row[0]) for row in cursor.fetchall()]

    def close(self) -> None:
        self.connection.close()


def add_source_arguments(parser: argparse.ArgumentParser) -> None:
    """ Where the old database is: the same options for every script that reads it. """
    parser.add_argument("--mysql-socket", default=SOCKET, help=f"the socket of the MySQL server (default: {SOCKET})")
    parser.add_argument("--mysql-user", default=getpass.getuser(), help="the MySQL user (default: the user running this)")
    parser.add_argument("--mysql-database", default=DATABASE, help=f"the old database (default: {DATABASE})")


def open_source(args: argparse.Namespace) -> MySQLSource:
    return MySQLSource(args.mysql_socket, args.mysql_user, args.mysql_database)


def find_owner(session: Session, email: str) -> User:
    """ The account the old rows are of. """
    if not inspect(session.get_bind()).has_table(LegacyRow.__tablename__):
        raise LegacyError(f"the database has no {LegacyRow.__tablename__} table: run scripts/migrate.sh first")
    owner = session.scalars(select(User).where(User.email == email)).first()
    if owner is None:
        raise LegacyError(f"no account for {email}: sign in once first")
    return owner


@dataclass
class Tally:
    """ One table of the old database: how many rows it has there, and what became of them here. """

    table: str
    source: int = 0
    # how many are here, by state
    states: dict[str, int] = field(default_factory=lambda: dict.fromkeys(LEGACY_STATES, 0))
    # in the source and not here
    missing: int = 0
    # here and not in the source
    unknown: int = 0

    @property
    def here(self) -> int:
        return sum(self.states.values())

    @property
    def whole(self) -> bool:
        """ Every row of the source is here and accounted for, and nothing else is. """
        return self.missing == 0 and self.unknown == 0 and self.states[LEGACY_LANDED] == 0


def tallies(session: Session, owner: User, source: Source) -> list[Tally]:
    """ A tally for every table of the source, and for every table that has rows here though the source has no such table. """
    here: dict[str, dict[int, str]] = {}
    for table, source_id, state in session.execute(
        select(LegacyRow.source_table, LegacyRow.source_id, LegacyRow.state).where(LegacyRow.owner_id == owner.id)
    ):
        here.setdefault(table, {})[source_id] = state
    names = source.tables()
    found: list[Tally] = []
    for table in [*names, *sorted(set(here) - set(names))]:
        ids = set(source.ids(table)) if table in names else set()
        rows = here.get(table, {})
        tally = Tally(table, source=len(ids), missing=len(ids - set(rows)), unknown=len(set(rows) - ids))
        for state in rows.values():
            tally.states[state] += 1
        found.append(tally)
    return found


def total(found: list[Tally]) -> Tally:
    """ All the tables as one. """
    whole = Tally(f"{len(found)} tables")
    for tally in found:
        whole.source += tally.source
        whole.missing += tally.missing
        whole.unknown += tally.unknown
        for state, count in tally.states.items():
            whole.states[state] += count
    return whole


def summary(tally: Tally) -> str:
    """ A tally in a line: "87,744 rows: 0 landed, 0 imported, 0 merged, 0 kept, 87,744 not here yet". """
    parts = [f"{count:,} {state}" for state, count in tally.states.items()]
    parts.append(f"{tally.missing:,} not here yet")
    if tally.unknown:
        parts.append(f"{tally.unknown:,} here that the source does not have")
    return f"{tally.source:,} rows: {', '.join(parts)}"


def table_lines(found: list[Tally]) -> list[str]:
    """ The tallies as a table of text, a line each and the total last. """
    header = ["table", "source", *LEGACY_STATES, "missing", "unknown"]
    rows = [
        [tally.table, *(f"{n:,}" for n in (tally.source, *tally.states.values(), tally.missing, tally.unknown))]
        for tally in [*found, total(found)]
    ]
    widths = [max(len(line[column]) for line in [header, *rows]) for column in range(len(header))]
    return [
        "  ".join(cell.ljust(width) if column == 0 else cell.rjust(width) for column, (cell, width) in enumerate(zip(line, widths, strict=True))).rstrip()
        for line in [header, *rows]
    ]
