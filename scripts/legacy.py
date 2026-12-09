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

import collections
import datetime as dt
import difflib
import getpass
import hashlib
import json
import zoneinfo
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import pymysql
import pymysql.converters
import pymysql.cursors
from pymysql.constants import FIELD_TYPE
from sqlalchemy import case, insert, inspect, select, update
from sqlalchemy.orm import Session

from myworld import languages, names, storage, timeutil
from myworld.models import (
    DEFAULT_LANGUAGE,
    LEGACY_IMAGE_PREFIX,
    LEGACY_IMPORTED,
    LEGACY_KEPT,
    LEGACY_LANDED,
    LEGACY_MERGED,
    LEGACY_STATES,
    RATING_MAX,
    RATING_MIN,
    ROLE_ADMIN,
    Activity,
    ActivityDone,
    AudioBook,
    AudioBookHeard,
    AudioBookListen,
    AudioBookVersion,
    AudioCourse,
    Backup,
    Calendar,
    Certification,
    Color,
    Credit,
    CreditRole,
    Device,
    EpisodeHeard,
    Evidence,
    EvidenceKind,
    ExternalId,
    ExternalKind,
    Film,
    FilmTitle,
    FilmWatch,
    Genre,
    Graph,
    GraphPoint,
    Honorific,
    Image,
    Language,
    LegacyRow,
    LegacyTable,
    Location,
    MediaFile,
    MediaKind,
    MusicPlay,
    Organization,
    Person,
    PersonRelation,
    PersonRelationType,
    PersonType,
    Read,
    RelationType,
    TagGroup,
    Talk,
    TaughtCourse,
    User,
    UserWork,
    Work,
    WorkKind,
    YouTubeVideo,
    audio_course_lecturers,
    film_watch_companions,
    library_entry_authors,
    person_type_links,
    youtube_video_companions,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Iterator

    from sqlalchemy import Engine, Table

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
    key: value
    for key, value in pymysql.converters.conversions.items()
    if key
    not in (
        FIELD_TYPE.DATE,
        FIELD_TYPE.TIME,
        FIELD_TYPE.DATETIME,
        FIELD_TYPE.TIMESTAMP,
        FIELD_TYPE.DECIMAL,
        FIELD_TYPE.NEWDECIMAL,
    )
}


class LegacyError(Exception):
    pass


class Source(Protocol):
    """Where the old rows are read from: the MySQL database, or what a test says it has."""

    def describe(self) -> str:
        """What it is, for the line that says what was read."""
        ...

    def tables(self) -> list[str]:
        """The names of its tables, in order."""
        ...

    def ids(self, table: str) -> list[int]:
        """The ids of the rows of a table, in order."""
        ...

    def definition(self, table: str) -> str:
        """How a table is defined: its columns and their types, its keys."""
        ...

    def rows(self, table: str) -> Iterator[dict[str, Any]]:
        """The rows of a table, in the order of their ids, each a value for every column: a number, a text, bytes or None."""
        ...


def quoted(name: str) -> str:
    """A table's or a column's name as MySQL takes it, whatever is in it."""
    return "`" + name.replace("`", "``") + "`"


class MySQLSource:
    """The old database, through the local socket. Only ever reads."""

    def __init__(self, socket: str, user: str, database: str) -> None:
        self.socket = socket
        self.database = database
        try:
            self.connection = pymysql.connect(
                unix_socket=socket, user=user, database=database, charset="utf8mb4", conv=CONVERSIONS
            )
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
    """Where the old database is: the same options for every script that reads it."""
    parser.add_argument("--mysql-socket", default=SOCKET, help=f"the socket of the MySQL server (default: {SOCKET})")
    parser.add_argument("--mysql-user", default=getpass.getuser(), help="the MySQL user (default: the user running this)")
    parser.add_argument("--mysql-database", default=DATABASE, help=f"the old database (default: {DATABASE})")
    parser.add_argument(
        "--landed",
        action="store_true",
        help="read the old database from the rows that landed here, not from MySQL: for where MySQL is not (scripts/cloud_run.sh)",
    )


class LandedSource:
    """
    The old database as it landed here: the tables and rows the first stage
    kept (legacy_tables, legacy_rows) of one account. For running the
    later stages, which work from those rows, where the MySQL server is
    not: in the ops job (scripts/cloud_run.sh). A row is as it landed, so
    an image in it is the name it was kept under, not its bytes: landing
    again from here would land nothing new, and is refused.
    """

    def __init__(self, engine: Engine, email: str) -> None:
        self.engine = engine
        self.email = email
        with Session(engine) as session:
            self.owner_id = find_owner(session, email).id

    def describe(self) -> str:
        return f"the old database as it landed for {self.email}"

    def tables(self) -> list[str]:
        with Session(self.engine) as session:
            return list(
                session.scalars(select(LegacyTable.name).where(LegacyTable.owner_id == self.owner_id).order_by(LegacyTable.name))
            )

    def ids(self, table: str) -> list[int]:
        with Session(self.engine) as session:
            return list(
                session.scalars(
                    select(LegacyRow.source_id)
                    .where(LegacyRow.owner_id == self.owner_id, LegacyRow.source_table == table)
                    .order_by(LegacyRow.source_id)
                )
            )

    def definition(self, table: str) -> str:
        with Session(self.engine) as session:
            return session.scalars(
                select(LegacyTable.definition).where(LegacyTable.owner_id == self.owner_id, LegacyTable.name == table)
            ).one()

    def rows(self, table: str) -> Iterator[dict[str, Any]]:
        with Session(self.engine) as session:
            yield from session.scalars(
                select(LegacyRow.data)
                .where(LegacyRow.owner_id == self.owner_id, LegacyRow.source_table == table)
                .order_by(LegacyRow.source_id)
            )

    def close(self) -> None:
        """Nothing is held open."""


def open_source(args: argparse.Namespace, engine: Engine) -> MySQLSource | LandedSource:
    """The old database: MySQL's, or, with --landed, the rows of the account of --email that landed in engine's database."""
    if args.landed:
        return LandedSource(engine, args.email)
    return MySQLSource(args.mysql_socket, args.mysql_user, args.mysql_database)


def find_owner(session: Session, email: str) -> User:
    """The account the old rows are of."""
    if not inspect(session.get_bind()).has_table(LegacyRow.__tablename__):
        raise LegacyError(f"the database has no {LegacyRow.__tablename__} table: run scripts/migrate.sh first")
    owner = session.scalars(select(User).where(User.email == email)).first()
    if owner is None:
        raise LegacyError(f"no account for {email}: sign in once first")
    return owner


# ─── a row as it lands ───────────────────────────────────────────────────────


def content_type_of(data: bytes, where: str) -> str:
    """The type of the image these bytes are, told by how they begin."""
    found = next((content_type for magic, content_type in MAGIC if data.startswith(magic)), None)
    if found is None:
        raise LegacyError(f"{where}: {len(data):,} bytes that are not a JPEG, a PNG or a GIF: nowhere to keep them")
    return found


def landed_value(value: object, where: str) -> object:
    """A value as it is kept in a landed row: itself, but for bytes, which are told by their hash, size and type."""
    if isinstance(value, bytes):
        return {"sha256": hashlib.sha256(value).hexdigest(), "size": len(value), "content_type": content_type_of(value, where)}
    if value is None or isinstance(value, (int, str)):
        return value
    # bytes already kept so (the landed rows read back, as --landed does)
    if isinstance(value, dict) and set(value) == BLOB_KEYS:
        return value
    raise LegacyError(f"{where}: a value of a kind that is not kept ({type(value).__name__})")


# what a landed row keeps of bytes
BLOB_KEYS = frozenset({"sha256", "size", "content_type"})


def landed_data(table: str, row: dict[str, Any]) -> dict[str, Any]:
    """A row of the source as it is kept: every column."""
    return {column: landed_value(value, f"{table} {row[ID]}, {column}") for column, value in row.items()}


def rows_hash(rows: Iterable[dict[str, Any]]) -> str:
    """One hash of landed rows, in the order given: the same rows, value for value, have the same."""
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def image_filename(table: str, source_id: int, column: str, content_type: str) -> str:
    """What the images row of a blob is called: where the blob was."""
    return f"{LEGACY_IMAGE_PREFIX}{table}-{source_id}-{column}{storage.EXTENSIONS[content_type]}"


@dataclass
class Run:
    """What a stage is given: the session it writes through (it does not commit), whose rows they are, the old database, and whether it is all to be rolled back."""

    session: Session
    owner: User
    source: Source
    dry_run: bool = False
    # what a stage has to say of single rows: what it filled, what it found otherwise than the old database has it
    notes: list[str] = field(default_factory=list)
    # what a stage asks more than once, by what it asks (targets_cache)
    cache: dict[str, dict[int, int]] = field(default_factory=dict)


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
        here = set(
            session.scalars(select(LegacyRow.source_id).where(LegacyRow.owner_id == owner.id, LegacyRow.source_table == table))
        )
        counts["rows already here"] += len(here & set(ids))
        if here >= set(ids):
            continue
        batch: list[dict[str, Any]] = []
        for row in run.source.rows(table):
            source_id = int(row[ID])
            if source_id in here:
                continue
            counts["images kept"] += keep_images(run, table, row, named)
            batch.append(
                {
                    "owner_id": owner.id,
                    "source_table": table,
                    "source_id": source_id,
                    "data": landed_data(table, row),
                    "state": LEGACY_LANDED,
                    "target_table": "",
                }
            )
            if len(batch) == BATCH:
                session.execute(insert(LegacyRow).values(batch))
                batch = []
        if batch:
            session.execute(insert(LegacyRow).values(batch))
        counts["rows landed"] += len(set(ids) - here)
    session.flush()
    return counts


# ─── stage 3: the reference lists ────────────────────────────────────────────
#
# From here on a stage reads the rows that landed, not MySQL: it takes the
# rows of a table that are still merely landed, and says what became of
# each. A row that is in another state was dealt with, and is left alone:
# that is what makes a stage safe to run again.

# what a kind of work is, a yes or a no each: the column of the old database, and ours
WORK_KIND_FLAGS = (
    ("isVideo", "is_video"),
    ("isAudio", "is_audio"),
    ("isLive", "is_live"),
    ("isText", "is_text"),
    ("isStudy", "is_study"),
)


def waiting(run: Run, table: str, *also: str) -> list[LegacyRow]:
    """
    The rows of an old table that are still merely landed, in the order of
    their ids; and those in the states of also: the rows an earlier run
    kept as landed, which now go to a table of ours like the rest.
    """
    return list(
        run.session.scalars(
            select(LegacyRow)
            .where(
                LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table, LegacyRow.state.in_((LEGACY_LANDED, *also))
            )
            .order_by(LegacyRow.source_id)
        )
    )


def settle(row: LegacyRow, state: str, table: str = "", target_id: int | None = None, key: str = "") -> None:
    """Say what became of a landed row."""
    row.state, row.target_table, row.target_id, row.target_key = state, table, target_id, key


def bring_shared(
    run: Run,
    table: str,
    model: type[Any],
    keys: tuple[str, ...],
    values: Callable[[dict[str, Any]], dict[str, Any]],
    what: str,
    counts: dict[str, int],
    rows: list[LegacyRow] | None = None,
) -> None:
    """
    Bring the landed rows of an old table (or the rows given) into a shared list of ours. A row
    that is there already (told by the first of keys that finds one: what
    it is known by, then its name) is merged into it: its id stays, what it
    says stays, and only what it leaves empty is filled. One that is not is
    added.
    """
    session = run.session
    counts.setdefault(f"{what} added", 0)
    counts.setdefault(f"{what} already there", 0)
    for row in waiting(run, table) if rows is None else rows:
        said = values(row.data)
        found = next(
            (
                there
                for key in keys
                if (there := session.scalars(select(model).where(getattr(model, key) == said[key])).first()) is not None
            ),
            None,
        )
        if found is None:
            found = model(**said)
            session.add(found)
            session.flush()
            settle(row, LEGACY_IMPORTED, model.__tablename__, found.id)
            counts[f"{what} added"] += 1
            continue
        for name, value in said.items():
            if not getattr(found, name):
                setattr(found, name, value)
        settle(row, LEGACY_MERGED, model.__tablename__, found.id)
        counts[f"{what} already there"] += 1


def bring_languages(run: Run, counts: dict[str, int]) -> None:
    """
    Every language of the old database is a language of ours. One is told
    by its code: the two-letter one where it has one, as ours are, else the
    three-letter one of its own name (what a language tag says). One that
    is here already is merged into it, and gets the three-letter codes it
    lacks; one that is not is added, with no script said (the Languages
    page says it, and the language-scripts check asks for it).
    """
    session = run.session
    by_code = {language.code: language for language in session.scalars(select(Language))}
    names = {language.name for language in by_code.values()}
    position = max((language.position for language in by_code.values()), default=0)
    counts.update({"languages added": 0, "languages already there": 0, "languages given their three-letter codes": 0})
    for row in waiting(run, "TbLanguage", LEGACY_KEPT, LEGACY_MERGED):
        old = row.data
        code = old["iso_639_1_code"] or old["iso_639_2T_code"]
        found = by_code.get(code)
        if found is None:
            if old["name"] in names:
                raise LegacyError(f"TbLanguage {row.source_id}: {old['name']} ({code}) has the name of another language here")
            position += 1
            found = Language(
                code=code,
                name=old["name"],
                script="",
                position=position,
                iso_639_2b=old["iso_639_2B_code"],
                iso_639_2t=old["iso_639_2T_code"],
            )
            session.add(found)
            by_code[code] = found
            names.add(found.name)
            settle(row, LEGACY_IMPORTED, Language.__tablename__, key=code)
            counts["languages added"] += 1
            continue
        if not found.iso_639_2b or not found.iso_639_2t:
            found.iso_639_2b = found.iso_639_2b or old["iso_639_2B_code"]
            found.iso_639_2t = found.iso_639_2t or old["iso_639_2T_code"]
            counts["languages given their three-letter codes"] += 1
        if row.state != LEGACY_MERGED:
            settle(row, LEGACY_MERGED, Language.__tablename__, key=code)
            counts["languages already there"] += 1


def reference(run: Run) -> dict[str, int]:
    """
    Stage 3 of the plan: the reference lists. Every row goes to a table of
    ours: the kinds of id on other sites, the roles of a credit, the ways a
    work is known, the genres, the media and the kinds of work become rows
    of the shared lists of ours, and every language a language of ours
    (bring_languages). A rating is merged into the number it is. The
    honorifics wait for the people (stage 5). A row an earlier run kept as
    landed, or merged into no table, goes to its table now.
    """
    session, owner = run.session, run.owner
    if owner.role != ROLE_ADMIN:
        raise LegacyError(
            f"{owner.email} is not an admin: the reference lists are shared by every account, and only an admin brings them"
        )
    counts: dict[str, int] = {}
    bring_shared(
        run,
        "TbExternalType",
        ExternalKind,
        ("name",),
        lambda data: {
            "name": data["name"],
            "label": data["idname"],
            "template": data["template"],
            "remark": data["remark"] or "",
        },
        "site kinds",
        counts,
    )
    bring_shared(
        run,
        "TbWkWorkContribType",
        CreditRole,
        ("slug", "name"),
        lambda data: {"slug": data["slug"], "name": data["name"], "description": data["description"]},
        "credit roles",
        counts,
    )
    bring_shared(
        run,
        "TbAuthorization",
        EvidenceKind,
        ("name",),
        lambda data: {"name": data["name"], "description": data["description"]},
        "ways of knowing",
        counts,
    )
    bring_shared(
        run,
        "TbGenre",
        Genre,
        ("slug", "name"),
        lambda data: {"slug": data["slug"], "name": data["name"], "remark": data["remark"] or ""},
        "genres",
        counts,
        waiting(run, "TbGenre", LEGACY_KEPT),
    )
    bring_shared(
        run,
        "TbMedia",
        MediaKind,
        ("name",),
        lambda data: {"name": data["name"], "description": data["description"]},
        "media",
        counts,
        waiting(run, "TbMedia", LEGACY_KEPT),
    )
    # a kind of work an earlier run merged into the table its works go to, or kept as landed, is a row of work_kinds like the rest
    kinds = [
        row for row in waiting(run, "TbWkWorkType", LEGACY_KEPT, LEGACY_MERGED) if row.target_table != WorkKind.__tablename__
    ]
    bring_shared(
        run,
        "TbWkWorkType",
        WorkKind,
        ("name",),
        lambda data: {
            "name": data["name"],
            "remark": data["remark"] or "",
            **{ours: bool(data[theirs]) for theirs, ours in WORK_KIND_FLAGS},
        },
        "kinds of work",
        counts,
        kinds,
    )
    bring_languages(run, counts)

    counts["ratings merged"] = 0
    for row in waiting(run, "TbRating"):
        value = row.data["value"]
        if not isinstance(value, int) or not RATING_MIN <= value <= RATING_MAX or str(row.data["name"]) != str(value):
            raise LegacyError(
                f"TbRating {row.source_id}: {row.data['name']!r} worth {value!r} is not a rating from {RATING_MIN} to {RATING_MAX}"
            )
        settle(row, LEGACY_MERGED, key=f"rating {value}")
        counts["ratings merged"] += 1
    session.flush()
    return counts


# ─── stage 4: organizations and logos ────────────────────────────────────────

# what an old organization was to the user, a flag each: the relation type of ours it is
ORGANIZATION_FLAGS = (("funcTeaching", "Teaching"), ("funcConsulting", "Consulting"), ("funcCertification", "Certification"))

