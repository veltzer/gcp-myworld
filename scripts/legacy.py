"""
What scripts/import_mysql.py and scripts/check_mysql_import.py share: the
old MySQL database as a source of rows, and the count of what became of
them here (plan.md).

The old database is read and never written. It is the local one, reached
through its socket as the user running the script, with no password (the
server knows who is at the other end of a socket).

The rows land in legacy_rows (LegacyRow), each once by its table and id,
and each with a state: landed (here as it was, and no more yet), imported,
merged or kept. A row lands with every column, its values as MySQL has
them: a number as a number, a text as it is, a date, a time or a decimal as
the text MySQL prints, NULL as null. A blob is the one value that changes
form: its bytes are kept as an image of the store (myworld.storage), named
by an images row, and the landed row has what names them (its hash, its
size, its type). The tables land too (legacy_tables, LegacyTable): how each
was defined and how many rows it had, the empty ones as well.

A tally says, for one table, how many rows the source has, how many are
here in each state, how many are not here yet, how many are here that the
source does not have, whether the table itself is recorded, and whether
the rows here are, value for value, the rows there (a hash of each side).
"""

import getpass
import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import pymysql
import pymysql.converters
import pymysql.cursors
from pymysql.constants import FIELD_TYPE
from sqlalchemy import insert, inspect, select

from myworld import storage
from myworld.models import LEGACY_LANDED, LEGACY_STATES, Image, LegacyRow, LegacyTable, User

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Iterator

    from sqlalchemy.orm import Session

SOCKET = "/var/run/mysqld/mysqld.sock"
DATABASE = "myworld"
# every table of the old database has one: its primary key, an integer
ID = "id"
# rows sent to the database at a time, as one statement of many rows: a row a statement is a trip to
# the database each, hours of them from here to the site's (a statement holds 65,535 values at most, a row is 6)
BATCH = 500
# how the bytes of an image begin, by its type: the types the store keeps that the old database has
MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"))
# what MySQL's values are read as: the driver's own reading, but for dates, times and decimals,
# which stay the text MySQL prints (a date of zeros has no other form, and a decimal keeps its digits)
CONVERSIONS = {
    key: value for key, value in pymysql.converters.conversions.items()
    if key not in (FIELD_TYPE.DATE, FIELD_TYPE.TIME, FIELD_TYPE.DATETIME, FIELD_TYPE.TIMESTAMP, FIELD_TYPE.DECIMAL, FIELD_TYPE.NEWDECIMAL)
}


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

    def definition(self, table: str) -> str:
        """ How a table is defined: its columns and their types, its keys. """
        ...

    def rows(self, table: str) -> Iterator[dict[str, Any]]:
        """ The rows of a table, in the order of their ids, each a value for every column: a number, a text, bytes or None. """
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
            self.connection = pymysql.connect(unix_socket=socket, user=user, database=database, charset="utf8mb4", conv=CONVERSIONS)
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

    def definition(self, table: str) -> str:
        with self.connection.cursor() as cursor:
            cursor.execute(f"SHOW CREATE TABLE {quoted(table)}")
            found = cursor.fetchone()
            if found is None:
                raise LegacyError(f"{table}: MySQL does not say how it is defined")
            return str(found[1])

    def rows(self, table: str) -> Iterator[dict[str, Any]]:
        with self.connection.cursor(pymysql.cursors.SSDictCursor) as cursor:
            cursor.execute(f"SELECT * FROM {quoted(table)} ORDER BY {quoted(ID)}")
            yield from cursor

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


# ─── a row as it lands ───────────────────────────────────────────────────────

def content_type_of(data: bytes, where: str) -> str:
    """ The type of the image these bytes are, told by how they begin. """
    found = next((content_type for magic, content_type in MAGIC if data.startswith(magic)), None)
    if found is None:
        raise LegacyError(f"{where}: {len(data):,} bytes that are not a JPEG, a PNG or a GIF: nowhere to keep them")
    return found


def landed_value(value: object, where: str) -> object:
    """ A value as it is kept in a landed row: itself, but for bytes, which are told by their hash, size and type. """
    if isinstance(value, bytes):
        return {"sha256": hashlib.sha256(value).hexdigest(), "size": len(value), "content_type": content_type_of(value, where)}
    if value is None or isinstance(value, (int, str)):
        return value
    raise LegacyError(f"{where}: a value of a kind that is not kept ({type(value).__name__})")


def landed_data(table: str, row: dict[str, Any]) -> dict[str, Any]:
    """ A row of the source as it is kept: every column. """
    return {column: landed_value(value, f"{table} {row[ID]}, {column}") for column, value in row.items()}


def rows_hash(rows: Iterable[dict[str, Any]]) -> str:
    """ One hash of landed rows, in the order given: the same rows, value for value, have the same. """
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def image_filename(table: str, source_id: int, column: str, content_type: str) -> str:
    """ What the images row of a blob is called: where the blob was. """
    return f"mysql-{table}-{source_id}-{column}{storage.EXTENSIONS[content_type]}"


@dataclass
class Run:
    """ What a stage is given: the session it writes through (it does not commit), whose rows they are, the old database, and whether it is all to be rolled back. """

    session: Session
    owner: User
    source: Source
    dry_run: bool = False


