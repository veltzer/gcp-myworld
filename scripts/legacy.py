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
import getpass
import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import pymysql
import pymysql.converters
import pymysql.cursors
from pymysql.constants import FIELD_TYPE
from sqlalchemy import insert, inspect, select, update

from myworld import names, storage
from myworld.models import (
    LEGACY_IMAGE_PREFIX,
    LEGACY_IMPORTED,
    LEGACY_KEPT,
    LEGACY_LANDED,
    LEGACY_MERGED,
    LEGACY_STATES,
    RATING_MAX,
    RATING_MIN,
    ROLE_ADMIN,
    AudioBookListen,
    AudioCourse,
    Certification,
    CreditRole,
    Device,
    EpisodeHeard,
    EvidenceKind,
    ExternalId,
    ExternalKind,
    FilmWatch,
    Genre,
    Image,
    Language,
    LegacyRow,
    LegacyTable,
    Location,
    MediaKind,
    Organization,
    Person,
    PersonRelation,
    PersonRelationType,
    RelationType,
    User,
    WorkKind,
    YouTubeVideo,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Iterator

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


def open_source(args: argparse.Namespace) -> MySQLSource:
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
    raise LegacyError(f"{where}: a value of a kind that is not kept ({type(value).__name__})")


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