# an old organization that is no organization but a certification of ours, matched by hand: its old id -> the certification's name
CERTIFICATIONS_BY_HAND = {
    100: "AWS Certified Instructor: Architecting on AWS",
    105: "AWS Certified Solutions Architect - Associate",
}


def fill_organization(run: Run, organization: Organization, old: dict[str, Any], relation_types: dict[str, RelationType]) -> int:
    """
    Give an organization of ours what the old one has and it lacks, and
    nothing else: the website and the remark when it has none, and in its
    details the old id, slug, address and date. What it was to the user
    (the three flags) is given only to one that says nothing of that; one
    that does is left as it is, and what differs is noted. How many fields
    were filled.
    """
    filled: list[str] = []
    if old["url"] and not organization.website:
        organization.website = old["url"]
        filled.append("website")
    if old["remark"] and not organization.remark:
        organization.remark = old["remark"]
        filled.append("remark")
    elif old["remark"] and old["remark"] != organization.remark:
        run.notes.append(f"{organization.name}: its remark is kept, the old one is {old['remark']!r}")
    details = dict(organization.details)
    for key, value in (("id", old["id"]), ("slug", old["slug"]), ("old_url", old["url"]), ("from_date", old["fromDate"])):
        if value and key not in details:
            details[key] = value
            filled.append(f"details.{key}")
    if details != organization.details:
        organization.details = details
    wanted = [name for flag, name in ORGANIZATION_FLAGS if old[flag]]
    have = {relation.name for relation in organization.relations}
    if wanted and not have:
        for name in wanted:
            if name not in relation_types:
                relation_types[name] = RelationType(owner_id=run.owner.id, name=name)
                run.session.add(relation_types[name])
            organization.relations.append(relation_types[name])
            filled.append(f"relation {name}")
    elif set(wanted) - have:
        lacking = ", ".join(name for name in wanted if name not in have)
        run.notes.append(
            f"{organization.name}: its relations ({', '.join(sorted(have))}) are kept, the old database also says {lacking}"
        )
    if filled:
        run.notes.append(f"{organization.name}: filled {', '.join(filled)}")
    return len(filled)


def logo_homes(run: Run) -> dict[int, list[Organization]]:
    """The organizations of ours each old logo was the logo of, by what became of the old organizations: old image id -> them."""
    session = run.session
    homes: dict[int, list[Organization]] = {}
    rows = session.scalars(
        select(LegacyRow)
        .where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbOrganization", LegacyRow.state == LEGACY_MERGED)
        .order_by(LegacyRow.source_id)
    )
    for row in rows:
        organization: Organization | None = None
        if row.target_table == Organization.__tablename__:
            organization = session.get(Organization, row.target_id)
        elif row.target_table == Certification.__tablename__:
            certification = session.get(Certification, row.target_id)
            organization = certification.organization if certification else None
        if organization is not None and organization not in homes.setdefault(row.data["imageId"], []):
            homes[row.data["imageId"]].append(organization)
    return homes


def organizations(run: Run) -> dict[str, int]:
    """
    Stage 4 of the plan: organizations and logos. An old organization is
    one of ours, found by the old id our row keeps (details), then by its
    slug, then by its name; it is merged into it, and ours gets only what
    it lacks (fill_organization). One that is a certification of ours is
    merged into that. One that is neither stops the stage: it is matched
    by hand first. An old logo is a bitmap, and ours are SVG: it is merged
    into the logo its organization has. One whose organization has no logo
    waits, landed, to be traced into an SVG (doc/logos.md).
    """
    session, owner = run.session, run.owner
    ours = list(session.scalars(select(Organization).where(Organization.owner_id == owner.id).order_by(Organization.id)))
    by_id = {organization.details["id"]: organization for organization in ours if "id" in organization.details}
    by_slug = {organization.details["slug"]: organization for organization in ours if "slug" in organization.details}
    by_name = {organization.name.strip().casefold(): organization for organization in ours}
    relation_types = {kind.name: kind for kind in session.scalars(select(RelationType).where(RelationType.owner_id == owner.id))}
    counts = {
        "organizations merged": 0,
        "certifications merged": 0,
        "fields filled": 0,
        "logos merged": 0,
        "logos waiting to be traced": 0,
    }
    for row in waiting(run, "TbOrganization"):
        old = row.data
        if row.source_id in CERTIFICATIONS_BY_HAND:
            name = CERTIFICATIONS_BY_HAND[row.source_id]
            certification = session.scalars(
                select(Certification).where(Certification.owner_id == owner.id, Certification.name == name)
            ).first()
            if certification is None:
                raise LegacyError(
                    f"TbOrganization {row.source_id} ({old['name']}) is the certification {name}, and there is no such certification"
                )
            settle(row, LEGACY_MERGED, Certification.__tablename__, certification.id)
            counts["certifications merged"] += 1
            continue
        found = by_id.get(old["id"]) or by_slug.get(old["slug"]) or by_name.get(old["name"].strip().casefold())
        if found is None:
            raise LegacyError(
                f"TbOrganization {row.source_id} ({old['name']}) is none of the organizations here: match it by hand first"
            )
        counts["fields filled"] += fill_organization(run, found, old, relation_types)
        settle(row, LEGACY_MERGED, Organization.__tablename__, found.id)
        counts["organizations merged"] += 1
    session.flush()
    homes = logo_homes(run)
    for row in waiting(run, "TbImage"):
        of = homes.get(row.source_id, [])
        with_logo = next((organization for organization in of if organization.image_id is not None), None)
        if with_logo is not None:
            settle(row, LEGACY_MERGED, Image.__tablename__, with_logo.image_id)
            counts["logos merged"] += 1
        elif of:
            run.notes.append(f"{of[0].name} has no logo: the old one ({row.data['name']}) waits to be traced into an SVG")
            counts["logos waiting to be traced"] += 1
        else:
            settle(row, LEGACY_KEPT)
            counts["logos of no organization kept as landed"] = counts.get("logos of no organization kept as landed", 0) + 1
    session.flush()
    return counts


# ─── stage 5: people ─────────────────────────────────────────────────────────

# an old person who is one of ours under another name, matched by hand: their old id -> the name ours is shown by
PEOPLE_BY_HAND = {
    # the same people, their middle name written otherwise
    5: "Daniel C. Dennet",
    48: "William W. Cook",
    78: "Richard P. Feynman",
    # "Orit's friend": ours is "Friend of Orit Wasserman"
    969: "Michal",
}
# an old person with the name of one of ours who is someone else, so a person of their own: the film director Robert
# Stevenson (ours is the writer Robert Louis), another Michal, and someone with no name at all
NEW_PEOPLE_BY_HAND = frozenset({702, 955, 963})

# the old group whose members are friends of the account's own person, and the relation of ours that says so
FRIENDS_GROUP = "friends"
FRIEND_OF = "Friend of"


def targets(run: Run, table: str) -> dict[int, int]:
    """What the rows of an old table became, those that became a row with an id: old id -> ours."""
    found = run.session.execute(
        select(LegacyRow.source_id, LegacyRow.target_id).where(
            LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table, LegacyRow.target_id.is_not(None)
        )
    )
    return {source_id: target_id for source_id, target_id in found if target_id is not None}


def _person_key(first: str | None, middle: str | None, surname: str | None) -> str:
    """A name to match people by: its parts, however they are spaced, hyphenated or cased."""
    return names.key(" ".join(part for part in (first, middle, surname) if part))


def _match_people(run: Run, rows: list[LegacyRow]) -> dict[int, Person | None]:
    """
    Which of our people each old person is: old id -> ours, or None for
    one to add. The first is the account's own person. One matched by hand
    is who the hand says. Any other is ours only when exactly one of ours
    has their name and no other old person does; with no one of that name
    here they are new. Everyone else is ambiguous, and the stage stops
    with all of them, to be settled by hand.
    """
    ours = list(run.session.scalars(select(Person).where(Person.owner_id == run.owner.id).order_by(Person.id)))
    by_key: dict[str, list[Person]] = collections.defaultdict(list)
    for person in ours:
        by_key[_person_key(person.first_name, person.middle_name, person.surname)].append(person)
    old_keys = collections.Counter(_person_key(row.data["firstname"], row.data["othername"], row.data["surname"]) for row in rows)
    found: dict[int, Person | None] = {}
    unsettled: list[str] = []
    for row in rows:
        old = row.data
        key = _person_key(old["firstname"], old["othername"], old["surname"])
        same = by_key.get(key, [])
        if row.source_id == 1:
            me = [person for person in ours if person.is_self]
            if len(me) != 1:
                raise LegacyError(
                    "the first person of the old database is the account's own, and the account has no person of its own"
                )
            found[row.source_id] = me[0]
        elif row.source_id in PEOPLE_BY_HAND:
            named = [person for person in ours if person.name == PEOPLE_BY_HAND[row.source_id]]
            if len(named) != 1:
                raise LegacyError(
                    f"TbIdPerson {row.source_id} is {PEOPLE_BY_HAND[row.source_id]} by hand, and {len(named)} people here have that name"
                )
            found[row.source_id] = named[0]
        elif row.source_id in NEW_PEOPLE_BY_HAND or not same:
            found[row.source_id] = None
        elif len(same) == 1 and old_keys[key] == 1:
            found[row.source_id] = same[0]
        else:
            unsettled.append(f"{row.source_id} ({key or old['remark']}: {len(same)} here, {old_keys[key]} there)")
    if unsettled:
        raise LegacyError(
            f"TbIdPerson: settle by hand (PEOPLE_BY_HAND, NEW_PEOPLE_BY_HAND) who these are: {'; '.join(unsettled)}"
        )
    return found


def _bring_people(run: Run, honorifics: dict[int, str], counts: dict[str, int]) -> None:
    """The old people: each merged into ours, which gets only what it lacks, or added, their name in its parts as ours are."""
    rows = waiting(run, "TbIdPerson")
    counts.update({"people added": 0, "people already there": 0})
    added: list[tuple[LegacyRow, Person]] = []
    for row, ours in zip(rows, _match_people(run, rows).values(), strict=True):
        old = row.data
        honorific = honorifics.get(old["honorificId"], "")
        if ours is None:
            _, first, middle, surname = names.tidy("", old["firstname"] or "", old["othername"] or "", old["surname"] or "")
            if not (first or middle or surname or old["remark"]):
                raise LegacyError(f"TbIdPerson {row.source_id} has no name and no remark: a person needs one")
            new = Person(
                owner_id=run.owner.id,
                honorific=honorific,
                first_name=first,
                middle_name=middle,
                surname=surname,
                description=old["remark"] or "",
                ordinal=old["ordinal"],
            )
            run.session.add(new)
            added.append((row, new))
            counts["people added"] += 1
            continue
        filled = []
        for field_name, value in (
            ("honorific", honorific),
            ("middle_name", old["othername"] or ""),
            ("description", old["remark"] or ""),
        ):
            if value and not getattr(ours, field_name):
                setattr(ours, field_name, value)
                filled.append(field_name)
        if old["ordinal"] is not None and ours.ordinal is None:
            ours.ordinal = old["ordinal"]
            filled.append("ordinal")
        if filled:
            run.notes.append(f"{ours.name}: filled {', '.join(filled)}")
        settle(row, LEGACY_MERGED, Person.__tablename__, ours.id)
        counts["people already there"] += 1
    run.session.flush()
    for row, person in added:
        settle(row, LEGACY_IMPORTED, Person.__tablename__, person.id)


def _bring_friends(run: Run, people: dict[int, int], counts: dict[str, int]) -> None:
    """The one group of the old database, friends: each member is a friend of the account's own person, as our relations say it."""
    session, owner = run.session, run.owner
    counts.update({"friends added": 0, "friends already there": 0})
    groups = waiting(run, "TbIdGrp")
    members = waiting(run, "TbIdGrpPerson")
    if not groups and not members:
        return
    kind = session.scalars(
        select(PersonRelationType).where(PersonRelationType.owner_id == owner.id, PersonRelationType.name == FRIEND_OF)
    ).first()
    if kind is None:
        kind = PersonRelationType(owner_id=owner.id, name=FRIEND_OF)
        session.add(kind)
        session.flush()
    for row in groups:
        if row.data["name"] != FRIENDS_GROUP:
            raise LegacyError(
                f"TbIdGrp {row.source_id}: {row.data['name']} is not the group of friends, and there is no home for it"
            )
        settle(row, LEGACY_MERGED, PersonRelationType.__tablename__, kind.id)
    me = session.scalars(select(Person).where(Person.owner_id == owner.id, Person.is_self)).one()
    added: list[tuple[LegacyRow, PersonRelation]] = []
    for row in members:
        friend = people.get(row.data["personId"])
        if friend is None:
            raise LegacyError(f"TbIdGrpPerson {row.source_id}: person {row.data['personId']} is no one here")
        # the account's own person, in their own group of friends: they are who the others are friends of
        if friend == me.id:
            settle(row, LEGACY_MERGED, Person.__tablename__, me.id)
            counts["friends already there"] += 1
            continue
        relation = session.scalars(
            select(PersonRelation).where(
                PersonRelation.person_id == friend, PersonRelation.relation_type_id == kind.id, PersonRelation.other_id == me.id
            )
        ).first()
        if relation is not None:
            settle(row, LEGACY_MERGED, PersonRelation.__tablename__, relation.id)
            counts["friends already there"] += 1
            continue
        relation = PersonRelation(person_id=friend, relation_type_id=kind.id, other_id=me.id)
        session.add(relation)
        added.append((row, relation))
        counts["friends added"] += 1
    session.flush()
    for row, relation in added:
        settle(row, LEGACY_IMPORTED, PersonRelation.__tablename__, relation.id)


def _bring_person_ids(run: Run, people: dict[int, int], counts: dict[str, int]) -> None:
    """The ids people have on other sites: each a row of external_ids, of the kind the old one was, with when it was checked."""
    kinds = targets(run, "TbExternalType")
    added: list[tuple[LegacyRow, ExternalId]] = []
    for row in waiting(run, "TbIdPersonExternal"):
        old = row.data
        if old["personId"] not in people or old["externalId"] not in kinds:
            raise LegacyError(
                f"TbIdPersonExternal {row.source_id}: its person or its kind of id is not here yet (run --reference first)"
            )
        external = ExternalId(
            owner_id=run.owner.id,
            kind_id=kinds[old["externalId"]],
            code=old["externalCode"],
            checked_at=dt.datetime.fromisoformat(old["checkedDate"]) if old["checkedDate"] else None,
            person_id=people[old["personId"]],
        )
        run.session.add(external)
        added.append((row, external))
    run.session.flush()
    for row, external in added:
        settle(row, LEGACY_IMPORTED, ExternalId.__tablename__, external.id)
    counts["ids on other sites added"] = len(added)


def people(run: Run) -> dict[str, int]:
    """
    Stage 5 of the plan: people. Each old person is one of ours or a new
    one (_match_people), their honorific the word the old list has for it.
    The members of the group of friends are friends of the account's own
    person. Their ids on other sites are rows of external_ids. The
    honorifics themselves are merged into the column of people they are
    written in.
    """
    counts: dict[str, int] = {}
    honorifics = {
        row.source_id: row.data["name"]
        for row in run.session.scalars(
            select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbIdHonorific")
        )
    }
    _bring_people(run, honorifics, counts)
    brought = targets(run, "TbIdPerson")
    _bring_friends(run, brought, counts)
    _bring_person_ids(run, brought, counts)
    words = waiting(run, "TbIdHonorific")
    for row in words:
        settle(row, LEGACY_MERGED, Person.__tablename__, key=f"honorific {row.data['name']}".strip())
    counts["honorifics merged"] = len(words)
    run.session.flush()
    return counts


# ─── stage 6: locations and devices ──────────────────────────────────────────

# an old location that is one of ours under another name: its old id -> the name ours has
# (the user said on 2026-12-08 that the last two are the same places)
LOCATIONS_BY_HAND = {3: "Night Walks", 5: "Mothers house", 42: "Brothers house"}
DEVICE_FLAGS = {"is_video": "isVideo", "is_audio": "isAudio", "is_text": "isText", "is_browser": "isBrowser"}
LOCATION_FLAGS = {"is_video": "isVideo"}


def _bring_listed(
    run: Run, table: str, model: type[Device | Location], what: str, flags: dict[str, str], by_hand: dict[int, str]
) -> dict[str, int]:
    """
    The rows of an old list the account keeps (devices, locations): each is
    the one of ours of its name (however it is cased, or the one the hand
    says), which gets only what it lacks: its description, its old short
    name, and what it plays when ours says nothing of that. One that is
    none of ours is added.
    """
    session, owner = run.session, run.owner
    ours = {row.name.casefold(): row for row in session.scalars(select(model).where(model.owner_id == owner.id))}
    counts = {f"{what} added": 0, f"{what} already there": 0}
    added: list[tuple[LegacyRow, Device | Location]] = []
    for row in waiting(run, table):
        old = row.data
        said = {ours_flag: bool(old[theirs]) for ours_flag, theirs in flags.items()}
        description = old.get("description") or old.get("remark") or ""
        name = by_hand.get(row.source_id, old["name"])
        mine = ours.get(name.casefold())
        if mine is None:
            if row.source_id in by_hand:
                raise LegacyError(f"{table} {row.source_id} is {name} by hand, and there is none of that name here")
            new = model(owner_id=owner.id, name=name, description=description, slug=old["slug"], **said)
            session.add(new)
            ours[name.casefold()] = new
            added.append((row, new))
            counts[f"{what} added"] += 1
            continue
        filled = []
        if description and not mine.description:
            mine.description = description
            filled.append("description")
        if not mine.slug:
            mine.slug = old["slug"]
        if any(said.values()) and not any(getattr(mine, flag) for flag in flags):
            for flag, value in said.items():
                setattr(mine, flag, value)
        if filled:
            run.notes.append(f"{mine.name}: filled {', '.join(filled)}")
        if name != old["name"]:
            run.notes.append(f"{old['name']} is {mine.name} here")
        settle(row, LEGACY_MERGED, model.__tablename__, mine.id)
        counts[f"{what} already there"] += 1
    session.flush()
    for row, new in added:
        settle(row, LEGACY_IMPORTED, model.__tablename__, new.id)
    return counts