def keep_images(run: Run, table: str, row: dict[str, Any], named: set[str]) -> int:
    """
    Keep the bytes of the blobs of a row as images of the store, each named
    by an images row (one the store sweeps is one no row names); named has
    the filenames of the images the account has, and gains these. A dry run
    keeps nothing: it only counts. Returns how many it kept.
    """
    kept = 0
    for column, value in row.items():
        if not isinstance(value, bytes):
            continue
        content_type = content_type_of(value, f"{table} {row[ID]}, {column}")
        filename = image_filename(table, int(row[ID]), column, content_type)
        if filename in named:
            continue
        named.add(filename)
        kept += 1
        if not run.dry_run:
            run.session.add(storage.image(owner_id=run.owner.id, filename=filename, content_type=content_type, data=value))
    return kept


def land(run: Run) -> dict[str, int]:
    """
    Land every table and every row of the source that is not here yet, as
    it is. What is here is left as it is, so it may be run again, and after
    a run that stopped midway.
    """
    session, owner = run.session, run.owner
    counts = {"tables recorded": 0, "tables already recorded": 0, "rows landed": 0, "rows already here": 0, "images kept": 0}
    recorded = set(session.scalars(select(LegacyTable.name).where(LegacyTable.owner_id == owner.id)))
    named = set(session.scalars(select(Image.filename).where(Image.owner_id == owner.id, Image.filename.like("mysql-%"))))
    for table in run.source.tables():
        ids = run.source.ids(table)
        if table in recorded:
            counts["tables already recorded"] += 1
        else:
            session.add(LegacyTable(owner_id=owner.id, name=table, definition=run.source.definition(table), rows=len(ids)))
            counts["tables recorded"] += 1
        here = set(session.scalars(select(LegacyRow.source_id).where(LegacyRow.owner_id == owner.id, LegacyRow.source_table == table)))
        counts["rows already here"] += len(here & set(ids))
        if here >= set(ids):
            continue
        batch: list[dict[str, Any]] = []
        for row in run.source.rows(table):
            source_id = int(row[ID])
            if source_id in here:
                continue
            counts["images kept"] += keep_images(run, table, row, named)
            batch.append({"owner_id": owner.id, "source_table": table, "source_id": source_id, "data": landed_data(table, row), "state": LEGACY_LANDED, "target_table": ""})
            if len(batch) == BATCH:
                session.execute(insert(LegacyRow).values(batch))
                batch = []
        if batch:
            session.execute(insert(LegacyRow).values(batch))
        counts["rows landed"] += len(set(ids) - here)
    session.flush()
    return counts


# ─── what became of the rows ─────────────────────────────────────────────────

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
    # the table itself is here (legacy_tables), with the number of rows the source has
    recorded: bool = False
    # the rows here are the rows there, value for value; None when not compared
    same: bool | None = None

    @property
    def here(self) -> int:
        return sum(self.states.values())

    @property
    def whole(self) -> bool:
        """ The table is recorded, every row of the source is here as it is there and accounted for, and nothing else is. """
        return self.recorded and self.missing == 0 and self.unknown == 0 and self.states[LEGACY_LANDED] == 0 and self.same is not False

    @property
    def safe(self) -> bool:
        """ All of it is here, as it is there: what stage 2 of the plan asks. Whether each row is accounted for is another matter. """
        return self.recorded and self.missing == 0 and self.unknown == 0 and self.same is not False


def tallies(session: Session, owner: User, source: Source, *, compare: bool = False) -> list[Tally]:
    """
    A tally for every table of the source, and for every table that has
    rows here though the source has no such table. compare reads every row
    of both sides and says whether they are the same.
    """
    recorded: dict[str, int] = dict(session.execute(select(LegacyTable.name, LegacyTable.rows).where(LegacyTable.owner_id == owner.id)).all())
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
        tally = Tally(table, source=len(ids), missing=len(ids - set(rows)), unknown=len(set(rows) - ids), recorded=recorded.get(table) == len(ids))
        for state in rows.values():
            tally.states[state] += 1
        if compare and table in names:
            kept = session.scalars(
                select(LegacyRow.data).where(LegacyRow.owner_id == owner.id, LegacyRow.source_table == table).order_by(LegacyRow.source_id)
            )
            tally.same = rows_hash(kept) == rows_hash(landed_data(table, row) for row in source.rows(table))
        found.append(tally)
    return found


def total(found: list[Tally]) -> Tally:
    """ All the tables as one. """
    whole = Tally(f"{len(found)} tables", recorded=all(tally.recorded for tally in found))
    compared = [tally.same for tally in found if tally.same is not None]
    whole.same = all(compared) if compared else None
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
    header = ["table", "source", *LEGACY_STATES, "missing", "unknown", "recorded", "rows"]
    rows = [
        [
            tally.table,
            *(f"{n:,}" for n in (tally.source, *tally.states.values(), tally.missing, tally.unknown)),
            "yes" if tally.recorded else "no",
            "-" if tally.same is None else "same" if tally.same else "differ",
        ]
        for tally in [*found, total(found)]
    ]
    widths = [max(len(line[column]) for line in [header, *rows]) for column in range(len(header))]
    return [
        "  ".join(cell.ljust(width) if column == 0 else cell.rjust(width) for column, (cell, width) in enumerate(zip(line, widths, strict=True))).rstrip()
        for line in [header, *rows]
    ]