def _join_locations(run: Run) -> int:
    """
    An old location an earlier run added as a new one, which the hand now
    says is one of ours: the rows at it are at ours, ours gets what it
    lacks of it, it goes, and its old row is merged into ours. How many.
    """
    session, owner = run.session, run.owner
    joined = 0
    for row in waiting(run, "TbLocation", LEGACY_IMPORTED):
        name = LOCATIONS_BY_HAND.get(row.source_id)
        if row.state != LEGACY_IMPORTED or name is None or row.target_id is None:
            continue
        added = session.get_one(Location, row.target_id)
        ours = session.scalars(select(Location).where(Location.owner_id == owner.id, Location.name == name)).first()
        if ours is None:
            raise LegacyError(f"TbLocation {row.source_id} is {name} by hand, and there is none of that name here")
        if ours.id == added.id:
            continue
        for model in (AudioCourse, AudioBookListen, EpisodeHeard, FilmWatch, YouTubeVideo):
            session.execute(update(model).where(model.location_id == added.id).values(location_id=ours.id))
        ours.description = ours.description or added.description
        ours.slug = ours.slug or added.slug
        ours.is_video = ours.is_video or added.is_video
        run.notes.append(f"{added.name} is {ours.name} here")
        session.delete(added)
        settle(row, LEGACY_MERGED, Location.__tablename__, ours.id)
        joined += 1
    session.flush()
    return joined


def locations(run: Run) -> dict[str, int]:
    """
    Stage 6 of the plan: where things were watched and heard, and on what.
    The old locations and devices are rows of the account's own lists of
    them (the Locations and Devices pages), matched by name.
    """
    joined = _join_locations(run)
    counts = _bring_listed(run, "TbLocation", Location, "locations", LOCATION_FLAGS, LOCATIONS_BY_HAND)
    counts["locations joined"] = joined
    counts.update(_bring_listed(run, "TbDevice", Device, "devices", DEVICE_FLAGS, {}))
    return counts


# ─── stage 7: films ──────────────────────────────────────────────────────────

# the kind of work that is a film, the kind of id that is IMDb's of a film, and the profession of one who directed one
FILM_WORK_KIND = "video movie"
IMDB_TITLE_KIND = "imdb_title_id"
DIRECTOR_ROLE = "Movie Director"
FILM_DIRECTOR = "Film Director"
# the old times are the clock's in Israel; one not known is the first second there was
ISRAEL = zoneinfo.ZoneInfo("Asia/Jerusalem")
NO_TIME = "1970-01-01 02:00:00"
# a review is of the viewing it was written after: this long after, at most, for one written the same night
REVIEW_SLACK = dt.timedelta(days=1)
# how many rows one statement settles, or adds to a table that only links two others
CHUNK = 500

type Landed = tuple[int, dict[str, Any]]
type Settled = tuple[int, int | None, str]


def landed(run: Run, table: str) -> list[Landed]:
    """The rows of an old table that are still merely landed, as (the id of the landed row, its data), in the order of their old ids."""
    found = run.session.execute(
        select(LegacyRow.id, LegacyRow.data)
        .where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table, LegacyRow.state == LEGACY_LANDED)
        .order_by(LegacyRow.source_id)
    )
    return [(row_id, data) for row_id, data in found]


def settle_many(run: Run, state: str, table: str, rows: list[Settled]) -> None:
    """
    Say what became of many landed rows at once, each (the id of the landed
    row, the id of ours, its key): a statement for every CHUNK of them, not
    one a row, which over a network is the difference of an hour.
    """
    for start in range(0, len(rows), CHUNK):
        chunk = rows[start : start + CHUNK]
        ids = {row_id: target_id for row_id, target_id, _key in chunk if target_id is not None}
        keys = {row_id: key for row_id, _target_id, key in chunk if key}
        run.session.execute(
            update(LegacyRow)
            .where(LegacyRow.id.in_([row_id for row_id, _target_id, _key in chunk]))
            .values(
                state=state,
                target_table=table,
                target_id=case(ids, value=LegacyRow.id, else_=None) if ids else None,
                target_key=case(keys, value=LegacyRow.id, else_="") if keys else "",
            )
            .execution_options(synchronize_session=False)
        )


def targets_in(run: Run, table: str, ours: str) -> dict[int, int]:
    """What the rows of an old table became in one table of ours: old id -> ours."""
    found = run.session.execute(
        select(LegacyRow.source_id, LegacyRow.target_id).where(
            LegacyRow.owner_id == run.owner.id,
            LegacyRow.source_table == table,
            LegacyRow.target_table == ours,
            LegacyRow.target_id.is_not(None),
        )
    )
    return {source_id: target_id for source_id, target_id in found if target_id is not None}


def _languages(run: Run) -> dict[int, str]:
    """What the old languages are here: old id -> the code of ours."""
    found = run.session.execute(
        select(LegacyRow.source_id, LegacyRow.target_key).where(
            LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbLanguage", LegacyRow.target_key != ""
        )
    )
    return dict(found.all())


def _me(run: Run) -> int:
    """The id of the account's own person: the viewer, and the reviewer, that is the user."""
    return run.session.scalars(select(Person.id).where(Person.owner_id == run.owner.id, Person.is_self)).one()


def old_time(written: str | None) -> dt.datetime | None:
    """A time of the old database, the clock's in Israel, in UTC; None for none, and for the one that says it is not known."""
    if not written or written == NO_TIME:
        return None
    return dt.datetime.fromisoformat(written).replace(tzinfo=ISRAEL).astimezone(dt.UTC).replace(tzinfo=None)


def _old_id_of(run: Run, table: str, name: str) -> int:
    """The old id of the row of a small old list that has that name."""
    found = run.session.scalars(
        select(LegacyRow.source_id)
        .where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table)
        .where(LegacyRow.data["name"].as_string() == name)
    ).all()
    if len(found) != 1:
        raise LegacyError(f"{table}: {len(found)} rows are called {name}, and the films need exactly one")
    return found[0]


def _bring_films(run: Run, counts: dict[str, int]) -> dict[int, int]:
    """
    The old works that are films: each is the film here with its IMDb id,
    which gets how long it runs when it does not say, or a new one. The
    row that held its IMDb id is merged into it. Old work id -> our film,
    of every film brought so far.
    """
    session = run.session
    kind = _old_id_of(run, "TbWkWorkType", FILM_WORK_KIND)
    imdb_kind = _old_id_of(run, "TbExternalType", IMDB_TITLE_KIND)
    works = [(row_id, data) for row_id, data in landed(run, "TbWkWork") if data["typeId"] == kind]
    film_ids = {data["id"] for _row_id, data in works} | set(targets_in(run, "TbWkWork", Film.__tablename__))
    externals = [(row_id, data) for row_id, data in landed(run, "TbWkWorkExternal") if data["workId"] in film_ids]
    stray = [data["id"] for _row_id, data in externals if data["externalId"] != imdb_kind]
    if stray:
        raise LegacyError(f"TbWkWorkExternal {stray[:5]}: ids of films that are not IMDb's, and a film has no place for them")
    imdb = {data["workId"]: f"tt{data['externalCode'].strip()}" for _row_id, data in externals}
    have = {film.imdb_id: film for film in session.scalars(select(Film).where(Film.imdb_id.is_not(None)))}
    counts.update({"films added": 0, "films already there": 0})
    added: list[tuple[int, Film]] = []
    merged: list[Settled] = []
    of_work: dict[int, Film] = {}
    for row_id, old in works:
        code = imdb.get(old["id"])
        if code is None:
            raise LegacyError(f"TbWkWork {old['id']} ({old['name']}) is a film with no IMDb id: a film here is known by it")
        minutes = round(float(old["length"]) / 60) if old["length"] else None
        film = have.get(code)
        if film is None:
            film = Film(kind="film", name=old["name"], imdb_id=code, minutes=minutes)
            session.add(film)
            have[code] = film
            added.append((row_id, film))
            counts["films added"] += 1
        else:
            if film.minutes is None:
                film.minutes = minutes
            if names.key(film.name) != names.key(old["name"]):
                run.notes.append(f"{code}: {old['name']} there is {film.name} here")
            merged.append((row_id, 0, ""))
            counts["films already there"] += 1
        of_work[old["id"]] = film
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Film.__tablename__, [(row_id, film.id, "") for row_id, film in added])
    by_row = {row_id: of_work[old["id"]].id for row_id, old in works}
    settle_many(run, LEGACY_MERGED, Film.__tablename__, [(row_id, by_row[row_id], "") for row_id, _zero, _key in merged])
    settle_many(
        run,
        LEGACY_MERGED,
        Film.__tablename__,
        [(row_id, of_work[data["workId"]].id, "imdb_id") for row_id, data in externals if data["workId"] in of_work],
    )
    counts["IMDb ids merged"] = sum(1 for _row_id, data in externals if data["workId"] in of_work)
    return targets_in(run, "TbWkWork", Film.__tablename__)


def _bring_film_titles(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """The other titles of the films: each a row of film_titles, or the one that is there."""
    session = run.session
    rows = [(row_id, data) for row_id, data in landed(run, "TbWkWorkAlias") if data["workId"] in films]
    have = {(title.film_id, title.title): title for title in session.scalars(select(FilmTitle))}
    added: list[tuple[int, FilmTitle]] = []
    merged: list[tuple[int, FilmTitle]] = []
    for row_id, old in rows:
        key = (films[old["workId"]], old["name"])
        title = have.get(key)
        if title is None:
            title = FilmTitle(film_id=key[0], title=key[1])
            session.add(title)
            have[key] = title
            added.append((row_id, title))
        else:
            merged.append((row_id, title))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, FilmTitle.__tablename__, [(row_id, title.id, "") for row_id, title in added])
    settle_many(run, LEGACY_MERGED, FilmTitle.__tablename__, [(row_id, title.id, "") for row_id, title in merged])
    counts.update({"other titles added": len(added), "other titles already there": len(merged)})


def _bring_film_credits(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """
    Who directed the films: each a credit of the person, in the role the
    old one had; the person is a Film Director by profession, and a film
    that does not say who directed it says their names.
    """
    session, owner = run.session, run.owner
    rows = [(row_id, data) for row_id, data in landed(run, "TbWkWorkContrib") if data["workId"] in films]
    counts["credits added"] = len(rows)
    if not rows:
        return
    people = targets(run, "TbIdPerson")
    roles = targets(run, "TbWkWorkContribType")
    director = _old_id_of(run, "TbWkWorkContribType", DIRECTOR_ROLE)
    added: list[tuple[int, Credit]] = []
    by_film: dict[int, list[int]] = collections.defaultdict(list)
    for row_id, old in rows:
        if old["personId"] not in people or old["typeId"] not in roles:
            raise LegacyError(
                f"TbWkWorkContrib {old['id']}: its person or its role is not here yet (run --reference and --people first)"
            )
        credit = Credit(
            owner_id=owner.id,
            role_id=roles[old["typeId"]],
            person_id=people[old["personId"]],
            film_id=films[old["workId"]],
            checked_at=dt.datetime.fromisoformat(old["checkedDate"]) if old["checkedDate"] else None,
        )
        session.add(credit)
        added.append((row_id, credit))
        if old["typeId"] == director:
            by_film[credit.film_id or 0].append(people[old["personId"]])
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Credit.__tablename__, [(row_id, credit.id, "") for row_id, credit in added])
    # the directors are Film Directors by profession
    directors = {person_id for person_ids in by_film.values() for person_id in person_ids}
    profession = session.scalars(
        select(PersonType).where(PersonType.owner_id == owner.id, PersonType.name == FILM_DIRECTOR)
    ).first()
    if profession is None:
        profession = PersonType(owner_id=owner.id, name=FILM_DIRECTOR, description="Directs films")
        session.add(profession)
        session.flush()
    already = set(
        session.scalars(select(person_type_links.c.person_id).where(person_type_links.c.person_type_id == profession.id))
    )
    new = sorted(directors - already)
    for start in range(0, len(new), CHUNK):
        session.execute(
            insert(person_type_links).values(
                [{"person_id": person_id, "person_type_id": profession.id} for person_id in new[start : start + CHUNK]]
            )
        )
    counts["people made Film Directors"] = len(new)
    # and the film says who directed it, where it says nothing
    called = {person.id: person.name for person in session.scalars(select(Person).where(Person.id.in_(directors)))}
    filled = 0
    for film in session.scalars(select(Film).where(Film.id.in_(list(by_film)), Film.directors == "")):
        film.directors = ", ".join(called[person_id] for person_id in by_film[film.id])
        filled += 1
    counts["films given their directors"] = filled


def _bring_film_evidence(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """How the user knows they saw the films: each a row of evidence, of the kind the old one had."""
    rows = [(row_id, data) for row_id, data in landed(run, "TbWkWorkAuthorization") if data["workId"] in films]
    kinds = targets(run, "TbAuthorization")
    added: list[tuple[int, Evidence]] = []
    for row_id, old in rows:
        if old["authorizationId"] not in kinds:
            raise LegacyError(f"TbWkWorkAuthorization {old['id']}: its way of knowing is not here yet (run --reference first)")
        evidence = Evidence(owner_id=run.owner.id, kind_id=kinds[old["authorizationId"]], film_id=films[old["workId"]])
        run.session.add(evidence)
        added.append((row_id, evidence))
    run.session.flush()
    settle_many(run, LEGACY_IMPORTED, Evidence.__tablename__, [(row_id, evidence.id, "") for row_id, evidence in added])
    counts["ways of knowing added"] = len(added)


def _bring_film_watches(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """
    The viewings of the films: each a watch, when it ended (none for one
    that does not say), where, on what, in what language, with its remark.
    The user among its viewers is the watch itself; the others are who it
    was watched with. A viewing with no viewer at all is the user's.
    """
    session, owner = run.session, run.owner
    views = [(row_id, data) for row_id, data in landed(run, "TbWkWorkView") if data["workId"] in films]
    devices, places, people = targets(run, "TbDevice"), targets(run, "TbLocation"), targets(run, "TbIdPerson")
    languages = _languages(run)
    me = _me(run)
    added: list[tuple[int, FilmWatch]] = []
    for row_id, old in views:
        if old["deviceId"] not in devices or old["locationId"] not in places:
            raise LegacyError(f"TbWkWorkView {old['id']}: its device or its location is not here yet (run --locations first)")
        if old["langId"] is not None and old["langId"] not in languages:
            raise LegacyError(f"TbWkWorkView {old['id']}: its language is not here yet (run --reference first)")
        when = old_time(old["endViewDate"])
        remark = old["remark"] or ""
        if old_time(old["startViewDate"]) is not None:
            remark = f"{remark} (started {old['startViewDate']})".strip()
        watch = FilmWatch(
            owner_id=owner.id,
            film_id=films[old["workId"]],
            status="done",
            device_id=devices[old["deviceId"]],
            location_id=places[old["locationId"]],
            language=None if old["langId"] is None else languages[old["langId"]],
            remark=remark,
            date_utcz=when,
            date_timezone=ISRAEL.key if when else "",
        )
        session.add(watch)
        added.append((row_id, watch))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, FilmWatch.__tablename__, [(row_id, watch.id, "") for row_id, watch in added])
    counts["watches added"] = len(added)
    # who watched: the user is the watch, the others its company
    watches = targets_in(run, "TbWkWorkView", FilmWatch.__tablename__)
    viewers = [(row_id, data) for row_id, data in landed(run, "TbWkWorkViewPerson") if data["viewId"] in watches]
    mine: list[Settled] = []
    company: list[Settled] = []
    links = []
    for row_id, old in viewers:
        person = people.get(old["viewerId"])
        if person is None:
            raise LegacyError(f"TbWkWorkViewPerson {old['id']}: person {old['viewerId']} is not here yet (run --people first)")
        watch_id = watches[old["viewId"]]
        if person == me:
            mine.append((row_id, watch_id, ""))
        else:
            company.append((row_id, watch_id, f"person {person}"))
            links.append({"film_watch_id": watch_id, "person_id": person})
    for start in range(0, len(links), CHUNK):
        session.execute(insert(film_watch_companions).values(links[start : start + CHUNK]))
    settle_many(run, LEGACY_MERGED, FilmWatch.__tablename__, mine)
    settle_many(run, LEGACY_IMPORTED, film_watch_companions.name, company)
    counts["companions added"] = len(company)
    seen = {old["viewId"] for _row_id, old in viewers}
    for _row_id, old in views:
        if old["id"] not in seen:
            run.notes.append(f"viewing {old['id']} names no one who watched: it is yours")


def _pair[W: (FilmWatch, YouTubeVideo, AudioCourse, Talk)](
    reviews: list[dict[str, Any]], watches: list[W]
) -> list[tuple[dict[str, Any], W | None]]:
    """
    Which watch of a film each of its reviews is of. The old database kept
    reviews by the film, not by the viewing. A review, the earliest first,
    is of the latest watch not after it that has no review yet (a review
    is written after watching); failing that of a watch with no date, and
    failing that of the earliest left. One with no watch left has None.
    """
    free = [watch for watch in watches if watch.rating is None and not watch.review]
    paired: list[tuple[dict[str, Any], W | None]] = []
    for review in sorted(
        reviews, key=lambda r: (old_time(r["reviewDate"]) is None, old_time(r["reviewDate"]) or timeutil.EARLIEST, r["id"])
    ):
        written = old_time(review["reviewDate"])
        dated = sorted((w for w in free if w.date_utcz is not None), key=lambda w: (w.date_utcz, w.id))
        before = [w for w in dated if written is not None and w.date_utcz is not None and w.date_utcz <= written + REVIEW_SLACK]
        undated = sorted((w for w in free if w.date_utcz is None), key=lambda w: w.id)
        chosen = before[-1] if before else undated[0] if undated else dated[0] if dated else None
        if chosen is not None:
            free.remove(chosen)
        paired.append((review, chosen))
    return paired


def _bring_film_reviews(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """
    The reviews of the films: the rating and the review of the watch each
    is of (_pair), with when it was written; one with no watch left is a
    watch of its own, with no date. And the tickets bought for a film are
    of its first watch.
    """
    session, owner = run.session, run.owner
    reviews = [(row_id, data) for row_id, data in landed(run, "TbWkWorkReview") if data["workId"] in films]
    counts.update({"reviews given to their watch": 0, "reviews made a watch of their own": 0})
    people = targets(run, "TbIdPerson")
    me = session.scalars(select(Person.id).where(Person.owner_id == owner.id, Person.is_self)).one()
    by_film: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    row_of = {}
    for row_id, old in reviews:
        if people.get(old["reviewerId"]) != me:
            raise LegacyError(f"TbWkWorkReview {old['id']}: a review by someone else, and a watch is the user's own")
        by_film[films[old["workId"]]].append(old)
        row_of[old["id"]] = row_id
    watches: dict[int, list[FilmWatch]] = collections.defaultdict(list)
    for watch in session.scalars(select(FilmWatch).where(FilmWatch.owner_id == owner.id, FilmWatch.film_id.in_(list(by_film)))):
        watches[watch.film_id].append(watch)
    given: list[tuple[int, FilmWatch]] = []
    own: list[tuple[int, FilmWatch]] = []
    for film_id, of_film in by_film.items():
        for old, watch in _pair(of_film, watches[film_id]):
            target = watch
            if target is None:
                target = FilmWatch(owner_id=owner.id, film_id=film_id, status="done")
                session.add(target)
                own.append((row_of[old["id"]], target))
            else:
                given.append((row_of[old["id"]], target))
            target.rating = old["ratingId"]
            target.review = old["review"] or ""
            target.reviewed_utcz = old_time(old["reviewDate"])
    session.flush()
    settle_many(run, LEGACY_MERGED, FilmWatch.__tablename__, [(row_id, watch.id, "") for row_id, watch in given])
    settle_many(run, LEGACY_IMPORTED, FilmWatch.__tablename__, [(row_id, watch.id, "") for row_id, watch in own])
    counts["reviews given to their watch"] = len(given)
    counts["reviews made a watch of their own"] = len(own)
    if own:
        named = dict(
            session.execute(select(Film.id, Film.name).where(Film.id.in_([watch.film_id for _row_id, watch in own]))).all()
        )
        run.notes.append(
            f"films with more reviews than viewings: {', '.join(sorted({named[watch.film_id] for _row_id, watch in own}))}"
        )


def _bring_film_tickets(run: Run, films: dict[int, int], counts: dict[str, int]) -> None:
    """
    The tickets bought for a film are of its first watch, when no watch of
    it says any: one with no date before any that has one (the viewings
    the old database has no time for are the early ones, from before it
    kept time), then the earliest.
    """
    session, owner = run.session, run.owner
    kind = _old_id_of(run, "TbWkWorkType", FILM_WORK_KIND)
    bought = dict(
        session.execute(
            select(LegacyRow.source_id, LegacyRow.data["tickets"].as_integer()).where(
                LegacyRow.owner_id == owner.id,
                LegacyRow.source_table == "TbWkWork",
                LegacyRow.data["typeId"].as_integer() == kind,
                LegacyRow.data["tickets"].as_integer().is_not(None),
            )
        ).all()
    )
    tickets = {films[work]: number for work, number in bought.items() if work in films and number is not None}
    watches: dict[int, list[FilmWatch]] = collections.defaultdict(list)
    for watch in session.scalars(select(FilmWatch).where(FilmWatch.owner_id == owner.id, FilmWatch.film_id.in_(list(tickets)))):
        watches[watch.film_id].append(watch)
    said = 0
    for film_id, number in tickets.items():
        of_film = watches[film_id]
        if not of_film or any(watch.tickets is not None for watch in of_film):
            continue
        first = min(of_film, key=lambda w: (w.date_utcz is not None, w.date_utcz or timeutil.EARLIEST, w.id))
        first.tickets = number
        said += 1
    session.flush()
    counts["watches given their tickets"] = said


def films(run: Run) -> dict[str, int]:
    """
    Stage 7 of the plan: the films. The old works that are films are films
    here by their IMDb id, with their other titles; who directed them,
    how the user knows they saw them, every viewing as a watch with its
    company, the reviews as the rating and review of the watch each is
    of, and the tickets bought. Films are shared by every account, so an
    admin brings them.
    """
    if run.owner.role != ROLE_ADMIN:
        raise LegacyError(f"{run.owner.email} is not an admin: films are shared by every account, and only an admin brings them")
    counts: dict[str, int] = {}
    brought = _bring_films(run, counts)
    _bring_film_titles(run, brought, counts)
    _bring_film_credits(run, brought, counts)
    _bring_film_evidence(run, brought, counts)
    _bring_film_watches(run, brought, counts)
    _bring_film_reviews(run, brought, counts)
    _bring_film_tickets(run, brought, counts)
    run.session.expire_all()
    return counts


# ─── stages 8 and 9: YouTube video clips, audio courses ─────────────────────

# the kinds of work that are a video clip and an audio course, and the kinds of id that are YouTube's and The Great Courses'
CLIP_WORK_KIND = "video clip"
YOUTUBE_KIND = "youtube_video_id"
COURSE_WORK_KIND = "audio course"
GREAT_COURSES_KIND = "ttc_course_id"
LECTURER_ROLE = "Lecturer"
# old audio courses that are one of ours by another name: old work id -> the name of ours (from a dry run's notes)
COURSES_BY_HAND: dict[int, str] = {}


def israel_day(when: dt.datetime | None) -> dt.date | None:
    """The day a time in UTC was in Israel, where the old database's times are from."""
    return None if when is None else when.replace(tzinfo=dt.UTC).astimezone(ISRAEL).date()


def _of_works(run: Run, table: str, works: set[int], column: str = "workId") -> list[Landed]:
    """The landed rows of an old table that are of one of works."""
    return [(row_id, data) for row_id, data in landed(run, table) if data[column] in works]


def _viewings(run: Run, works: set[int]) -> list[Landed]:
    """The landed viewings of works, each with a device and a location that are here already."""
    views = _of_works(run, "TbWkWorkView", works)
    devices, places, languages = targets(run, "TbDevice"), targets(run, "TbLocation"), _languages(run)
    for _row_id, old in views:
        if old["deviceId"] not in devices or old["locationId"] not in places:
            raise LegacyError(f"TbWkWorkView {old['id']}: its device or its location is not here yet (run --locations first)")
        if old["langId"] is not None and old["langId"] not in languages:
            raise LegacyError(f"TbWkWorkView {old['id']}: its language is not here yet (run --reference first)")
    return sorted(
        views,
        key=lambda view: (
            old_time(view[1]["endViewDate"]) is None,
            old_time(view[1]["endViewDate"]) or timeutil.EARLIEST,
            view[1]["id"],
        ),
    )


def _viewed(row: YouTubeVideo | AudioCourse | AudioBookListen | Talk, old: dict[str, Any], run: Run) -> None:
    """A viewing said of a row: its date, device, location and language where the row says none."""
    when = old_time(old["endViewDate"])
    if row.date_utcz is None and when is not None:
        row.date_utcz, row.date_timezone = when, ISRAEL.key
    if row.device_id is None:
        row.device_id = targets_cache(run, "TbDevice")[old["deviceId"]]
    if row.location_id is None:
        row.location_id = targets_cache(run, "TbLocation")[old["locationId"]]
    if row.language is None and old["langId"] is not None:
        row.language = _languages(run)[old["langId"]]


def targets_cache(run: Run, table: str) -> dict[int, int]:
    """targets(), asked once a run for each table."""
    key = f"targets {table}"
    if key not in run.cache:
        run.cache[key] = targets(run, table)
    return run.cache[key]


def _bring_viewers(
    run: Run,
    rows: dict[int, YouTubeVideo] | dict[int, AudioCourse] | dict[int, AudioBookListen] | dict[int, Read] | dict[int, Talk],
    counts: dict[str, int],
    *,
    company: Table | None = None,
) -> None:
    """
    Who watched each viewing (rows: old viewing id -> the row it is): the
    user is the row itself; another is its company, in the table company
    links them by, or, with none, a mistake.
    """
    session, me, people = run.session, _me(run), targets_cache(run, "TbIdPerson")
    viewers = _of_works(run, "TbWkWorkViewPerson", set(rows), "viewId")
    mine: list[Settled] = []
    others: list[Settled] = []
    links = []
    had: set[tuple[int, int]] = set()
    if company is not None:
        key, who = company.c[0], company.c.person_id
        found = session.execute(select(key, who).where(key.in_([row.id for row in rows.values()])))
        had = {(int(row_id), int(person)) for row_id, person in found}
    for row_id, old in viewers:
        person = people.get(old["viewerId"])
        if person is None:
            raise LegacyError(f"TbWkWorkViewPerson {old['id']}: person {old['viewerId']} is not here yet (run --people first)")
        row = rows[old["viewId"]]
        if person == me:
            mine.append((row_id, row.id, ""))
            continue
        if company is None:
            raise LegacyError(
                f"TbWkWorkViewPerson {old['id']}: someone heard it with the user, and {type(row).__tablename__} has no company"
            )
        others.append((row_id, row.id, f"person {person}"))
        if (row.id, person) not in had:
            had.add((row.id, person))
            links.append({company.c[0].name: row.id, "person_id": person})
    if company is not None:
        for start in range(0, len(links), CHUNK):
            session.execute(insert(company).values(links[start : start + CHUNK]))
    table = next(iter(rows.values())).__tablename__ if rows else ""
    settle_many(run, LEGACY_MERGED, table, mine)
    if company is not None:
        settle_many(run, LEGACY_IMPORTED, company.name, others)
        counts["companions added"] = len(others)


def _bring_reviews[W: (YouTubeVideo, AudioCourse, Talk)](
    run: Run, works: set[int], rows: dict[int, list[W]], make: Callable[[int], W], counts: dict[str, int]
) -> None:
    """
    The reviews of works (rows: old work id -> its rows, a viewing each):
    the rating and review of the row each is of (_pair), with when it was
    written. One with no row left is merged into a row that has a review
    already, which keeps its own; failing that it is a row of its own
    (make), with no date.
    """
    me, people = _me(run), targets_cache(run, "TbIdPerson")
    reviews = _of_works(run, "TbWkWorkReview", works)
    by_work: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    row_of = {}
    for row_id, old in reviews:
        if people.get(old["reviewerId"]) != me:
            raise LegacyError(f"TbWkWorkReview {old['id']}: a review by someone else, and a review here is the user's own")
        by_work[old["workId"]].append(old)
        row_of[old["id"]] = row_id
    given: list[tuple[int, W]] = []
    own: list[tuple[int, W]] = []
    for work, of_work in by_work.items():
        for old, paired in _pair(of_work, rows.get(work, [])):
            target = paired
            if target is None:
                reviewed = [row for row in rows.get(work, []) if row.rating is not None or row.review]
                if reviewed:
                    target = reviewed[0]
                    if (target.rating, target.review) != (old["ratingId"], old["review"] or ""):
                        run.notes.append(
                            f"{target.name}: keeps its review here; the old one was {old['ratingId']}, {old['review']!r}"
                        )
                    if target.reviewed_utcz is None:
                        target.reviewed_utcz = old_time(old["reviewDate"])
                    given.append((row_of[old["id"]], target))
                    continue
                target = make(work)
                rows.setdefault(work, []).append(target)
                own.append((row_of[old["id"]], target))
            else:
                given.append((row_of[old["id"]], target))
            target.rating = old["ratingId"]
            target.review = old["review"] or ""
            target.reviewed_utcz = old_time(old["reviewDate"])
    run.session.flush()
    table = next(iter(rows.values()))[0].__tablename__ if rows else ""
    settle_many(run, LEGACY_MERGED, table, [(row_id, row.id, "") for row_id, row in given])
    settle_many(run, LEGACY_IMPORTED, table, [(row_id, row.id, "") for row_id, row in own])
    counts["reviews given to their viewing"] = len(given)
    counts["reviews made a row of their own"] = len(own)


def youtube_clips(run: Run) -> dict[str, int]:
    """
    Stage 8 of the plan: the video clips that have a YouTube id. Each
    viewing is a row of youtube_videos: the one of that video here on the
    same day, or with no date, which gets what it lacks, or a new one (a
    video watched again is another row). Who watched with the user is its
    company, and the reviews are the rating and review of the viewing each
    is of. The clips with no YouTube id wait for stage 14.
    """
    session, owner = run.session, run.owner
    counts: dict[str, int] = {"videos added": 0, "videos already there": 0}
    kind = _old_id_of(run, "TbWkWorkType", CLIP_WORK_KIND)
    youtube = _old_id_of(run, "TbExternalType", YOUTUBE_KIND)
    works = {data["id"]: (row_id, data) for row_id, data in landed(run, "TbWkWork") if data["typeId"] == kind}
    externals = [
        (row_id, data) for row_id, data in _of_works(run, "TbWkWorkExternal", set(works)) if data["externalId"] == youtube
    ]
    code_of: dict[int, str] = {}
    for _row_id, data in externals:
        if data["workId"] in code_of:
            raise LegacyError(f"TbWkWorkExternal {data['id']}: a second YouTube id of clip {data['workId']}")
        code_of[data["workId"]] = data["externalCode"].strip()
    clips = set(code_of)
    have: dict[str, list[YouTubeVideo]] = collections.defaultdict(list)
    for video in session.scalars(
        select(YouTubeVideo).where(YouTubeVideo.owner_id == owner.id, YouTubeVideo.youtube_id.in_(set(code_of.values())))
    ):
        have[video.youtube_id].append(video)
    claimed: set[int] = set()
    of_view: dict[int, YouTubeVideo] = {}
    of_work: dict[int, list[YouTubeVideo]] = collections.defaultdict(list)
    added: set[int] = set()

    def video_of(work: int, when: dt.datetime | None) -> YouTubeVideo:
        """The video a viewing of work then is: one here that day (or with no date) not taken by another viewing, or a new one."""
        old = works[work][1]
        code = code_of[work]
        free = [video for video in have[code] if id(video) not in claimed]
        same = [video for video in free if when is not None and israel_day(video.date_utcz) == israel_day(when)]
        undated = [video for video in free if video.date_utcz is None]
        found = (same or undated or (free if when is None else []) or [None])[0]
        if found is None:
            found = YouTubeVideo(
                owner_id=owner.id,
                youtube_id=code,
                name=old["name"],
                duration=round(float(old["length"])) if old["length"] else None,
            )
            session.add(found)
            have[code].append(found)
            added.add(id(found))
            counts["videos added"] += 1
        else:
            if found.duration is None and old["length"]:
                found.duration = round(float(old["length"]))
            if not found.name:
                found.name = old["name"]
            counts["videos already there"] += 1
        claimed.add(id(found))
        of_work[work].append(found)
        return found

    views = _viewings(run, clips)
    for _row_id, old in views:
        video = video_of(old["workId"], old_time(old["endViewDate"]))
        _viewed(video, old, run)
        if old["remark"] and not video.remark:
            video.remark = old["remark"]
        of_view[old["id"]] = video
    for work in sorted(clips - set(of_work)):
        video_of(work, None)
        run.notes.append(f"clip {work} ({works[work][1]['name']}): never watched, so it has no date")
    session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        YouTubeVideo.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if id(of_view[old["id"]]) in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        YouTubeVideo.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if id(of_view[old["id"]]) not in added],
    )
    firsts = {work: rows[0] for work, rows in of_work.items()}
    settle_many(
        run,
        LEGACY_IMPORTED,
        YouTubeVideo.__tablename__,
        [(works[work][0], video.id, "") for work, video in firsts.items() if id(video) in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        YouTubeVideo.__tablename__,
        [(works[work][0], video.id, "") for work, video in firsts.items() if id(video) not in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        YouTubeVideo.__tablename__,
        [(row_id, firsts[data["workId"]].id, "youtube_id") for row_id, data in externals],
    )
    counts["YouTube ids merged"] = len(externals)
    counts["viewings"] = len(views)
    _bring_viewers(run, dict(of_view), counts, company=youtube_video_companions)

    def again(work: int) -> YouTubeVideo:
        first = firsts[work]
        video = YouTubeVideo(owner_id=owner.id, youtube_id=first.youtube_id, name=first.name, duration=first.duration)
        session.add(video)
        return video

    _bring_reviews(run, clips, dict(of_work), again, counts)
    session.expire_all()
    return counts


def _bring_courses(
    run: Run, counts: dict[str, int], work_kind: str = COURSE_WORK_KIND, *, video: bool = False
) -> tuple[set[int], dict[int, AudioCourse]]:
    """
    The old works that are audio courses (or of work_kind: video courses,
    marked video): each is the course here of its
    Great Courses id, or of its name (COURSES_BY_HAND, else the same name),
    which gets what it lacks, or a new one. Its id at The Great Courses is
    merged into it, and its other ids are rows of external_ids. The old
    works, and old work id -> its course, of those brought now.
    """
    session, owner = run.session, run.owner
    kind = _old_id_of(run, "TbWkWorkType", work_kind)
    great = _old_id_of(run, "TbExternalType", GREAT_COURSES_KIND)
    kinds, languages = targets(run, "TbExternalType"), _languages(run)
    works = [(row_id, data) for row_id, data in landed(run, "TbWkWork") if data["typeId"] == kind]
    externals = _of_works(run, "TbWkWorkExternal", {data["id"] for _row_id, data in works})
    great_of = {data["workId"]: int(data["externalCode"].strip()) for _row_id, data in externals if data["externalId"] == great}
    ours = list(session.scalars(select(AudioCourse).where(AudioCourse.owner_id == owner.id)))
    by_great = {course.great_courses_id: course for course in ours if course.great_courses_id}
    by_name = {names.key(course.name): course for course in ours}
    counts.update({"courses added": 0, "courses already there": 0})
    of_work: dict[int, AudioCourse] = {}
    added: set[int] = set()
    for _row_id, old in works:
        number = great_of.get(old["id"])
        hand = COURSES_BY_HAND.get(old["id"])
        if hand is not None and names.key(hand) not in by_name:
            raise LegacyError(
                f"COURSES_BY_HAND: {old['id']} ({old['name']}) is to be {hand}, and there is no course of that name"
            )
        course = (by_great.get(number) if number is not None else None) or by_name.get(names.key(hand or old["name"]))
        if old["languageId"] is not None and old["languageId"] not in languages:
            raise LegacyError(f"TbWkWork {old['id']}: its language is not here yet (run --reference first)")
        minutes = round(float(old["length"]) / 60) if old["length"] else None
        language = None if old["languageId"] is None else languages[old["languageId"]]
        if course is None:
            course = AudioCourse(owner_id=owner.id, name=old["name"], great_courses_id=number, video=video)
            session.add(course)
            added.add(old["id"])
            counts["courses added"] += 1
            close = difflib.get_close_matches(old["name"], [c.name for c in ours], n=1, cutoff=0.5)
            if close:
                run.notes.append(f"course {old['id']} ({old['name']}) is new; the closest here is {close[0]}")
        else:
            if names.key(course.name) != names.key(old["name"]):
                run.notes.append(f"course {old['id']} ({old['name']}) is {course.name} here")
            if course.video != video:
                run.notes.append(f"course {old['id']} ({old['name']}) is a {work_kind}, and {course.name} here is not marked so")
            if number is not None and course.great_courses_id not in (None, number):
                run.notes.append(
                    f"course {old['id']} ({old['name']}): Great Courses id {number} there, {course.great_courses_id} here"
                )
            counts["courses already there"] += 1
        course.great_courses_id = course.great_courses_id or number
        course.minutes = course.minutes or minutes
        course.size = course.size or old["size"]
        course.parts = course.parts or old["chapters"]
        course.language = course.language or language
        of_work[old["id"]] = course
        if number is not None:
            by_great[number] = course
    session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        AudioCourse.__tablename__,
        [(row_id, of_work[old["id"]].id, "") for row_id, old in works if old["id"] in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        AudioCourse.__tablename__,
        [(row_id, of_work[old["id"]].id, "") for row_id, old in works if old["id"] not in added],
    )
    # its ids: The Great Courses' is the course's own, the others rows of their own
    merged: list[Settled] = []
    ids: list[tuple[int, ExternalId]] = []
    for row_id, old in externals:
        course = of_work[old["workId"]]
        if old["externalId"] == great:
            merged.append((row_id, course.id, "great_courses_id"))
            continue
        if old["externalId"] not in kinds:
            raise LegacyError(f"TbWkWorkExternal {old['id']}: its kind of id is not here yet (run --reference first)")
        external = ExternalId(
            owner_id=owner.id,
            kind_id=kinds[old["externalId"]],
            code=old["externalCode"].strip(),
            audio_course_id=course.id,
        )
        session.add(external)
        ids.append((row_id, external))
    session.flush()
    settle_many(run, LEGACY_MERGED, AudioCourse.__tablename__, merged)
    settle_many(run, LEGACY_IMPORTED, ExternalId.__tablename__, [(row_id, external.id, "") for row_id, external in ids])
    counts["Great Courses ids merged"] = len(merged)
    counts["ids on other sites added"] = len(ids)
    return {old["id"] for _row_id, old in works}, of_work


def _bring_course_credits(run: Run, courses: dict[int, AudioCourse], counts: dict[str, int]) -> None:
    """Who made the courses: a person who lectured is one of its lecturers; anyone else, a credit, of the person or the organization."""
    session, owner = run.session, run.owner
    people, organizations, roles = targets(run, "TbIdPerson"), targets(run, "TbOrganization"), targets(run, "TbWkWorkContribType")
    lecturer = _old_id_of(run, "TbWkWorkContribType", LECTURER_ROLE)
    rows = _of_works(run, "TbWkWorkContrib", set(courses))
    lectured = session.execute(
        select(audio_course_lecturers.c.audio_course_id, audio_course_lecturers.c.person_id).where(
            audio_course_lecturers.c.audio_course_id.in_([c.id for c in courses.values()])
        )
    )
    had = {(int(course_id), int(person)) for course_id, person in lectured}
    links = []
    lecturers: list[Settled] = []
    made: list[tuple[int, Credit]] = []
    for row_id, old in rows:
        course = courses[old["workId"]]
        person, organization = people.get(old["personId"] or 0), organizations.get(old["organizationId"] or 0)
        if old["typeId"] not in roles or (person is None and organization is None):
            raise LegacyError(
                f"TbWkWorkContrib {old['id']}: its person, organization or role is not here yet (run the stages before)"
            )
        if old["typeId"] == lecturer and person is not None:
            if (course.id, person) not in had:
                had.add((course.id, person))
                links.append({"audio_course_id": course.id, "person_id": person})
            lecturers.append((row_id, course.id, f"person {person}"))
            continue
        credit = Credit(
            owner_id=owner.id,
            role_id=roles[old["typeId"]],
            person_id=person,
            organization_id=None if person is not None else organization,
            audio_course_id=course.id,
            checked_at=dt.datetime.fromisoformat(old["checkedDate"]) if old["checkedDate"] else None,
        )
        session.add(credit)
        made.append((row_id, credit))
    for start in range(0, len(links), CHUNK):
        session.execute(insert(audio_course_lecturers).values(links[start : start + CHUNK]))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, audio_course_lecturers.name, lecturers)
    settle_many(run, LEGACY_IMPORTED, Credit.__tablename__, [(row_id, credit.id, "") for row_id, credit in made])
    counts.update(
        {"lecturers added": len(links), "lecturers already there": len(lecturers) - len(links), "credits added": len(made)}
    )


def _bring_course_files(run: Run, courses: dict[int, AudioCourse], counts: dict[str, int]) -> None:
    """
    The files of the courses, from their old chapters: each part and path
    once, a row of media_files; the old database has most of them many
    times over, each merged into the one row.
    """
    session = run.session
    rows = _of_works(run, "TbWkWorkChapter", set(courses))
    have = {
        (file.audio_course_id, file.position, file.path): file
        for file in session.scalars(select(MediaFile).where(MediaFile.audio_course_id.in_([c.id for c in courses.values()])))
    }
    added: list[tuple[int, MediaFile]] = []
    merged: list[tuple[int, MediaFile]] = []
    for row_id, old in rows:
        key = (courses[old["workId"]].id, old["ordinal"], old["name"] or "")
        file = have.get(key)
        if file is None:
            file = MediaFile(owner_id=run.owner.id, audio_course_id=key[0], position=key[1], path=key[2])
            session.add(file)
            have[key] = file
            added.append((row_id, file))
        else:
            merged.append((row_id, file))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in added])
    settle_many(run, LEGACY_MERGED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in merged])
    counts.update({"files added": len(added), "file repeats merged": len(merged)})


def audio_courses(run: Run) -> dict[str, int]:
    """
    Stage 9 of the plan: the audio courses. Each old one is the course
    here (_bring_courses) or a new one, with its ids, who made it, its
    files; its hearing is the course's date, where and on what it was
    heard, or, when the course here was finished another day, a second row
    (a course heard twice); its review is the rating and review of the
    hearing it is of.
    """
    return _courses(run, COURSE_WORK_KIND, video=False)


def _courses(run: Run, work_kind: str, *, video: bool) -> dict[str, int]:
    """The courses of an old kind of work, audio or video, as audio_courses says."""
    session, owner = run.session, run.owner
    counts: dict[str, int] = {}
    works, courses = _bring_courses(run, counts, work_kind, video=video)
    _bring_course_credits(run, courses, counts)
    _bring_course_files(run, courses, counts)
    of_work: dict[int, list[AudioCourse]] = {work: [course] for work, course in courses.items()}
    of_view: dict[int, AudioCourse] = {}
    views = _viewings(run, works)
    again: set[int] = set()

    def hearing(work: int) -> AudioCourse:
        first = courses[work]
        second = AudioCourse(
            owner_id=owner.id,
            name=first.name,
            great_courses_id=first.great_courses_id,
            great_courses_slug=first.great_courses_slug,
            audible_asin=first.audible_asin,
            link=first.link,
            minutes=first.minutes,
            parts=first.parts,
            language=first.language,
            lecturers=list(first.lecturers),
            video=first.video,
        )
        session.add(second)
        return second

    for _row_id, old in views:
        when = old_time(old["endViewDate"])
        rows = of_work[old["workId"]]
        free = [row for row in rows if id(row) not in {id(v) for v in of_view.values()}]
        row = next((r for r in free if r.date_utcz is None or israel_day(r.date_utcz) == israel_day(when)), None)
        if row is None:
            row = hearing(old["workId"])
            rows.append(row)
            again.add(id(row))
        _viewed(row, old, run)
        of_view[old["id"]] = row
    session.flush()
    settle_many(
        run,
        LEGACY_MERGED,
        AudioCourse.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if id(of_view[old["id"]]) not in again],
    )
    settle_many(
        run,
        LEGACY_IMPORTED,
        AudioCourse.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if id(of_view[old["id"]]) in again],
    )
    counts["hearings"] = len(views)
    counts["courses heard again"] = len(again)
    _bring_viewers(run, dict(of_view), counts)
    _bring_reviews(run, works, of_work, hearing, counts)
    session.expire_all()
    return counts


BOOK_WORK_KIND = "audio book"
GOODREADS_KIND = "goodreads_book_id"
AUDIBLE_KIND = "audible_product_id"
MP3 = "mp3"
# the roles that are of a version of a book (who read it, who produced the recording); the others are of the book
VERSION_ROLES = frozenset({"Narrator", "Producer"})
# old audio books that are one of ours by another title: old work id -> the id of the audio book here (from a dry run's notes)
BOOKS_BY_HAND: dict[int, int] = {}


def book_key(title: str) -> str:
    """A title to match books by, the same whatever its punctuation and case: "Zero,The Biography" finds "Zero: The Biography"."""
    return " ".join("".join(c if c.isalnum() else " " for c in title.replace("&", " and ").casefold()).split())


def _title_parts(title: str) -> tuple[str, str]:
    """An old title as a title and a subtitle: "Euclid's Window: The Story of Geometry" or "Pale Blue Dot", ""."""
    for mark in (": ", " - "):
        if mark in title:
            name, subtitle = title.split(mark, 1)
            return name.strip(), subtitle.strip()
    return title.strip(), ""


def _match_books(run: Run, works: list[Landed], goodreads_of: dict[int, str]) -> dict[int, AudioBook | None]:
    """
    Which audio book here each old one is: BOOKS_BY_HAND, else the one of
    its Goodreads id, else the one of its title (with its subtitle, or the
    title alone); None for one that is not here. Each match is noted, for
    eyes.
    """
    books = list(run.session.scalars(select(AudioBook)))
    by_id = {book.id: book for book in books}
    by_key: dict[str, list[AudioBook]] = collections.defaultdict(list)
    for book in books:
        for key in {book_key(book.name), book_key(f"{book.name} {book.subtitle}")}:
            by_key[key].append(book)
    by_goodreads = {book.goodreads_id: book for book in books if book.goodreads_id}
    found: dict[int, AudioBook | None] = {}
    for _row_id, old in works:
        hand = BOOKS_BY_HAND.get(old["id"])
        if hand is not None:
            if hand not in by_id:
                raise LegacyError(f"BOOKS_BY_HAND: {old['id']} ({old['name']}) is to be audio book {hand}, which is not here")
            found[old["id"]] = by_id[hand]
            continue
        book = by_goodreads.get(goodreads_of.get(old["id"], ""))
        if book is None:
            keys = {book_key(old["name"]), book_key(_title_parts(old["name"])[0])}
            matches = {b.id: b for key in keys for b in by_key.get(key, [])}
            if len(matches) > 1:
                raise LegacyError(
                    f"audio book {old['id']} ({old['name']}) could be any of {sorted(matches)} here: say which in BOOKS_BY_HAND"
                )
            book = next(iter(matches.values()), None)
        if book is not None:
            run.notes.append(f"audio book {old['id']} ({old['name']}) is {book.name} here (by {book.authors or 'no one said'})")
        found[old["id"]] = book
    return found


def _bring_audio_books(run: Run, works: list[Landed], counts: dict[str, int]) -> dict[int, AudioBookVersion]:
    """
    The old audio books: each the book here (_match_books) or a new one,
    and its MP3 version, the one it has or a new one, which gets its
    length, size, parts, language and who read it where it says none.
    Old work id -> its version.
    """
    session = run.session
    work_ids = {old["id"] for _row_id, old in works}
    externals = _of_works(run, "TbWkWorkExternal", work_ids)
    goodreads = _old_id_of(run, "TbExternalType", GOODREADS_KIND)
    goodreads_of = {old["workId"]: old["externalCode"].strip() for _row_id, old in externals if old["externalId"] == goodreads}
    roles = {data["id"]: data["name"] for _row_id, data in _all_landed(run, "TbWkWorkContribType")}
    people = targets_cache(run, "TbIdPerson")
    named = {person.id: person.name for person in session.scalars(select(Person).where(Person.id.in_(set(people.values()))))}
    makers: dict[tuple[int, str], list[str]] = collections.defaultdict(list)
    for _row_id, old in _of_works(run, "TbWkWorkContrib", work_ids):
        if old["personId"] is not None and old["personId"] in people:
            makers[old["workId"], roles.get(old["typeId"], "")].append(named[people[old["personId"]]])
    languages = _languages(run)
    matched = _match_books(run, works, goodreads_of)
    counts.update({"books added": 0, "books already there": 0, "versions added": 0, "versions already there": 0})
    of_work: dict[int, AudioBookVersion] = {}
    added: set[int] = set()
    for _row_id, old in works:
        if old["languageId"] is not None and old["languageId"] not in languages:
            raise LegacyError(f"TbWkWork {old['id']}: its language is not here yet (run --reference first)")
        book = matched[old["id"]]
        if book is None:
            name, subtitle = _title_parts(old["name"])
            book = AudioBook(name=name, subtitle=subtitle, authors=", ".join(makers[old["id"], "Author"]))
            session.add(book)
            counts["books added"] += 1
        else:
            book.authors = book.authors or ", ".join(makers[old["id"], "Author"])
            counts["books already there"] += 1
        book.goodreads_id = book.goodreads_id or goodreads_of.get(old["id"], "")
        version = next((v for v in book.versions if v.kind == MP3), None)
        if version is None:
            version = AudioBookVersion(book=book, kind=MP3)
            session.add(version)
            added.add(old["id"])
            counts["versions added"] += 1
        else:
            counts["versions already there"] += 1
        version.minutes = version.minutes or (round(float(old["length"]) / 60) if old["length"] else None)
        version.size = version.size or old["size"]
        version.parts = version.parts or old["chapters"]
        version.language = version.language or (None if old["languageId"] is None else languages[old["languageId"]])
        version.narrators = version.narrators or ", ".join(makers[old["id"], "Narrator"])
        of_work[old["id"]] = version
    session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        AudioBookVersion.__tablename__,
        [(row_id, of_work[old["id"]].id, "") for row_id, old in works if old["id"] in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        AudioBookVersion.__tablename__,
        [(row_id, of_work[old["id"]].id, "") for row_id, old in works if old["id"] not in added],
    )
    _bring_book_ids(run, externals, of_work, counts)
    return of_work


def _all_landed(run: Run, table: str) -> list[Landed]:
    """Every landed row of an old table, whatever became of it, as (the id of the landed row, its data)."""
    found = run.session.execute(
        select(LegacyRow.id, LegacyRow.data)
        .where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table)
        .order_by(LegacyRow.source_id)
    )
    return [(row_id, data) for row_id, data in found]


def _bring_book_ids(run: Run, externals: list[Landed], versions: dict[int, AudioBookVersion], counts: dict[str, int]) -> None:
    """
    The ids of the audio books on other sites: a Goodreads id the book's
    own, an Audible one the ASIN of the book's Audible version where that
    is it; any other, and one that differs from the book's, a row of
    external_ids.
    """
    session, owner = run.session, run.owner
    kinds = targets(run, "TbExternalType")
    goodreads = _old_id_of(run, "TbExternalType", GOODREADS_KIND)
    audible = _old_id_of(run, "TbExternalType", AUDIBLE_KIND)
    merged: list[tuple[int, str, int, str]] = []
    ids: list[tuple[int, ExternalId]] = []
    for row_id, old in externals:
        book, code = versions[old["workId"]].book, old["externalCode"].strip()
        if old["externalId"] == goodreads and book.goodreads_id == code:
            merged.append((row_id, AudioBook.__tablename__, book.id, "goodreads_id"))
            continue
        asins = {v.asin: v for v in book.versions if v.asin}
        if old["externalId"] == audible and code in asins:
            merged.append((row_id, AudioBookVersion.__tablename__, asins[code].id, "asin"))
            continue
        if old["externalId"] not in kinds:
            raise LegacyError(f"TbWkWorkExternal {old['id']}: its kind of id is not here yet (run --reference first)")
        external = ExternalId(owner_id=owner.id, kind_id=kinds[old["externalId"]], code=code, audio_book_id=book.id)
        session.add(external)
        ids.append((row_id, external))
    session.flush()
    for table in (AudioBook.__tablename__, AudioBookVersion.__tablename__):
        settle_many(run, LEGACY_MERGED, table, [(row_id, target, key) for row_id, of, target, key in merged if of == table])
    settle_many(run, LEGACY_IMPORTED, ExternalId.__tablename__, [(row_id, external.id, "") for row_id, external in ids])
    counts["ids merged into the book"] = len(merged)
    counts["ids on other sites added"] = len(ids)


def _bring_book_credits(run: Run, versions: dict[int, AudioBookVersion], counts: dict[str, int]) -> None:
    """Who made the audio books, each a credit: of the version who read or produced it (VERSION_ROLES), of the book anyone else."""
    session, owner = run.session, run.owner
    people, organizations, roles = targets(run, "TbIdPerson"), targets(run, "TbOrganization"), targets(run, "TbWkWorkContribType")
    role_names = {data["id"]: data["name"] for _row_id, data in _all_landed(run, "TbWkWorkContribType")}
    made: list[tuple[int, Credit]] = []
    for row_id, old in _of_works(run, "TbWkWorkContrib", set(versions)):
        version = versions[old["workId"]]
        person, organization = people.get(old["personId"] or 0), organizations.get(old["organizationId"] or 0)
        if old["typeId"] not in roles or (person is None and organization is None):
            raise LegacyError(
                f"TbWkWorkContrib {old['id']}: its person, organization or role is not here yet (run the stages before)"
            )
        of_version = role_names.get(old["typeId"]) in VERSION_ROLES
        credit = Credit(
            owner_id=owner.id,
            role_id=roles[old["typeId"]],
            person_id=person,
            organization_id=None if person is not None else organization,
            audio_book_id=None if of_version else version.book_id,
            audio_book_version_id=version.id if of_version else None,
            checked_at=dt.datetime.fromisoformat(old["checkedDate"]) if old["checkedDate"] else None,
        )
        session.add(credit)
        made.append((row_id, credit))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Credit.__tablename__, [(row_id, credit.id, "") for row_id, credit in made])
    counts["credits added"] = len(made)


def _bring_book_files(run: Run, versions: dict[int, AudioBookVersion], counts: dict[str, int]) -> None:
    """The files of the versions, from their old chapters: each part and path once, its repeats merged into it."""
    session = run.session
    have = {
        (file.audio_book_version_id, file.position, file.path): file
        for file in session.scalars(
            select(MediaFile).where(MediaFile.audio_book_version_id.in_([v.id for v in versions.values()]))
        )
    }
    added: list[tuple[int, MediaFile]] = []
    merged: list[tuple[int, MediaFile]] = []
    for row_id, old in _of_works(run, "TbWkWorkChapter", set(versions)):
        key = (versions[old["workId"]].id, old["ordinal"], old["name"] or "")
        file = have.get(key)
        if file is None:
            file = MediaFile(owner_id=run.owner.id, audio_book_version_id=key[0], position=key[1], path=key[2])
            session.add(file)
            have[key] = file
            added.append((row_id, file))
        else:
            merged.append((row_id, file))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in added])
    settle_many(run, LEGACY_MERGED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in merged])
    counts.update({"files added": len(added), "file repeats merged": len(merged)})


def _bring_book_listens(run: Run, versions: dict[int, AudioBookVersion], counts: dict[str, int]) -> dict[int, AudioBookListen]:
    """
    The hearings of the audio books: each the user's listen of the version,
    the one they have that day (or with no day), which gets what it lacks,
    or a new one, finished then, with when it was started. A version is
    listened to once: one heard on another day than the listen here stops
    the stage. Old viewing id -> its listen.
    """
    session, owner = run.session, run.owner
    mine = {
        listen.version_id: listen
        for listen in session.scalars(
            select(AudioBookListen).where(
                AudioBookListen.owner_id == owner.id, AudioBookListen.version_id.in_([v.id for v in versions.values()])
            )
        )
    }
    views = _viewings(run, set(versions))
    of_view: dict[int, AudioBookListen] = {}
    added: set[int] = set()
    for _row_id, old in views:
        version = versions[old["workId"]]
        when = old_time(old["endViewDate"])
        listen = mine.get(version.id)
        if listen is None:
            listen = AudioBookListen(owner_id=owner.id, version=version, finished=when is not None)
            session.add(listen)
            mine[version.id] = listen
            added.add(old["id"])
        elif listen.date_utcz is not None and israel_day(listen.date_utcz) != israel_day(when):
            raise LegacyError(
                f"TbWkWorkView {old['id']}: {version.book.name} (MP3) was heard here on another day, and a version is heard once"
            )
        _viewed(listen, old, run)
        listen.started_utcz = listen.started_utcz or old_time(old["startViewDate"])
        listen.remark = listen.remark or old["remark"] or ""
        of_view[old["id"]] = listen
        _heard(session, owner.id, version.book)
    session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        AudioBookListen.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if old["id"] in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        AudioBookListen.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if old["id"] not in added],
    )
    counts.update({"listens added": len(added), "listens already there": len(views) - len(added)})
    return of_view


def _heard(session: Session, owner_id: int, book: AudioBook) -> AudioBookHeard:
    """owner's AudioBookHeard of book: the one they have, or a new one (a version heard is of a book heard)."""
    found = next((row for row in book.heard if row.owner_id == owner_id), None)
    if found is None:
        found = AudioBookHeard(owner_id=owner_id, book=book)
        session.add(found)
    return found


def _bring_book_reviews(run: Run, versions: dict[int, AudioBookVersion], counts: dict[str, int]) -> None:
    """
    The reviews of the audio books: the rating and review of the user's
    book (AudioBookHeard), with when it was written, where it has none;
    one that has its own keeps it, and the old one is noted.
    """
    session, owner = run.session, run.owner
    me, people = _me(run), targets_cache(run, "TbIdPerson")
    given: list[tuple[int, AudioBookHeard]] = []
    for row_id, old in _of_works(run, "TbWkWorkReview", set(versions)):
        if people.get(old["reviewerId"]) != me:
            raise LegacyError(f"TbWkWorkReview {old['id']}: a review by someone else, and a review here is the user's own")
        book = versions[old["workId"]].book
        heard = _heard(session, owner.id, book)
        if heard.rating is None and not heard.review:
            heard.rating, heard.review = old["ratingId"], old["review"] or ""
            heard.reviewed_utcz = old_time(old["reviewDate"])
        else:
            if (heard.rating, heard.review) != (old["ratingId"], old["review"] or ""):
                run.notes.append(f"{book.name}: keeps its review here; the old one was {old['ratingId']}, {old['review']!r}")
            heard.reviewed_utcz = heard.reviewed_utcz or old_time(old["reviewDate"])
        given.append((row_id, heard))
    session.flush()
    settle_many(run, LEGACY_MERGED, AudioBookHeard.__tablename__, [(row_id, heard.id, "") for row_id, heard in given])
    counts["reviews"] = len(given)


def audio_books(run: Run) -> dict[str, int]:
    """
    Stage 10 of the plan: the audio books. Each old one is the book here
    (_match_books) or a new one, shared, with an MP3 version of it, its
    ids, who made it (credits) and its files; its hearing is the user's
    listen of that version and its review what they think of the book. The
    other audio (lectures, shows, an essay) waits for stage 14.
    """
    if run.owner.role != ROLE_ADMIN:
        raise LegacyError(
            f"{run.owner.email} is not an admin: audio books are shared by every account, and only an admin brings them"
        )
    counts: dict[str, int] = {}
    kind = _old_id_of(run, "TbWkWorkType", BOOK_WORK_KIND)
    works = [(row_id, data) for row_id, data in landed(run, "TbWkWork") if data["typeId"] == kind]
    versions = _bring_audio_books(run, works, counts)
    _bring_book_credits(run, versions, counts)
    _bring_book_files(run, versions, counts)
    listens = _bring_book_listens(run, versions, counts)
    _bring_viewers(run, listens, counts)
    _bring_book_reviews(run, versions, counts)
    run.session.expire_all()
    return counts


# the old kinds of work that are works of the library -> the library's kind
LIBRARY_KINDS = {"text book": "book", "text article": "article"}
ISBN_KIND = "ISBN_id"
URL_KIND = "url"
SIMANIA_PAGE = "simania.co.il/bookdetails.php?item_id="
BOOK_AUTHOR = "Book Author"
# old books and articles that are one of the library's by another title: old work id -> the id of the work here
WORKS_BY_HAND: dict[int, int] = {}


def _match_works(run: Run, works: list[Landed], kinds: dict[int, str]) -> dict[int, UserWork | None]:
    """
    Which entry of the user's library each old book or article is:
    WORKS_BY_HAND, else the one of its kind whose title (any of its titles)
    is its title; None for one that is not here. Each match is noted.
    """
    session, owner = run.session, run.owner
    entries = list(
        session.scalars(
            select(UserWork).join(Work).where(UserWork.owner_id == owner.id, Work.kind.in_(set(LIBRARY_KINDS.values())))
        )
    )
    by_work = {entry.work_id: entry for entry in entries}
    by_key: dict[tuple[str, str], list[UserWork]] = collections.defaultdict(list)
    for entry in entries:
        for title in {entry.work.title, *(t.title for t in entry.work.titles)}:
            # by the whole title, and by the title before its subtitle ("The Blank Slate: The Modern Denial ...")
            for key in {book_key(title), book_key(_title_parts(title)[0])}:
                if entry not in by_key[entry.work.kind, key]:
                    by_key[entry.work.kind, key].append(entry)
    every = sorted({title for (_kind, _key), listed in by_key.items() for e in listed for title in [e.work.title]})
    found: dict[int, UserWork | None] = {}
    for _row_id, old in works:
        hand = WORKS_BY_HAND.get(old["id"])
        if hand is not None:
            if hand not in by_work:
                raise LegacyError(f"WORKS_BY_HAND: {old['id']} ({old['name']}) is to be work {hand}, which is not in the library")
            found[old["id"]] = by_work[hand]
            continue
        matches = {e.work_id: e for e in by_key.get((kinds[old["id"]], book_key(old["name"])), [])}
        if len(matches) > 1:
            raise LegacyError(f"{old['id']} ({old['name']}) could be any of works {sorted(matches)}: say which in WORKS_BY_HAND")
        entry = next(iter(matches.values()), None)
        if entry is not None:
            run.notes.append(f"{kinds[old['id']]} {old['id']} ({old['name']}) is {entry.work.title} here")
        else:
            close = difflib.get_close_matches(old["name"], every, n=1, cutoff=0.5)
            if close:
                run.notes.append(f"{kinds[old['id']]} {old['id']} ({old['name']}) is new; the closest here is {close[0]}")
        found[old["id"]] = entry
    return found


def _bring_library_works(run: Run, works: list[Landed], kinds: dict[int, str], counts: dict[str, int]) -> dict[int, UserWork]:
    """
    The old books and articles: each the entry of the user's library here
    (_match_works), which gets what it lacks, or a new work and entry, its
    title in the language its letters are, its original language the old
    work's. Old work id -> its entry.
    """
    session, owner = run.session, run.owner
    languages_here, old_languages = languages.known(session), _languages(run)
    people = targets_cache(run, "TbIdPerson")
    named = {person.id: person.name for person in session.scalars(select(Person).where(Person.id.in_(set(people.values()))))}
    authors: dict[int, list[str]] = collections.defaultdict(list)
    for _row_id, old in _of_works(run, "TbWkWorkContrib", set(kinds)):
        if old["personId"] in people:
            authors[old["workId"]].append(named[people[old["personId"]]])
    matched = _match_works(run, works, kinds)
    counts.update({"works added": 0, "works already there": 0})
    of_work: dict[int, UserWork] = {}
    added: set[int] = set()
    for _row_id, old in works:
        if old["languageId"] is not None and old["languageId"] not in old_languages:
            raise LegacyError(f"TbWkWork {old['id']}: its language is not here yet (run --reference first)")
        original = None if old["languageId"] is None else old_languages[old["languageId"]]
        entry = matched[old["id"]]
        if entry is None:
            title = " ".join(old["name"].split())
            work = Work(
                owner_id=owner.id,
                kind=kinds[old["id"]],
                title=title,
                creator=", ".join(authors[old["id"]]),
                title_language=languages.language_of(languages_here, title) or DEFAULT_LANGUAGE,
                original_language=original,
            )
            entry = UserWork(owner_id=owner.id, work=work, notes="")
            session.add_all([work, entry])
            added.add(old["id"])
            counts["works added"] += 1
        else:
            entry.work.original_language = entry.work.original_language or original
            entry.work.creator = entry.work.creator or ", ".join(authors[old["id"]])
            counts["works already there"] += 1
        of_work[old["id"]] = entry
    session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        Work.__tablename__,
        [(row_id, of_work[old["id"]].work_id, "") for row_id, old in works if old["id"] in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        Work.__tablename__,
        [(row_id, of_work[old["id"]].work_id, "") for row_id, old in works if old["id"] not in added],
    )
    return of_work


def _bring_library_authors(run: Run, entries: dict[int, UserWork], counts: dict[str, int]) -> None:
    """
    Who wrote the books and articles: each an author of the entry, one of
    the user's people, a Book Author when the user keeps that profession.
    An entry that has authors keeps them; an old author not among them is
    noted.
    """
    session, owner = run.session, run.owner
    people = targets(run, "TbIdPerson")
    roles = targets(run, "TbWkWorkContribType")
    book_author = session.scalars(
        select(PersonType).where(PersonType.owner_id == owner.id, PersonType.name == BOOK_AUTHOR)
    ).first()
    had = {id(entry): bool(entry.authors) for entry in entries.values()}
    added: list[Settled] = []
    merged: list[Settled] = []
    for row_id, old in _of_works(run, "TbWkWorkContrib", set(entries)):
        entry, person_id = entries[old["workId"]], people.get(old["personId"] or 0)
        if person_id is None or old["typeId"] not in roles:
            raise LegacyError(f"TbWkWorkContrib {old['id']}: its person or role is not here yet (run the stages before)")
        person = session.get_one(Person, person_id)
        if person in entry.authors:
            merged.append((row_id, entry.work_id, f"person {person_id}"))
            continue
        if had[id(entry)]:
            run.notes.append(f"{entry.work.title}: keeps its authors here; the old one was {person.name}")
            merged.append((row_id, entry.work_id, f"person {person_id}"))
            continue
        entry.authors.append(person)
        if book_author is not None and book_author not in person.types:
            person.types.append(book_author)
        added.append((row_id, entry.work_id, f"person {person_id}"))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, library_entry_authors.name, added)
    settle_many(run, LEGACY_MERGED, library_entry_authors.name, merged)
    counts.update({"authors added": len(added), "authors already there": len(merged)})


def _bring_library_ids(run: Run, entries: dict[int, UserWork], counts: dict[str, int]) -> None:
    """
    The ids of the books and articles on other sites: an ISBN the work's
    own, an address the page of an article, Simania's page a book's id
    there, where the work has none or the same; any other a row of
    external_ids.
    """
    session, owner = run.session, run.owner
    kinds = targets(run, "TbExternalType")
    isbn, url = _old_id_of(run, "TbExternalType", ISBN_KIND), _old_id_of(run, "TbExternalType", URL_KIND)
    merged: list[Settled] = []
    ids: list[tuple[int, ExternalId]] = []
    for row_id, old in _of_works(run, "TbWkWorkExternal", set(entries)):
        work, code = entries[old["workId"]].work, old["externalCode"].strip()
        own: tuple[str, str] | None = None
        if old["externalId"] == isbn:
            own = ("isbn", code.replace("-", ""))
        elif old["externalId"] == url and work.kind == "article":
            own = ("url", code)
        elif old["externalId"] == url and SIMANIA_PAGE in code:
            own = ("simania_id", code.split(SIMANIA_PAGE, 1)[1])
        if own is not None and getattr(work, own[0]) in ("", own[1]):
            setattr(work, own[0], own[1])
            merged.append((row_id, work.id, own[0]))
            continue
        if old["externalId"] not in kinds:
            raise LegacyError(f"TbWkWorkExternal {old['id']}: its kind of id is not here yet (run --reference first)")
        external = ExternalId(owner_id=owner.id, kind_id=kinds[old["externalId"]], code=code, library_work_id=work.id)
        session.add(external)
        ids.append((row_id, external))
    session.flush()
    settle_many(run, LEGACY_MERGED, Work.__tablename__, merged)
    settle_many(run, LEGACY_IMPORTED, ExternalId.__tablename__, [(row_id, external.id, "") for row_id, external in ids])
    counts.update({"ids merged into the work": len(merged), "ids on other sites added": len(ids)})


def _bring_readings(run: Run, entries: dict[int, UserWork], counts: dict[str, int]) -> dict[int, Read]:
    """
    The viewings of the books and articles: each a reading of the entry,
    the one it has that day, or a finished one with no day, which gets what
    it lacks; or a new one, done, on the day it ended in Israel, in its
    language, where and on what it was read. Old viewing id -> its reading.
    """
    views = _viewings(run, set(entries))
    languages_old = _languages(run)
    of_view: dict[int, Read] = {}
    added: set[int] = set()
    for _row_id, old in views:
        entry = entries[old["workId"]]
        day = israel_day(old_time(old["endViewDate"]))
        free = [read for read in entry.reads if id(read) not in {id(r) for r in of_view.values()}]
        read = next((r for r in free if day is not None and r.read_on == day), None) or next(
            (r for r in free if r.read_on is None and r.status == "done"), None
        )
        if read is None:
            read = Read(status="done", review="")
            entry.reads.append(read)
            added.add(old["id"])
        read.read_on = read.read_on or day
        read.started_on = read.started_on or israel_day(old_time(old["startViewDate"]))
        if read.language is None and old["langId"] is not None:
            read.language = languages_old[old["langId"]]
        read.device_id = read.device_id or targets_cache(run, "TbDevice")[old["deviceId"]]
        read.location_id = read.location_id or targets_cache(run, "TbLocation")[old["locationId"]]
        if old["remark"]:
            run.notes.append(f"{entry.work.title}: the remark {old['remark']!r} of its reading is in its landed row")
        of_view[old["id"]] = read
    run.session.flush()
    settle_many(
        run,
        LEGACY_IMPORTED,
        Read.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if old["id"] in added],
    )
    settle_many(
        run,
        LEGACY_MERGED,
        Read.__tablename__,
        [(row_id, of_view[old["id"]].id, "") for row_id, old in views if old["id"] not in added],
    )
    counts.update({"readings added": len(added), "readings already there": len(views) - len(added)})
    return of_view


def _bring_reading_reviews(run: Run, entries: dict[int, UserWork], counts: dict[str, int]) -> None:
    """
    The reviews of the books and articles: the rating and review of the
    reading each was written after (the latest not after it, else the
    first), where it has none; one that has its own keeps it, and the old
    one is noted.
    """
    me, people = _me(run), targets_cache(run, "TbIdPerson")
    given: list[Settled] = []
    for row_id, old in _of_works(run, "TbWkWorkReview", set(entries)):
        if people.get(old["reviewerId"]) != me:
            raise LegacyError(f"TbWkWorkReview {old['id']}: a review by someone else, and a review here is the user's own")
        entry = entries[old["workId"]]
        written = israel_day(old_time(old["reviewDate"]))
        before = sorted(
            (r for r in entry.reads if r.read_on is not None and written is not None and r.read_on <= written),
            key=lambda r: r.read_on or dt.date.min,
        )
        read = before[-1] if before else entry.reads[0] if entry.reads else None
        if read is None:
            raise LegacyError(f"TbWkWorkReview {old['id']}: {entry.work.title} has no reading for its review")
        if read.rating is None and not read.review:
            read.rating, read.review = old["ratingId"], old["review"] or ""
        elif (read.rating, read.review) != (old["ratingId"], old["review"] or ""):
            run.notes.append(f"{entry.work.title}: keeps its review here; the old one was {old['ratingId']}, {old['review']!r}")
        given.append((row_id, read.id, ""))
    run.session.flush()
    settle_many(run, LEGACY_MERGED, Read.__tablename__, given)
    counts["reviews"] = len(given)


def activity_log(run: Run) -> dict[str, int]:
    """
    Stage 12 of the plan: the activity log. Each old activity is the user's
    activity of its name, or a new one; each thing done a row of the log,
    the user's own, when it ended (none where the old log says no time),
    where, and its remark.
    """
    session, owner = run.session, run.owner
    counts = {"activities added": 0, "activities already there": 0}
    have = {
        names.key(activity.name): activity for activity in session.scalars(select(Activity).where(Activity.owner_id == owner.id))
    }
    olds = landed(run, "TbTdActivity")
    added: list[tuple[int, Activity]] = []
    merged: list[tuple[int, Activity]] = []
    for row_id, old in olds:
        activity = have.get(names.key(old["name"]))
        if activity is None:
            activity = Activity(owner_id=owner.id, name=" ".join(old["name"].split()), remark=old["remark"] or "")
            session.add(activity)
            have[names.key(old["name"])] = activity
            added.append((row_id, activity))
        else:
            activity.remark = activity.remark or old["remark"] or ""
            merged.append((row_id, activity))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Activity.__tablename__, [(row_id, a.id, "") for row_id, a in added])
    settle_many(run, LEGACY_MERGED, Activity.__tablename__, [(row_id, a.id, "") for row_id, a in merged])
    counts.update({"activities added": len(added), "activities already there": len(merged)})
    activities = targets(run, "TbTdActivity")
    me, people, places = _me(run), targets(run, "TbIdPerson"), targets(run, "TbLocation")
    done: list[tuple[int, ActivityDone]] = []
    for row_id, old in landed(run, "TbTdDone"):
        if people.get(old["personId"]) != me:
            raise LegacyError(f"TbTdDone {old['id']}: done by someone else, and the activity log is the user's own")
        if old["activityId"] not in activities or old["locationId"] not in places:
            raise LegacyError(f"TbTdDone {old['id']}: its activity or its location is not here yet (run --locations first)")
        when = old_time(old["end"])
        remark = old["remark"] or ""
        if old_time(old["start"]) is not None:
            remark = f"{remark} (started {old['start']})".strip()
        row = ActivityDone(
            owner_id=owner.id,
            activity_id=activities[old["activityId"]],
            location_id=places[old["locationId"]],
            date_utcz=when,
            date_timezone=ISRAEL.key if when is not None else "",
            remark=remark,
        )
        session.add(row)
        done.append((row_id, row))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, ActivityDone.__tablename__, [(row_id, row.id, "") for row_id, row in done])
    counts["things done added"] = len(done)
    counts["of no time"] = sum(1 for _row_id, row in done if row.date_utcz is None)
    session.expire_all()
    return counts


# ─── stage 14: the works left for the end ────────────────────────────────────

VIDEO_COURSE_WORK_KIND = "video course"
# the old kinds of work that are talks -> the kind of talk here
TALK_WORK_KINDS = {"video clip": "video", "audio lecture": "lecture", "audio show": "show", "audio essay": "essay"}


def last_works(run: Run) -> dict[str, int]:
    """
    Stage 14 of the plan: the works left for the end. The video courses
    are audio courses marked video, brought as the audio courses were
    (stage 9); the talks (TED and conference talks, lectures, shows and an
    essay heard) are rows of talks.
    """
    counts = {f"video {key}": value for key, value in _courses(run, VIDEO_COURSE_WORK_KIND, video=True).items()}
    counts.update(_talks(run))
    counts["tag groups kept"] = _keep_tag_groups(run)
    run.session.expire_all()
    return counts


# the tables of the old database's tags: the groups, and what would make a group mean something
TAG_GROUPS = "TbTgTagGrp"
TAG_TABLES = ("TbTgTag", "TbTgTagGrpMembers", "TbTgTagRelation")


def _keep_tag_groups(run: Run) -> int:
    """
    The old tag groups, kept as they landed for good: the old database has
    no tag, no member of a group and no relation of tags, so a group names
    nothing, and the works that point to one keep that in their landed
    rows. A group with tags to it would need a table of ours, and stops the
    run.
    """
    groups = waiting(run, TAG_GROUPS)
    if not groups:
        return 0
    recorded = dict(
        run.session.execute(
            select(LegacyTable.name, LegacyTable.rows).where(
                LegacyTable.owner_id == run.owner.id, LegacyTable.name.in_(TAG_TABLES)
            )
        ).all()
    )
    full = [table for table in TAG_TABLES if recorded.get(table) != 0]
    if full:
        raise LegacyError(
            f"{TAG_GROUPS}: the tag groups are not empty ({', '.join(full)} has rows, or is not recorded): they need a table of ours"
        )
    for row in groups:
        settle(row, LEGACY_KEPT)
    run.session.flush()
    return len(groups)


def _talks(run: Run) -> dict[str, int]:
    """
    The talks: each old work a talk, with its length, size, parts and
    language, who made it (credits), its ids on other sites and its files.
    Its first viewing is the talk's date, where and on what; another is a
    talk of its own, the same talk again. Its reviews are the rating and
    review of the viewing each is of.
    """
    session, owner = run.session, run.owner
    counts: dict[str, int] = {}
    kinds = {
        data["id"]: TALK_WORK_KINDS[data["name"]]
        for _row_id, data in _all_landed(run, "TbWkWorkType")
        if data["name"] in TALK_WORK_KINDS
    }
    languages = _languages(run)
    works = [(row_id, old) for row_id, old in landed(run, "TbWkWork") if old["typeId"] in kinds]
    talks: dict[int, Talk] = {}
    for _row_id, old in works:
        if old["languageId"] is not None and old["languageId"] not in languages:
            raise LegacyError(f"TbWkWork {old['id']}: its language is not here yet (run --reference first)")
        talk = Talk(
            owner_id=owner.id,
            kind=kinds[old["typeId"]],
            name=" ".join(old["name"].split()),
            minutes=round(float(old["length"]) / 60) or None if old["length"] else None,
            size=old["size"],
            parts=old["chapters"],
            language=None if old["languageId"] is None else languages[old["languageId"]],
        )
        session.add(talk)
        talks[old["id"]] = talk
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Talk.__tablename__, [(row_id, talks[old["id"]].id, "") for row_id, old in works])
    counts["talks added"] = len(works)
    _bring_talk_credits(run, talks, counts)
    _bring_talk_ids(run, talks, counts)
    _bring_talk_files(run, talks, counts)
    of_work: dict[int, list[Talk]] = {work: [talk] for work, talk in talks.items()}

    def again(work: int) -> Talk:
        """The talk of an old work watched again: a row of its own, with its credits and ids."""
        first = talks[work]
        copy = Talk(
            owner_id=owner.id,
            kind=first.kind,
            name=first.name,
            minutes=first.minutes,
            size=first.size,
            parts=first.parts,
            language=first.language,
            credits=[
                Credit(
                    owner_id=owner.id,
                    role_id=c.role_id,
                    person_id=c.person_id,
                    organization_id=c.organization_id,
                    checked_at=c.checked_at,
                )
                for c in first.credits
            ],
            external_ids=[ExternalId(owner_id=owner.id, kind_id=e.kind_id, code=e.code) for e in first.external_ids],
        )
        session.add(copy)
        return copy

    views = _viewings(run, set(talks))
    of_view: dict[int, Talk] = {}
    merged: list[tuple[int, int]] = []
    seen: list[tuple[int, int]] = []
    for row_id, old in views:
        work = old["workId"]
        used = {id(row) for row in of_view.values()}
        row = next((r for r in of_work[work] if id(r) not in used), None)
        if row is None:
            row = again(work)
            of_work[work].append(row)
            seen.append((row_id, old["id"]))
        else:
            merged.append((row_id, old["id"]))
        _viewed(row, old, run)
        of_view[old["id"]] = row
    session.flush()
    settle_many(run, LEGACY_MERGED, Talk.__tablename__, [(row_id, of_view[view].id, "") for row_id, view in merged])
    settle_many(run, LEGACY_IMPORTED, Talk.__tablename__, [(row_id, of_view[view].id, "") for row_id, view in seen])
    counts["viewings"] = len(views)
    counts["talks watched again"] = len(seen)
    _bring_viewers(run, dict(of_view), counts)
    _bring_reviews(run, set(talks), of_work, again, counts)
    return counts


def _bring_talk_credits(run: Run, talks: dict[int, Talk], counts: dict[str, int]) -> None:
    """Who made the talks: each old credit a credit of the talk, of the person or else the organization, in its role."""
    session, owner = run.session, run.owner
    people, organizations, roles = targets(run, "TbIdPerson"), targets(run, "TbOrganization"), targets(run, "TbWkWorkContribType")
    made: list[tuple[int, Credit]] = []
    for row_id, old in _of_works(run, "TbWkWorkContrib", set(talks)):
        person, organization = people.get(old["personId"] or 0), organizations.get(old["organizationId"] or 0)
        if old["typeId"] not in roles or (person is None and organization is None):
            raise LegacyError(
                f"TbWkWorkContrib {old['id']}: its person, organization or role is not here yet (run the stages before)"
            )
        credit = Credit(
            owner_id=owner.id,
            role_id=roles[old["typeId"]],
            person_id=person,
            organization_id=None if person is not None else organization,
            talk=talks[old["workId"]],
            checked_at=dt.datetime.fromisoformat(old["checkedDate"]) if old["checkedDate"] else None,
        )
        session.add(credit)
        made.append((row_id, credit))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, Credit.__tablename__, [(row_id, credit.id, "") for row_id, credit in made])
    counts["talk credits added"] = len(made)


def _bring_talk_ids(run: Run, talks: dict[int, Talk], counts: dict[str, int]) -> None:
    """The ids the talks have on other sites (TED, the address of a video or a download): each a row of external_ids."""
    session, owner = run.session, run.owner
    kinds = targets(run, "TbExternalType")
    ids: list[tuple[int, ExternalId]] = []
    for row_id, old in _of_works(run, "TbWkWorkExternal", set(talks)):
        if old["externalId"] not in kinds:
            raise LegacyError(f"TbWkWorkExternal {old['id']}: its kind of id is not here yet (run --reference first)")
        external = ExternalId(owner_id=owner.id, kind_id=kinds[old["externalId"]], code=old["externalCode"].strip())
        talks[old["workId"]].external_ids.append(external)
        ids.append((row_id, external))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, ExternalId.__tablename__, [(row_id, external.id, "") for row_id, external in ids])
    counts["talk ids added"] = len(ids)


def _bring_talk_files(run: Run, talks: dict[int, Talk], counts: dict[str, int]) -> None:
    """The files of the talks, from their old chapters: each part and path once, a row of media_files; a repeat is merged into it."""
    session = run.session
    have: dict[tuple[int, int, str], MediaFile] = {}
    added: list[tuple[int, MediaFile]] = []
    merged: list[tuple[int, MediaFile]] = []
    for row_id, old in _of_works(run, "TbWkWorkChapter", set(talks)):
        talk = talks[old["workId"]]
        key = (old["workId"], old["ordinal"], old["name"] or "")
        file = have.get(key)
        if file is None:
            file = MediaFile(owner_id=run.owner.id, position=key[1], path=key[2])
            talk.files.append(file)
            have[key] = file
            added.append((row_id, file))
        else:
            merged.append((row_id, file))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in added])
    settle_many(run, LEGACY_MERGED, MediaFile.__tablename__, [(row_id, file.id, "") for row_id, file in merged])
    counts.update({"talk files added": len(added), "talk file repeats merged": len(merged)})


def _bring_keyed[T](
    run: Run, table: str, model: type[T], key: Callable[[Any], tuple[Any, ...]] | None, make: Callable[[dict[str, Any]], T]
) -> tuple[int, int]:
    """
    The rows of an old table, each the user's row of the same key here or a
    new one made of it (each a new one, with no key): how many were added,
    and how many were here already.
    """
    session, owner = run.session, run.owner
    table_of: Any = model
    have = (
        {} if key is None else {key(row): row for row in session.scalars(select(table_of).where(table_of.owner_id == owner.id))}
    )
    added: list[tuple[int, Any]] = []
    merged: list[tuple[int, Any]] = []
    for row_id, old in landed(run, table):
        new = make(old)
        found = None if key is None else have.get(key(new))
        if found is None:
            session.add(new)
            if key is not None:
                have[key(new)] = new
            added.append((row_id, new))
        else:
            merged.append((row_id, found))
    session.flush()
    settle_many(run, LEGACY_IMPORTED, table_of.__tablename__, [(row_id, row.id, "") for row_id, row in added])
    settle_many(run, LEGACY_MERGED, table_of.__tablename__, [(row_id, row.id, "") for row_id, row in merged])
    return len(added), len(merged)


def smaller_sets(run: Run) -> dict[str, int]:
    """
    Stage 13 of the plan: the smaller sets. The music the user played (a
    row each, when, what its tags say and its file), the courses they teach
    (each the one of its category and name here, or a new one), the graph
    and its points, the named colors, the calendars (each by its name) and
    the backups (each by when it was made).
    """
    owner = run.owner
    counts: dict[str, int] = {}

    def play(old: dict[str, Any]) -> MusicPlay:
        when = old_time(old["date"])
        return MusicPlay(
            owner_id=owner.id,
            **{tag: (old[tag] or "").strip() for tag in ("title", "track", "artist", "album", "year", "genre", "comment")},
            path=old["filename"] or "",
            date_utcz=when,
            date_timezone=ISRAEL.key if when is not None else "",
        )

    # a play is never one here already: each time is its own
    counts["music plays added"], _ = _bring_keyed(run, "TbMsHearing", MusicPlay, None, play)
    counts["courses taught added"], counts["courses taught already there"] = _bring_keyed(
        run,
        "TbBsCourses",
        TaughtCourse,
        lambda c: (names.key(c.category), names.key(c.name)),
        lambda old: TaughtCourse(owner_id=owner.id, category=old["category"].strip(), name=old["name"].strip()),
    )
    counts["graphs added"], counts["graphs already there"] = _bring_keyed(
        run,
        "TbGraph",
        Graph,
        lambda g: (g.name,),
        lambda old: Graph(owner_id=owner.id, name=old["name"], description=old["description"] or "", remark=old["remark"] or ""),
    )
    counts["graph points added"] = _bring_graph_points(run)
    counts["colors added"], counts["colors already there"] = _bring_keyed(
        run,
        "TbRsColor",
        Color,
        lambda c: (c.name,),
        lambda old: Color(
            owner_id=owner.id,
            name=old["name"],
            red=old["red"],
            green=old["green"],
            blue=old["blue"],
            added_utcz=old_time(old["added"]),
        ),
    )
    counts["calendars added"], counts["calendars already there"] = _bring_keyed(
        run,
        "TbClCalendar",
        Calendar,
        lambda c: (names.key(c.name),),
        lambda old: Calendar(owner_id=owner.id, name=old["name"].strip()),
    )

    def backup(old: dict[str, Any]) -> Backup:
        when = old_time(old["backupDate"])
        if when is None:
            raise LegacyError(f"TbBackup {old['id']}: a backup that says no time")
        return Backup(owner_id=owner.id, at_utcz=when)

    counts["backups added"], counts["backups already there"] = _bring_keyed(
        run, "TbBackup", Backup, lambda b: (b.at_utcz,), backup
    )
    run.session.expire_all()
    return counts


def _bring_graph_points(run: Run) -> int:
    """Each sample of an old graph a point of the graph it became: when, its value and its tag."""
    graphs = targets(run, "TbGraph")
    points: list[tuple[int, GraphPoint]] = []
    for row_id, old in landed(run, "TbGraphData"):
        if old["graphId"] not in graphs:
            raise LegacyError(f"TbGraphData {old['id']}: its graph {old['graphId']} is not here")
        when = old_time(old["dt"])
        if when is None:
            raise LegacyError(f"TbGraphData {old['id']}: a point that says no time")
        point = GraphPoint(graph_id=graphs[old["graphId"]], at_utcz=when, value=old["value"], tag=old["tag"] or "")
        run.session.add(point)
        points.append((row_id, point))
    run.session.flush()
    settle_many(run, LEGACY_IMPORTED, GraphPoint.__tablename__, [(row_id, point.id, "") for row_id, point in points])
    return len(points)


def books_and_articles(run: Run) -> dict[str, int]:
    """
    Stage 11 of the plan: the books and articles read. Each is the entry of
    the user's library here (_match_works) or a new one, of the kind book
    or article, with its authors, its ids, a reading for each viewing (with
    where and on what it was read) and its review on the reading it is of.
    """
    counts: dict[str, int] = {}
    types = {
        data["id"]: LIBRARY_KINDS[data["name"]]
        for _row_id, data in _all_landed(run, "TbWkWorkType")
        if data["name"] in LIBRARY_KINDS
    }
    works = [(row_id, data) for row_id, data in landed(run, "TbWkWork") if data["typeId"] in types]
    kinds = {data["id"]: types[data["typeId"]] for _row_id, data in works}
    entries = _bring_library_works(run, works, kinds, counts)
    _bring_library_authors(run, entries, counts)
    _bring_library_ids(run, entries, counts)
    readings = _bring_readings(run, entries, counts)
    _bring_viewers(run, readings, counts)
    _bring_reading_reviews(run, entries, counts)
    run.session.expire_all()
    return counts


# ─── stage 15: every value in a table of ours ────────────────────────────────
#
# scripts/audit_mysql.py compares every value of the old database with the
# row of ours it became, and found values no table of ours held: those the
# stages before passed over (when a work was last refreshed, a clip's size,
# the seconds of a length), and those of an old row merged into one of ours
# that said otherwise (ours stays; the old one goes beside it). This stage
# puts each in its place. It only fills what is empty and adds what is not
# there yet, so it may be run again.

# where an old work's refresh dates go, by the table it became: its column, ours
CHECKED_COLUMNS = {
    "films": (
        ("nameCheckedDate", "name_checked_utcz"),
        ("updatedAliasesDate", "titles_checked_utcz"),
        ("updatedLengthDate", "length_checked_utcz"),
    ),
    "youtube_videos": (("updatedLengthDate", "length_checked_utcz"), ("updatedSizeDate", "size_checked_utcz")),
    "audio_courses": (("updatedLengthDate", "length_checked_utcz"),),
    "audio_book_versions": (("updatedLengthDate", "length_checked_utcz"),),
    "talks": (("updatedLengthDate", "length_checked_utcz"), ("updatedSizeDate", "size_checked_utcz")),
}
# what a remark says before an old value that differs from ours
CALLED = "In the old database: "


def _beside(kept: str, old: str, joiner: str = "\n") -> str:
    """A text with an old one beside it, unless it says it already (however it is cased or spaced)."""
    if not old.strip() or names.key(old) in names.key(kept) or names.key(old) == names.key(kept):
        return kept
    return f"{kept}{joiner}{old}" if kept.strip() else old


def _work_values(run: Run, counts: dict[str, int]) -> None:
    """A work: its exact length, refresh dates, a clip's size, a film's parts, and an old name ours does not have."""
    session = run.session
    models = {
        "films": Film,
        "youtube_videos": YouTubeVideo,
        "audio_courses": AudioCourse,
        "audio_book_versions": AudioBookVersion,
        "talks": Talk,
    }
    for row in session.scalars(select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbWkWork")):
        old, model = row.data, models.get(row.target_table)
        if row.target_id is None:
            continue
        if row.target_table == "library_works":
            entry = session.get(UserWork, (run.owner.id, row.target_id))
            work = session.get_one(Work, row.target_id)
            if entry is not None and names.key(old["name"]) != names.key(work.title):
                notes = _beside(entry.notes, f"{CALLED}{old['name']}")
                if notes != entry.notes:
                    entry.notes = notes
                    counts["old names kept"] += 1
            continue
        if model is None:
            continue
        ours = session.get_one(model, row.target_id)
        if old["length"] is not None and ours.seconds is None:
            ours.seconds = float(old["length"])
            counts["exact lengths"] += 1
        for theirs, column in CHECKED_COLUMNS[row.target_table]:
            if old[theirs] and getattr(ours, column) is None:
                setattr(ours, column, old_time(old[theirs]))
                counts["refresh dates"] += 1
        if isinstance(ours, YouTubeVideo) and old["size"] and ours.size is None:
            ours.size = old["size"]
            counts["clip sizes"] += 1
        if isinstance(ours, Film) and old["chapters"] and ours.parts is None:
            ours.parts = old["chapters"]
            counts["film parts"] += 1
        name = old["name"]
        if isinstance(ours, Film):
            if names.key(name) != names.key(ours.name) and all(
                names.key(title.title) != names.key(name) for title in ours.titles
            ):
                ours.titles.append(FilmTitle(title=name))
                counts["old names kept"] += 1
        elif isinstance(ours, AudioBookVersion):
            book = ours.book
            whole = f"{book.name}: {book.subtitle}" if book.subtitle else book.name
            if names.key(name) != names.key(whole) and not ours.title:
                ours.title = name
                counts["old names kept"] += 1
        elif names.key(name) != names.key(ours.name):
            remark = _beside(ours.remark, f"{CALLED}{name}")
            if remark != ours.remark:
                ours.remark = remark
                counts["old names kept"] += 1


def _tag_groups(run: Run, counts: dict[str, int]) -> None:
    """The old tag groups are rows of tag_groups, and the works in one point to it (an audio book: its listens)."""
    session = run.session
    groups = waiting(run, TAG_GROUPS, LEGACY_KEPT)
    recorded = dict(
        session.execute(
            select(LegacyTable.name, LegacyTable.rows).where(
                LegacyTable.owner_id == run.owner.id, LegacyTable.name.in_(TAG_TABLES)
            )
        ).all()
    )
    full = [table for table in TAG_TABLES if recorded.get(table, 0) != 0]
    if groups and full:
        raise LegacyError(f"{TAG_GROUPS}: the tag groups have tags ({', '.join(full)}): tag_groups has no place for them yet")
    for row in groups:
        group = TagGroup(owner_id=run.owner.id, name=row.data.get("name") or "", remark=row.data.get("remark") or "")
        session.add(group)
        session.flush()
        settle(row, LEGACY_IMPORTED, TagGroup.__tablename__, group.id)
        counts["tag groups"] += 1
    group_of = targets(run, TAG_GROUPS)
    listens_of: dict[int, list[int]] = collections.defaultdict(list)
    for data, target_table, target_id in session.execute(
        select(LegacyRow.data, LegacyRow.target_table, LegacyRow.target_id).where(
            LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbWkWorkView"
        )
    ):
        if target_table == AudioBookListen.__tablename__ and target_id is not None:
            listens_of[data["workId"]].append(target_id)
    for row in session.scalars(select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbWkWork")):
        group_id = group_of.get(row.data["tagGrpId"]) if row.data["tagGrpId"] is not None else None
        if group_id is None or row.target_id is None:
            continue
        if row.target_table == AudioBookVersion.__tablename__:
            tagged = [session.get_one(AudioBookListen, i) for i in listens_of[row.source_id]]
        elif row.target_table in (AudioCourse.__tablename__, Talk.__tablename__):
            tagged = [session.get_one(AudioCourse if row.target_table == AudioCourse.__tablename__ else Talk, row.target_id)]
        else:
            raise LegacyError(f"TbWkWork {row.source_id} is in a tag group, and {row.target_table} has no place for one")
        for one in tagged:
            if one.tag_group_id is None:
                one.tag_group_id = group_id
                counts["works put in their tag group"] += 1


def _reading_times(run: Run, counts: dict[str, int]) -> None:
    """A reading: when it was finished, to the second, and when its review was written."""
    session = run.session
    for table, theirs, ours in (("TbWkWorkView", "endViewDate", "read_utcz"), ("TbWkWorkReview", "reviewDate", "reviewed_utcz")):
        for row in session.scalars(
            select(LegacyRow).where(
                LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table, LegacyRow.target_table == Read.__tablename__
            )
        ):
            read = session.get(Read, row.target_id)
            when = old_time(row.data[theirs])
            if read is not None and when is not None and getattr(read, ours) is None:
                setattr(read, ours, when)
                counts["reading times"] += 1


def _list_values(run: Run, counts: dict[str, int]) -> None:
    """The lists: what each honorific means, a language's ISO name, a device's old description."""
    session = run.session
    for row in waiting(run, "TbIdHonorific", LEGACY_MERGED):
        if row.target_table == Honorific.__tablename__:
            continue
        name = row.data["name"] or ""
        found = session.scalars(select(Honorific).where(Honorific.name == name)).first()
        if found is None:
            found = Honorific(name=name, description=row.data["description"] or "")
            session.add(found)
            session.flush()
        elif not found.description:
            found.description = row.data["description"] or ""
        # the people who have it keep it in their names (people.honorific); the title and what it means are a row of its own
        settle(row, LEGACY_IMPORTED, Honorific.__tablename__, found.id)
        counts["honorifics"] += 1
    for row in session.scalars(
        select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbLanguage")
    ):
        language = session.get(Language, row.target_key)
        if language is not None and language.name != row.data["name"] and not language.iso_name:
            language.iso_name = row.data["name"]
            counts["ISO names of languages"] += 1
    for table, model, column in (("TbDevice", Device, "description"), ("TbLocation", Location, "remark")):
        for row in session.scalars(
            select(LegacyRow).where(
                LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == table, LegacyRow.state == LEGACY_MERGED
            )
        ):
            ours = session.get_one(model, row.target_id)
            description = _beside(ours.description, row.data[column] or "", "; ")
            if description != ours.description:
                ours.description = description
                counts["old descriptions kept"] += 1


def _people_values(run: Run, counts: dict[str, int]) -> None:
    """A person merged into one of ours: the old middle name and remark where ours says otherwise."""
    session = run.session
    for row in session.scalars(
        select(LegacyRow).where(
            LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbIdPerson", LegacyRow.state == LEGACY_MERGED
        )
    ):
        old, person = row.data, session.get_one(Person, row.target_id)
        before = person.description
        if old["othername"] and names.key(old["othername"]) != names.key(person.middle_name):
            whole = " ".join(part for part in (old["firstname"], old["othername"], old["surname"]) if part)
            person.description = _beside(person.description, f"{CALLED}{whole}")
        if old["remark"]:
            person.description = _beside(person.description, old["remark"])
        if person.description != before:
            counts["old names and remarks of people kept"] += 1


def _organization_values(run: Run, counts: dict[str, int]) -> None:
    """
    An old organization: what it was to the user (its three flags, as the
    names of the relations), its logo (the old image's id, name and short
    name), and its name, short name and date where ours says otherwise, in
    the details of ours; one that is a certification of ours, in its remark.
    """
    session = run.session
    images = {
        row.source_id: row.data
        for row in session.scalars(
            select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbImage")
        )
    }
    for row in session.scalars(
        select(LegacyRow).where(LegacyRow.owner_id == run.owner.id, LegacyRow.source_table == "TbOrganization")
    ):
        old = row.data
        image = images.get(old["imageId"]) or {}
        said = {
            "functions": [name for flag, name in ORGANIZATION_FLAGS if old[flag]],
            "old_logo": {"id": old["imageId"], "name": image.get("name"), "slug": image.get("slug")},
        }
        if row.target_table == Certification.__tablename__:
            certification = session.get_one(Certification, row.target_id)
            line = (
                f"{CALLED}{old['name']} ({old['slug']}), {', '.join(said['functions']) or 'no function'}"
                f", from {old['fromDate'] or 'no date'}, {old['url']}, logo {image.get('name')} ({image.get('slug')}, image {old['imageId']})"
            )
            remark = _beside(certification.remark, line)
            if remark != certification.remark:
                certification.remark = remark
                counts["organizations' old values kept"] += 1
            continue
        organization = session.get_one(Organization, row.target_id)
        details = dict(organization.details)
        if names.key(old["name"]) != names.key(organization.name):
            said["old_name"] = old["name"]
        if old["slug"] and details.get("slug") != old["slug"]:
            said["old_slug"] = old["slug"]
        if old["fromDate"] and details.get("from_date") != old["fromDate"]:
            said["old_from_date"] = old["fromDate"]
        # by the old organization's id: two old ones may be one of ours (Hebrew University, of Jerusalem)
        rows = dict(details.get(OLD_ROWS, {}))
        rows.setdefault(str(row.source_id), said)
        details[OLD_ROWS] = rows
        # what a run before this one put in details itself, one old organization's only
        for key in ("functions", "old_logo", "old_name", "old_slug", "old_from_date"):
            details.pop(key, None)
        if details != organization.details:
            organization.details = details
            counts["organizations' old values kept"] += 1


# where an organization's details keep what each old organization merged into it said
OLD_ROWS = "old_organizations"


def every_value(run: Run) -> dict[str, int]:
    """
    Stage 15 of the plan, completed: every value of the old database in a
    table of ours (scripts/audit_mysql.py checks it), the works first, then
    the tag groups, readings, lists, people and organizations.
    """
    counts: dict[str, int] = collections.Counter()
    _work_values(run, counts)
    _tag_groups(run, counts)
    _reading_times(run, counts)
    _list_values(run, counts)
    _people_values(run, counts)
    _organization_values(run, counts)
    run.session.flush()
    return dict(counts)


# ─── what became of the rows ─────────────────────────────────────────────────


@dataclass
class Tally:
    """One table of the old database: how many rows it has there, and what became of them here."""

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
        """The table is recorded, every row of the source is here as it is there and accounted for, and nothing else is."""
        return (
            self.recorded
            and self.missing == 0
            and self.unknown == 0
            and self.states[LEGACY_LANDED] == 0
            and self.same is not False
        )

    @property
    def safe(self) -> bool:
        """All of it is here, as it is there: what stage 2 of the plan asks. Whether each row is accounted for is another matter."""
        return self.recorded and self.missing == 0 and self.unknown == 0 and self.same is not False


def tallies(session: Session, owner: User, source: Source, *, compare: bool = False) -> list[Tally]:
    """
    A tally for every table of the source, and for every table that has
    rows here though the source has no such table. compare reads every row
    of both sides and says whether they are the same.
    """
    recorded: dict[str, int] = dict(
        session.execute(select(LegacyTable.name, LegacyTable.rows).where(LegacyTable.owner_id == owner.id)).all()
    )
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
        tally = Tally(
            table,
            source=len(ids),
            missing=len(ids - set(rows)),
            unknown=len(set(rows) - ids),
            recorded=recorded.get(table) == len(ids),
        )
        for state in rows.values():
            tally.states[state] += 1
        if compare and table in names:
            kept = session.scalars(
                select(LegacyRow.data)
                .where(LegacyRow.owner_id == owner.id, LegacyRow.source_table == table)
                .order_by(LegacyRow.source_id)
            )
            tally.same = rows_hash(kept) == rows_hash(landed_data(table, row) for row in source.rows(table))
        found.append(tally)
    return found


def total(found: list[Tally]) -> Tally:
    """All the tables as one."""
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
    """A tally in a line: "87,744 rows: 0 landed, 0 imported, 0 merged, 0 kept, 87,744 not here yet"."""
    parts = [f"{count:,} {state}" for state, count in tally.states.items()]
    parts.append(f"{tally.missing:,} not here yet")
    if tally.unknown:
        parts.append(f"{tally.unknown:,} here that the source does not have")
    return f"{tally.source:,} rows: {', '.join(parts)}"


def table_lines(found: list[Tally]) -> list[str]:
    """The tallies as a table of text, a line each and the total last."""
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
        "  ".join(
            cell.ljust(width) if column == 0 else cell.rjust(width)
            for column, (cell, width) in enumerate(zip(line, widths, strict=True))
        ).rstrip()
        for line in [header, *rows]
    ]
