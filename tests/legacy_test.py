"""
The import of the old MySQL database (plan.md): the rows as they land
(legacy_rows), the frame of the importer (scripts/import_mysql.py) and the
count of how far it is (scripts/check_mysql_import.py), against a source
that is shaped like the old database and is not MySQL.
"""

import hashlib
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import audit
import check_mysql_import
import import_mysql
import legacy
import reconcile
from myworld.models import (
    LEGACY_IMPORTED,
    LEGACY_KEPT,
    LEGACY_LANDED,
    LEGACY_MERGED,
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
    Evidence,
    EvidenceKind,
    ExternalId,
    ExternalKind,
    Film,
    FilmWatch,
    Genre,
    Graph,
    GraphPoint,
    Image,
    Language,
    LegacyRow,
    LegacyTable,
    Location,
    Login,
    MediaFile,
    MediaKind,
    MusicPlay,
    Organization,
    Person,
    PersonRelation,
    PersonRelationType,
    Read,
    RelationType,
    Talk,
    TaughtCourse,
    User,
    UserWork,
    Work,
    WorkKind,
    YouTubeVideo,
)
from myworld.timeutil import naive_utc
from tests.conftest import sign_in, sign_in_admin

if TYPE_CHECKING:
    from collections.abc import Iterator

    import webtest
    from sqlalchemy.engine import Engine

    from myworld import storage

EMAIL = "me@example.com"
# the stage that lands, and the one of the reference lists
LAND = [stage for stage in import_mysql.STAGES if stage.flag == "land"]
REFERENCE = [stage for stage in import_mysql.STAGES if stage.flag == "reference"]
ORGANIZATIONS = [stage for stage in import_mysql.STAGES if stage.flag == "organizations"]


class FakeSource:
    """What the old database has, said by a test: the rows of each table, each with its id."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        self.content = tables

    def describe(self) -> str:
        return "a fake MySQL"

    def tables(self) -> list[str]:
        return sorted(self.content)

    def ids(self, table: str) -> list[int]:
        return sorted(row["id"] for row in self.content[table])

    def definition(self, table: str) -> str:
        return f"CREATE TABLE `{table}` (`id` int NOT NULL)"

    def rows(self, table: str) -> Iterator[dict[str, Any]]:
        yield from sorted(self.content[table], key=lambda row: row["id"])


PNG = b"\x89PNG\r\n\x1a\n" + b"a logo"
JPEG = b"\xff\xd8\xff\xe0" + b"the same logo, small"

# a small old database: works, the people who made them, a logo with its bytes, and a table with nothing in it
OLD: dict[str, list[dict[str, Any]]] = {
    "TbIdPerson": [{"id": 1, "firstname": "Terry", "surname": "Gilliam"}, {"id": 2, "firstname": "דוד", "surname": None}],
    "TbImage": [{"id": 4, "name": "Acme", "origData": PNG, "smallData": JPEG}],
    "TbRsTag": [],
    "TbWkWork": [
        {"id": 3, "name": "Brazil", "length": "8520.00", "nameCheckedDate": "2014-03-02 10:11:12"},
        {"id": 5, "name": "Time Bandits", "length": None, "nameCheckedDate": "0000-00-00 00:00:00"},
        {"id": 8, "name": "Twelve Monkeys", "length": "7740.00", "nameCheckedDate": None},
    ],
}
ROWS = sum(len(rows) for rows in OLD.values())


@pytest.fixture(name="owner_id")
def fixture_owner_id(engine: Engine) -> int:
    with Session(engine) as session:
        user = User(email=EMAIL)
        session.add(user)
        session.commit()
        return user.id


def land(engine: Engine, owner_id: int, table: str, source_id: int, state: str = LEGACY_LANDED) -> None:
    with Session(engine) as session:
        session.add(LegacyRow(owner_id=owner_id, source_table=table, source_id=source_id, data={"id": source_id}, state=state))
        session.commit()


def land_all(engine: Engine, owner_id: int, state: str) -> None:
    """What --land does, and every row then said to be in a state."""
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, LAND, dry_run=False) == 0
    with Session(engine) as session:
        for row in session.scalars(select(LegacyRow).where(LegacyRow.owner_id == owner_id)):
            row.state = state
        session.commit()


def record(engine: Engine, owner_id: int) -> None:
    """The tables of OLD as recorded, with no row of theirs."""
    with Session(engine) as session:
        session.add_all(LegacyTable(owner_id=owner_id, name=name, definition="", rows=len(rows)) for name, rows in OLD.items())
        session.commit()


def count(engine: Engine) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(LegacyRow)) or 0


# ─── the rows as they land ───────────────────────────────────────────────────


def test_a_row_lands_once_by_its_table_and_id(engine: Engine, owner_id: int) -> None:
    land(engine, owner_id, "TbWkWork", 3)
    # the same id of another table is another row
    land(engine, owner_id, "TbIdPerson", 3)
    with pytest.raises(IntegrityError):
        land(engine, owner_id, "TbWkWork", 3)
    assert count(engine) == 2


def test_a_row_is_landed_until_said_otherwise_and_keeps_its_columns(engine: Engine, owner_id: int) -> None:
    with Session(engine) as session:
        session.add(
            LegacyRow(owner_id=owner_id, source_table="TbWkWork", source_id=3, data={"id": 3, "name": "Brazil", "length": None})
        )
        session.commit()
        row = session.scalars(select(LegacyRow)).one()
        assert (row.state, row.target_table, row.target_id) == (LEGACY_LANDED, "", None)
        assert row.data == {"id": 3, "name": "Brazil", "length": None}


def test_a_state_is_one_of_the_four(engine: Engine, owner_id: int) -> None:
    with pytest.raises(IntegrityError):
        land(engine, owner_id, "TbWkWork", 3, "lost")


def test_an_account_and_its_landed_rows_go_together(engine: Engine, owner_id: int) -> None:
    land(engine, owner_id, "TbWkWork", 3)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = ON"))
        connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
    assert count(engine) == 0


# ─── landing ─────────────────────────────────────────────────────────────────


def run_land(engine: Engine, old: dict[str, list[dict[str, Any]]] | None = None, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(OLD if old is None else old), EMAIL, LAND, dry_run=dry_run)


def landed(engine: Engine, table: str) -> dict[int, dict[str, Any]]:
    with Session(engine) as session:
        return {row.source_id: row.data for row in session.scalars(select(LegacyRow).where(LegacyRow.source_table == table))}


@pytest.mark.usefixtures("owner_id")
def test_every_row_lands_with_every_column_as_it_was(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_land(engine) == 0
    assert count(engine) == ROWS
    # a number as a number, a text as it is, a date and a decimal as the text MySQL prints, NULL as null
    assert landed(engine, "TbWkWork") == {
        3: {"id": 3, "name": "Brazil", "length": "8520.00", "nameCheckedDate": "2014-03-02 10:11:12"},
        5: {"id": 5, "name": "Time Bandits", "length": None, "nameCheckedDate": "0000-00-00 00:00:00"},
        8: {"id": 8, "name": "Twelve Monkeys", "length": "7740.00", "nameCheckedDate": None},
    }
    assert landed(engine, "TbIdPerson")[2] == {"id": 2, "firstname": "דוד", "surname": None}
    with Session(engine) as session:
        assert {row.state for row in session.scalars(select(LegacyRow))} == {LEGACY_LANDED}
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "--land: 4 tables recorded, 0 tables already recorded, 6 rows landed, 0 rows already here, 2 images kept"
    assert out[2] == "4 tables, 6 rows: 6 landed, 0 imported, 0 merged, 0 kept, 0 not here yet"


def test_the_tables_are_recorded_the_empty_ones_too(engine: Engine, owner_id: int) -> None:
    assert run_land(engine) == 0
    with Session(engine) as session:
        tables = {
            table.name: (table.rows, table.definition)
            for table in session.scalars(select(LegacyTable).where(LegacyTable.owner_id == owner_id))
        }
    assert tables == {
        "TbIdPerson": (2, "CREATE TABLE `TbIdPerson` (`id` int NOT NULL)"),
        "TbImage": (1, "CREATE TABLE `TbImage` (`id` int NOT NULL)"),
        "TbRsTag": (0, "CREATE TABLE `TbRsTag` (`id` int NOT NULL)"),
        "TbWkWork": (3, "CREATE TABLE `TbWkWork` (`id` int NOT NULL)"),
    }


def test_a_blob_becomes_an_image_and_lands_as_what_names_it(engine: Engine, owner_id: int, store: storage.Directory) -> None:
    assert run_land(engine) == 0
    png, jpeg = hashlib.sha256(PNG).hexdigest(), hashlib.sha256(JPEG).hexdigest()
    assert landed(engine, "TbImage")[4] == {
        "id": 4,
        "name": "Acme",
        "origData": {"sha256": png, "size": len(PNG), "content_type": "image/png"},
        "smallData": {"sha256": jpeg, "size": len(JPEG), "content_type": "image/jpeg"},
    }
    # the bytes are in the store, whole, and each is named by a row: the sweep takes what no row names
    assert store.get(png + ".png") == PNG
    assert store.get(jpeg + ".jpg") == JPEG
    with Session(engine) as session:
        images = {image.filename: (image.owner_id, image.content_type, image.sha256) for image in session.scalars(select(Image))}
    assert images == {
        "mysql-TbImage-4-origData.png": (owner_id, "image/png", png),
        "mysql-TbImage-4-smallData.jpg": (owner_id, "image/jpeg", jpeg),
    }


@pytest.mark.usefixtures("owner_id")
def test_landing_again_adds_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_land(engine) == 0
    before = landed(engine, "TbWkWork")
    capsys.readouterr()
    assert run_land(engine) == 0
    assert (
        capsys.readouterr().out.splitlines()[1]
        == "--land: 0 tables recorded, 4 tables already recorded, 0 rows landed, 6 rows already here, 0 images kept"
    )
    assert count(engine) == ROWS
    assert landed(engine, "TbWkWork") == before
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Image)) == 2
        assert session.scalar(select(func.count()).select_from(LegacyTable)) == 4


def test_landing_after_a_run_that_stopped_midway_lands_the_rest(
    engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    # a row is here, in a state, with what was said of it then
    with Session(engine) as session:
        session.add(
            LegacyRow(
                owner_id=owner_id,
                source_table="TbWkWork",
                source_id=5,
                data={"id": 5, "name": "as it landed then"},
                state=LEGACY_IMPORTED,
                target_table="films",
                target_id=7,
            )
        )
        session.commit()
    assert run_land(engine) == 0
    assert (
        capsys.readouterr().out.splitlines()[1]
        == "--land: 4 tables recorded, 0 tables already recorded, 5 rows landed, 1 rows already here, 2 images kept"
    )
    # what was here is left as it was
    assert landed(engine, "TbWkWork")[5] == {"id": 5, "name": "as it landed then"}
    with Session(engine) as session:
        row = session.scalars(select(LegacyRow).where(LegacyRow.source_id == 5)).one()
        assert (row.state, row.target_table, row.target_id) == (LEGACY_IMPORTED, "films", 7)


@pytest.mark.usefixtures("owner_id")
def test_a_table_of_more_rows_than_are_sent_at_a_time_lands_whole(engine: Engine) -> None:
    many = {"TbTdDone": [{"id": n, "remark": f"done {n}"} for n in range(1, 2 * legacy.BATCH + 4)]}
    assert run_land(engine, many) == 0
    assert landed(engine, "TbTdDone") == {row["id"]: row for row in many["TbTdDone"]}


@pytest.mark.usefixtures("owner_id")
def test_a_dry_run_of_landing_keeps_no_row_and_no_bytes(
    engine: Engine, store: storage.Directory, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_land(engine, dry_run=True) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "--land: 4 tables recorded, 0 tables already recorded, 6 rows landed, 0 rows already here, 2 images kept"
    assert out[2].endswith("(dry run: rolled back)")
    assert count(engine) == 0
    assert store.names() == set()
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Image)) == 0
        assert session.scalar(select(func.count()).select_from(LegacyTable)) == 0


@pytest.mark.usefixtures("owner_id")
def test_bytes_that_are_no_image_stop_the_landing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_land(engine, {"TbImage": [{"id": 4, "origData": b"%PDF-1.4 a paper"}]}) == 1
    assert (
        capsys.readouterr().err
        == "import_mysql: TbImage 4, origData: 16 bytes that are not a JPEG, a PNG or a GIF: nowhere to keep them\n"
    )
    assert count(engine) == 0


def test_a_value_of_a_kind_that_is_not_kept_is_an_error() -> None:
    with pytest.raises(legacy.LegacyError, match=r"TbWkWork 3, length: a value of a kind that is not kept \(float\)"):
        legacy.landed_data("TbWkWork", {"id": 3, "length": 1.5})


def test_dates_and_decimals_are_read_as_the_text_mysql_prints() -> None:
    # the driver's own reading of them (a datetime, a Decimal) is left out; numbers are still read as numbers
    kinds = legacy.FIELD_TYPE
    for kind in (kinds.DATE, kinds.TIME, kinds.DATETIME, kinds.TIMESTAMP, kinds.DECIMAL, kinds.NEWDECIMAL):
        assert kind not in legacy.CONVERSIONS
    assert legacy.CONVERSIONS[kinds.LONG] is int


def test_the_same_rows_have_the_same_hash() -> None:
    rows = [{"id": 1, "name": "דוד", "length": None}, {"id": 2, "name": "b", "length": "1.50"}]
    assert legacy.rows_hash(rows) == legacy.rows_hash([{"length": None, "name": "דוד", "id": 1}, rows[1]])
    assert legacy.rows_hash(rows) != legacy.rows_hash([rows[0], {**rows[1], "length": "1.5"}])
    assert legacy.rows_hash(rows) != legacy.rows_hash(rows[::-1])
    assert legacy.rows_hash([]) == hashlib.sha256().hexdigest()


# ─── the tallies ─────────────────────────────────────────────────────────────


def tallies(engine: Engine, owner_id: int, *, compare: bool = False) -> dict[str, legacy.Tally]:
    with Session(engine) as session:
        return {
            tally.table: tally
            for tally in legacy.tallies(session, session.get_one(User, owner_id), FakeSource(OLD), compare=compare)
        }


def test_nothing_landed_is_all_missing(engine: Engine, owner_id: int) -> None:
    found = tallies(engine, owner_id)
    assert list(found) == ["TbIdPerson", "TbImage", "TbRsTag", "TbWkWork"]
    work = found["TbWkWork"]
    assert (work.source, work.here, work.missing, work.unknown, work.recorded, work.same) == (3, 0, 3, 0, False, None)
    assert not work.whole
    assert not work.safe
    # a table with no rows is not whole either, until it is recorded
    assert not found["TbRsTag"].whole
    record(engine, owner_id)
    assert tallies(engine, owner_id)["TbRsTag"].whole
    assert legacy.summary(legacy.total(list(found.values()))) == "6 rows: 0 landed, 0 imported, 0 merged, 0 kept, 6 not here yet"


def test_what_landed_is_safe_and_not_whole_until_every_row_is_accounted_for(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_LANDED)
    found = tallies(engine, owner_id, compare=True)
    assert all(tally.safe and tally.same for tally in found.values())
    assert [name for name, tally in found.items() if tally.whole] == ["TbRsTag"]
    with Session(engine) as session:
        for row, state in zip(
            session.scalars(select(LegacyRow).where(LegacyRow.source_table == "TbWkWork").order_by(LegacyRow.source_id)),
            (LEGACY_IMPORTED, LEGACY_MERGED, LEGACY_KEPT),
            strict=True,
        ):
            row.state = state
        session.commit()
    work = tallies(engine, owner_id, compare=True)["TbWkWork"]
    assert work.states == {LEGACY_LANDED: 0, LEGACY_IMPORTED: 1, LEGACY_MERGED: 1, LEGACY_KEPT: 1}
    assert work.whole


def test_a_row_that_is_not_as_it_is_there_is_told(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_KEPT)
    with Session(engine) as session:
        row = session.scalars(select(LegacyRow).where(LegacyRow.source_table == "TbWkWork", LegacyRow.source_id == 5)).one()
        row.data = {**row.data, "name": "Time Bandit"}
        session.commit()
    found = tallies(engine, owner_id, compare=True)
    assert (found["TbWkWork"].same, found["TbWkWork"].safe, found["TbWkWork"].whole) == (False, False, False)
    assert found["TbIdPerson"].whole
    # a blob is compared by what names it
    assert found["TbImage"].same
    assert legacy.total(list(found.values())).same is False


def test_a_table_recorded_with_another_number_of_rows_is_not_recorded(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_KEPT)
    with Session(engine) as session:
        session.scalars(select(LegacyTable).where(LegacyTable.name == "TbIdPerson")).one().rows = 9
        session.commit()
    found = tallies(engine, owner_id)
    assert (found["TbIdPerson"].recorded, found["TbIdPerson"].whole) == (False, False)
    assert found["TbWkWork"].whole


def test_what_is_here_and_not_in_the_source_is_unknown(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_IMPORTED)
    # a row of a table the source has, and one of a table it does not
    land(engine, owner_id, "TbWkWork", 13, LEGACY_IMPORTED)
    land(engine, owner_id, "TbGone", 1, LEGACY_KEPT)
    found = tallies(engine, owner_id)
    assert (found["TbWkWork"].unknown, found["TbWkWork"].whole) == (1, False)
    assert (found["TbGone"].source, found["TbGone"].unknown, found["TbGone"].whole) == (0, 1, False)
    assert legacy.summary(legacy.total(list(found.values()))).endswith("0 not here yet, 2 here that the source does not have")


def test_the_rows_of_another_account_are_not_counted(engine: Engine, owner_id: int) -> None:
    with Session(engine) as session:
        other = User(email="other@example.com")
        session.add(other)
        session.commit()
        land(engine, other.id, "TbWkWork", 3, LEGACY_IMPORTED)
        session.add(LegacyTable(owner_id=other.id, name="TbWkWork", definition="", rows=3))
        session.commit()
    found = tallies(engine, owner_id)
    assert legacy.total(list(found.values())).here == 0
    assert not found["TbWkWork"].recorded


def test_the_tallies_are_printed_as_a_table_with_the_total_last(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_LANDED)
    lines = legacy.table_lines(list(tallies(engine, owner_id, compare=True).values()))
    assert [line.split() for line in lines] == [
        ["table", "source", "landed", "imported", "merged", "kept", "missing", "unknown", "recorded", "rows"],
        ["TbIdPerson", "2", "2", "0", "0", "0", "0", "0", "yes", "same"],
        ["TbImage", "1", "1", "0", "0", "0", "0", "0", "yes", "same"],
        ["TbRsTag", "0", "0", "0", "0", "0", "0", "0", "yes", "same"],
        ["TbWkWork", "3", "3", "0", "0", "0", "0", "0", "yes", "same"],
        ["4", "tables", "6", "6", "0", "0", "0", "0", "0", "yes", "same"],
    ]
    # the columns line up: the last one is set to the right, so every line is as long
    assert len({len(line) for line in lines}) == 1
    # not compared, a table says neither
    assert legacy.table_lines(list(tallies(engine, owner_id).values()))[1].split()[-2:] == ["yes", "-"]


def test_a_name_is_quoted_whatever_is_in_it() -> None:
    assert legacy.quoted("TbWkWork") == "`TbWkWork`"
    assert legacy.quoted("odd`name") == "`odd``name`"


# ─── the importer's frame ────────────────────────────────────────────────────


def add_a_row(run: legacy.Run) -> dict[str, int]:
    """A stage for the tests: lands the first row of the first table that has one."""
    table = next(name for name in run.source.tables() if run.source.ids(name))
    run.session.add(LegacyRow(owner_id=run.owner.id, source_table=table, source_id=run.source.ids(table)[0], data={}))
    return {"rows landed": 1}


STAGE = import_mysql.Stage("land-one", "land one row", add_a_row)


def test_a_run_with_no_stage_reads_both_and_changes_nothing(
    engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [], dry_run=False) == 0
    assert count(engine) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"a fake MySQL into sqlite://, for {EMAIL} (account {owner_id})"
    assert (
        out[1]
        == "no stage was asked for, so nothing was changed. The stages: --land, --reference, --organizations, --people, --locations, --films, --youtube, --courses, --books, --library, --activities, --smaller, --last, --every"
    )
    assert out[2] == "4 tables, 6 rows: 0 landed, 0 imported, 0 merged, 0 kept, 6 not here yet"


@pytest.mark.usefixtures("owner_id")
def test_a_stage_is_done_and_kept(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [STAGE], dry_run=False) == 0
    assert count(engine) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "--land-one: 1 rows landed"
    assert out[2] == "4 tables, 6 rows: 1 landed, 0 imported, 0 merged, 0 kept, 5 not here yet"


@pytest.mark.usefixtures("owner_id")
def test_a_dry_run_says_what_it_did_and_rolls_it_back(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [STAGE], dry_run=True) == 0
    assert count(engine) == 0
    assert (
        capsys.readouterr().out.splitlines()[2]
        == "4 tables, 6 rows: 1 landed, 0 imported, 0 merged, 0 kept, 5 not here yet (dry run: rolled back)"
    )


def test_an_account_that_is_not_there_is_an_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), "nobody@example.com", [STAGE], dry_run=False) == 1
    assert count(engine) == 0
    assert capsys.readouterr().err == "import_mysql: no account for nobody@example.com: sign in once first\n"


@pytest.mark.usefixtures("owner_id")
def test_a_database_without_the_table_says_to_migrate(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE legacy_rows"))
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [], dry_run=False) == 1
    assert capsys.readouterr().err == "import_mysql: the database has no legacy_rows table: run scripts/migrate.sh first\n"


# ─── the check ───────────────────────────────────────────────────────────────


def test_the_check_fails_while_rows_are_missing(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 1
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL, safe=True) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"a fake MySQL in sqlite://, for {EMAIL} (account {owner_id})"
    assert (
        out[-2]
        == "not safe here: 4 of 4 tables are not recorded, or have rows that are missing, unknown or not as they are there"
    )
    assert out[-1] == "not whole: 4 of 4 tables have rows that are not here as they are there or are merely landed"
    assert count(engine) == 0


def test_what_landed_is_safe_here_and_not_yet_whole(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    land_all(engine, owner_id, LEGACY_LANDED)
    capsys.readouterr()
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[-2] == "safe here: the 4 tables are recorded, and every row of theirs is here as it is there"
    assert out[-1] == "not whole: 3 of 4 tables have rows that are not here as they are there or are merely landed"
    # what stage 2 asks is met
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL, safe=True) == 0


def test_the_check_passes_when_every_row_is_accounted_for(
    engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    land_all(engine, owner_id, LEGACY_IMPORTED)
    capsys.readouterr()
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "whole: every row of the 4 tables is here and accounted for"


def test_the_check_fails_on_a_row_the_source_does_not_have(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_KEPT)
    land(engine, owner_id, "TbWkWork", 13, LEGACY_KEPT)
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 1
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL, safe=True) == 1


def test_the_check_fails_on_a_row_that_is_not_as_it_is_there(
    engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    land_all(engine, owner_id, LEGACY_KEPT)
    with Session(engine) as session:
        session.scalars(select(LegacyRow).where(LegacyRow.source_table == "TbIdPerson", LegacyRow.source_id == 1)).one().data = {
            "id": 1
        }
        session.commit()
    capsys.readouterr()
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL, safe=True) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[1].split()[-1] == "rows"
    assert out[2].split()[-1] == "differ"
    assert out[-2].startswith("not safe here: 1 of 4 tables")


def test_the_check_of_an_account_that_is_not_there_is_an_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_mysql_import.check(engine, FakeSource(OLD), "nobody@example.com") == 1
    assert capsys.readouterr().err == "check_mysql_import: no account for nobody@example.com: sign in once first\n"


# ─── the admin's view of what landed ─────────────────────────────────────────


def land_for_alice(app: webtest.TestApp, engine: Engine) -> None:
    """Alice, an admin, signed in, with OLD landed for her."""
    sign_in_admin(app, engine)
    assert import_mysql.import_mysql(engine, FakeSource(OLD), "alice@example.com", LAND, dry_run=False) == 0


def test_only_an_admin_sees_what_landed(app: webtest.TestApp) -> None:
    app.get("/api/admin/legacy", status=401)
    app.get("/api/admin/legacy/TbWkWork", status=401)
    sign_in(app)
    app.get("/api/admin/legacy", status=403)
    app.get("/api/admin/legacy/TbWkWork", status=403)


def test_an_admin_sees_the_old_tables(app: webtest.TestApp, engine: Engine) -> None:
    sign_in_admin(app, engine)
    assert app.get("/api/admin/legacy").json == {"tables": [], "rows": 0, "page_size": 100}
    land_for_alice(app, engine)
    found = app.get("/api/admin/legacy").json
    assert found["rows"] == ROWS
    assert [(table["name"], table["rows"]) for table in found["tables"]] == [
        ("TbIdPerson", 2),
        ("TbImage", 1),
        ("TbRsTag", 0),
        ("TbWkWork", 3),
    ]
    assert found["tables"][3]["definition"] == "CREATE TABLE `TbWkWork` (`id` int NOT NULL)"
    assert found["tables"][3]["states"] == {"landed": 3, "imported": 0, "merged": 0, "kept": 0}
    assert found["tables"][2]["states"] == {"landed": 0, "imported": 0, "merged": 0, "kept": 0}


def test_an_admin_sees_the_rows_of_an_old_table(app: webtest.TestApp, engine: Engine) -> None:
    land_for_alice(app, engine)
    found = app.get("/api/admin/legacy/TbWkWork").json
    assert (found["table"], found["total"], found["page"], found["pages"]) == ("TbWkWork", 3, 1, 1)
    assert found["rows"][0] == {
        "source_id": 3,
        "state": "landed",
        "target_table": "",
        "target_id": None,
        "target_key": "",
        "data": {"id": 3, "name": "Brazil", "length": "8520.00", "nameCheckedDate": "2014-03-02 10:11:12"},
    }
    assert [row["source_id"] for row in found["rows"]] == [3, 5, 8]
    # a table with no rows has a page with none
    empty = app.get("/api/admin/legacy/TbRsTag").json
    assert (empty["total"], empty["pages"], empty["rows"]) == (0, 1, [])
    app.get("/api/admin/legacy/TbNone", status=404)
    app.get("/api/admin/legacy/TbWkWork?page=0", status=400)
    app.get("/api/admin/legacy/TbWkWork?page=two", status=400)
    assert app.get("/api/admin/legacy/TbWkWork?page=2").json["rows"] == []


def test_a_landed_blob_says_where_its_bytes_are(app: webtest.TestApp, engine: Engine) -> None:
    land_for_alice(app, engine)
    data = app.get("/api/admin/legacy/TbImage").json["rows"][0]["data"]
    png = hashlib.sha256(PNG).hexdigest()
    assert data["origData"] == {"sha256": png, "size": len(PNG), "content_type": "image/png", "address": f"/images/{png}.png"}
    assert app.get(data["origData"]["address"]).body == PNG


def test_the_rows_come_a_page_at_a_time(app: webtest.TestApp, engine: Engine) -> None:
    sign_in_admin(app, engine)
    many = {"TbTdDone": [{"id": n, "remark": f"done {n}"} for n in range(1, 251)]}
    assert import_mysql.import_mysql(engine, FakeSource(many), "alice@example.com", LAND, dry_run=False) == 0
    first = app.get("/api/admin/legacy/TbTdDone").json
    assert (first["total"], first["pages"], len(first["rows"]), first["rows"][0]["source_id"]) == (250, 3, 100, 1)
    last = app.get("/api/admin/legacy/TbTdDone?page=3").json
    assert [row["source_id"] for row in last["rows"]] == list(range(201, 251))


def test_an_admin_sees_only_their_own_old_rows(app: webtest.TestApp, engine: Engine) -> None:
    land_for_alice(app, engine)
    app.post("/auth/logout")
    sign_in_admin(app, engine, "bob")
    assert app.get("/api/admin/legacy").json["tables"] == []
    app.get("/api/admin/legacy/TbWkWork", status=404)


# ─── stage 3: the reference lists ────────────────────────────────────────────

# the reference lists of a small old database: one row or two of each, and the works that say which kinds of work are used
LISTS: dict[str, list[dict[str, Any]]] = {
    "TbExternalType": [
        {
            "id": 1,
            "name": "imdb_title_id",
            "remark": None,
            "idname": "imdb title id",
            "template": "http://www.imdb.com/title/tt$external_id/",
        },
        {
            "id": 8,
            "name": "linkedin_id",
            "remark": "of a person",
            "idname": "linkedin id",
            "template": "http://www.linkedin.com/in/$external_id",
        },
    ],
    "TbWkWorkContribType": [
        {"id": 6, "slug": "movie_director", "name": "Movie Director", "description": "Movie director"},
        {"id": 13, "slug": "narrator", "name": "Narrator", "description": "Audio work narrator"},
    ],
    "TbAuthorization": [{"id": 15, "name": "view_cinema", "description": "Saw it in a movie theater"}],
    "TbLanguage": [
        {"id": 1, "iso_639_2B_code": "eng", "iso_639_2T_code": "eng", "iso_639_1_code": "en", "name": "English"},
        {"id": 2, "iso_639_2B_code": "heb", "iso_639_2T_code": "heb", "iso_639_1_code": "he", "name": "Hebrew"},
        {"id": 3, "iso_639_2B_code": "abk", "iso_639_2T_code": "abk", "iso_639_1_code": "ab", "name": "Abkhazian"},
        {"id": 4, "iso_639_2B_code": "ace", "iso_639_2T_code": "ace", "iso_639_1_code": None, "name": "Achinese"},
        {"id": 5, "iso_639_2B_code": "tib", "iso_639_2T_code": "bod", "iso_639_1_code": None, "name": "Tibetan"},
    ],
    "TbRating": [{"id": 1, "name": 1, "value": 1}, {"id": 10, "name": 10, "value": 10}],
    "TbIdHonorific": [{"id": 2, "name": "Ph.D.", "description": "doctor"}],
    "TbGenre": [{"id": 1, "slug": "drama", "name": "Drama", "remark": None}],
    "TbMedia": [{"id": 1, "name": "dvd", "description": "A DVD"}],
    "TbWkWorkType": [
        {"id": 1, "name": "audio album", "remark": None, "isVideo": 0, "isAudio": 1, "isLive": 0, "isText": 0, "isStudy": 0},
        {"id": 12, "name": "video clip", "remark": "short", "isVideo": 1, "isAudio": 0, "isLive": 0, "isText": 0, "isStudy": 0},
        {"id": 15, "name": "video movie", "remark": None, "isVideo": 1, "isAudio": 0, "isLive": 0, "isText": 0, "isStudy": 1},
    ],
    "TbWkWork": [{"id": 3, "name": "Brazil", "typeId": 15}, {"id": 9, "name": "A clip", "typeId": 12}],
}


@pytest.fixture(name="admin_id")
def fixture_admin_id(engine: Engine) -> int:
    with Session(engine) as session:
        user = User(email=EMAIL, role=ROLE_ADMIN)
        session.add(user)
        session.commit()
        return user.id


def run_reference(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(LISTS), EMAIL, REFERENCE, dry_run=dry_run)


def became(engine: Engine, table: str) -> dict[int, tuple[str, str, int | None, str]]:
    """What became of the rows of an old table: id -> (state, the table of ours, the id there, the key)."""
    with Session(engine) as session:
        rows = session.scalars(select(LegacyRow).where(LegacyRow.source_table == table))
        return {row.source_id: (row.state, row.target_table, row.target_id, row.target_key) for row in rows}


@pytest.fixture(name="lists")
def fixture_lists(engine: Engine, admin_id: int) -> int:
    """The reference lists landed, for an admin."""
    assert import_mysql.import_mysql(engine, FakeSource(LISTS), EMAIL, LAND, dry_run=False) == 0
    return admin_id


@pytest.mark.usefixtures("lists")
def test_the_site_kinds_the_roles_and_the_ways_of_knowing_become_shared_rows(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_reference(engine) == 0
    with Session(engine) as session:
        kinds = {kind.name: kind for kind in session.scalars(select(ExternalKind))}
        assert (kinds["imdb_title_id"].label, kinds["imdb_title_id"].template, kinds["imdb_title_id"].remark) == (
            "imdb title id",
            "http://www.imdb.com/title/tt$external_id/",
            "",
        )
        assert kinds["linkedin_id"].remark == "of a person"
        roles = {role.slug: role for role in session.scalars(select(CreditRole))}
        assert (roles["movie_director"].name, roles["narrator"].description) == ("Movie Director", "Audio work narrator")
        way = session.scalars(select(EvidenceKind)).one()
        assert (way.name, way.description) == ("view_cinema", "Saw it in a movie theater")
        assert became(engine, "TbExternalType") == {
            1: (LEGACY_IMPORTED, "external_kinds", kinds["imdb_title_id"].id, ""),
            8: (LEGACY_IMPORTED, "external_kinds", kinds["linkedin_id"].id, ""),
        }
        assert became(engine, "TbWkWorkContribType")[13] == (LEGACY_IMPORTED, "credit_roles", roles["narrator"].id, "")
        assert became(engine, "TbAuthorization") == {15: (LEGACY_IMPORTED, "evidence_kinds", way.id, "")}
    out = capsys.readouterr().out
    assert "2 site kinds added, 0 site kinds already there, 2 credit roles added" in out


@pytest.mark.usefixtures("lists")
def test_every_language_is_a_language_of_ours(engine: Engine) -> None:
    with Session(engine) as session:
        before = {
            language.code: (language.name, language.script, language.position) for language in session.scalars(select(Language))
        }
    assert {"en", "he"} <= set(before)
    assert "ab" not in before
    assert run_reference(engine) == 0
    assert became(engine, "TbLanguage") == {
        1: (LEGACY_MERGED, "languages", None, "en"),
        2: (LEGACY_MERGED, "languages", None, "he"),
        # one with a two-letter code is known by it, as ours are; one without, by the three letters of its own name
        3: (LEGACY_IMPORTED, "languages", None, "ab"),
        4: (LEGACY_IMPORTED, "languages", None, "ace"),
        5: (LEGACY_IMPORTED, "languages", None, "bod"),
    }
    with Session(engine) as session:
        after = {language.code: language for language in session.scalars(select(Language))}
        assert set(after) == set(before) | {"ab", "ace", "bod"}
        # a language that was here is as it was, with the three-letter codes it lacked
        assert {code: (after[code].name, after[code].script, after[code].position) for code in before} == before
        assert (after["en"].iso_639_2b, after["he"].iso_639_2t) == ("eng", "heb")
        tibetan = after["bod"]
        assert (tibetan.name, tibetan.script, tibetan.iso_639_2b, tibetan.iso_639_2t) == ("Tibetan", "", "tib", "bod")
        # the new ones come after those that were here, each in a place of its own
        assert len({language.position for language in after.values()}) == len(after)
        assert min(after[code].position for code in ("ab", "ace", "bod")) > max(position for _, _, position in before.values())


def test_a_language_with_the_name_of_another_stops_the_stage(
    engine: Engine, admin_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    old = {
        "TbLanguage": [{"id": 7, "iso_639_2B_code": "enm", "iso_639_2T_code": "enm", "iso_639_1_code": None, "name": "English"}]
    }
    assert import_mysql.import_mysql(engine, FakeSource(old), EMAIL, LAND, dry_run=False) == 0
    assert import_mysql.import_mysql(engine, FakeSource(old), EMAIL, REFERENCE, dry_run=False) == 1
    assert "TbLanguage 7: English (enm) has the name of another language here" in capsys.readouterr().err
    assert admin_id


@pytest.mark.usefixtures("lists")
def test_a_rating_is_merged_into_the_number_it_is(engine: Engine) -> None:
    assert run_reference(engine) == 0
    assert became(engine, "TbRating") == {1: (LEGACY_MERGED, "", None, "rating 1"), 10: (LEGACY_MERGED, "", None, "rating 10")}


def test_a_rating_that_is_not_a_number_of_ours_stops_the_stage(
    engine: Engine, admin_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    old = {"TbRating": [{"id": 11, "name": 11, "value": 11}]}
    assert import_mysql.import_mysql(engine, FakeSource(old), EMAIL, LAND, dry_run=False) == 0
    assert import_mysql.import_mysql(engine, FakeSource(old), EMAIL, REFERENCE, dry_run=False) == 1
    assert "TbRating 11: 11 worth 11 is not a rating from 1 to 10" in capsys.readouterr().err
    assert became(engine, "TbRating") == {11: (LEGACY_LANDED, "", None, "")}
    assert admin_id


@pytest.mark.usefixtures("lists")
def test_genres_media_and_kinds_of_work_become_shared_rows_and_honorifics_wait(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_reference(engine) == 0
    with Session(engine) as session:
        genre = session.scalars(select(Genre)).one()
        assert (genre.slug, genre.name, genre.remark) == ("drama", "Drama", "")
        medium = session.scalars(select(MediaKind)).one()
        assert (medium.name, medium.description) == ("dvd", "A DVD")
        kinds = {kind.name: kind for kind in session.scalars(select(WorkKind))}
        assert sorted(kinds) == ["audio album", "video clip", "video movie"]
        movie, clip, album = kinds["video movie"], kinds["video clip"], kinds["audio album"]
        assert (movie.is_video, movie.is_audio, movie.is_study, clip.remark, album.is_audio) == (True, False, True, "short", True)
        assert became(engine, "TbGenre") == {1: (LEGACY_IMPORTED, "genres", genre.id, "")}
        assert became(engine, "TbMedia") == {1: (LEGACY_IMPORTED, "media_kinds", medium.id, "")}
        # every kind of work, whether a work is of it or not
        assert became(engine, "TbWkWorkType") == {
            1: (LEGACY_IMPORTED, "work_kinds", album.id, ""),
            12: (LEGACY_IMPORTED, "work_kinds", clip.id, ""),
            15: (LEGACY_IMPORTED, "work_kinds", movie.id, ""),
        }
    assert became(engine, "TbIdHonorific") == {2: (LEGACY_LANDED, "", None, "")}
    # and the works are no reference list
    assert {state for state, *_ in became(engine, "TbWkWork").values()} == {LEGACY_LANDED}
    assert (
        "1 genres added, 0 genres already there, 1 media added, 0 media already there, 3 kinds of work added"
        in capsys.readouterr().out
    )


@pytest.mark.usefixtures("lists")
def test_what_an_earlier_run_kept_as_landed_goes_to_its_table(engine: Engine) -> None:
    # as the stage left them before every row had to go to a table of ours
    with Session(engine) as session:
        for row in session.scalars(select(LegacyRow).where(LegacyRow.source_table.in_(("TbGenre", "TbMedia")))):
            row.state = LEGACY_KEPT
        for row in session.scalars(select(LegacyRow).where(LegacyRow.source_table == "TbLanguage")):
            code = row.data["iso_639_1_code"]
            row.state, row.target_table, row.target_key = (
                (LEGACY_MERGED, "languages", code) if code in ("en", "he") else (LEGACY_KEPT, "", "")
            )
        for row in session.scalars(select(LegacyRow).where(LegacyRow.source_table == "TbWkWorkType")):
            if row.source_id == 1:
                row.state = LEGACY_KEPT
            if row.source_id == 15:
                row.state, row.target_table, row.target_key = LEGACY_MERGED, "films", "video movie"
        session.commit()
    assert run_reference(engine) == 0
    for table in ("TbGenre", "TbMedia", "TbWkWorkType"):
        assert {state for state, *_ in became(engine, table).values()} == {LEGACY_IMPORTED}, table
    assert {target for _, target, *_ in became(engine, "TbWkWorkType").values()} == {"work_kinds"}
    assert [state for state, *_ in became(engine, "TbLanguage").values()] == [LEGACY_MERGED] * 2 + [LEGACY_IMPORTED] * 3
    with Session(engine) as session:
        assert session.get_one(Language, "en").iso_639_2t == "eng"
        assert session.scalar(select(func.count()).select_from(LegacyRow).where(LegacyRow.state == LEGACY_KEPT)) == 0


@pytest.mark.usefixtures("lists")
def test_a_row_that_is_there_already_keeps_its_id_and_what_it_says(engine: Engine) -> None:
    with Session(engine) as session:
        kind = ExternalKind(name="imdb_title_id", label="IMDb title", template="")
        role = CreditRole(slug="director", name="Movie Director", description="")
        session.add_all([kind, role])
        session.commit()
        kind_id, role_id = kind.id, role.id
    assert run_reference(engine) == 0
    with Session(engine) as session:
        kind = session.get_one(ExternalKind, kind_id)
        # what it said stays, what it left empty is filled
        assert (kind.label, kind.template) == ("IMDb title", "http://www.imdb.com/title/tt$external_id/")
        # found by its name, where what it is known by is another: that stays too
        role = session.get_one(CreditRole, role_id)
        assert (role.slug, role.description) == ("director", "Movie director")
        assert session.scalar(select(func.count()).select_from(ExternalKind)) == 2
        assert session.scalar(select(func.count()).select_from(CreditRole)) == 2
    assert became(engine, "TbExternalType")[1] == (LEGACY_MERGED, "external_kinds", kind_id, "")
    assert became(engine, "TbWkWorkContribType")[6] == (LEGACY_MERGED, "credit_roles", role_id, "")


@pytest.mark.usefixtures("lists")
def test_the_reference_lists_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_reference(engine) == 0
    tables = [name for name in LISTS if name != "TbWkWork"]
    first = {name: became(engine, name) for name in tables}
    capsys.readouterr()
    assert run_reference(engine) == 0
    assert {name: became(engine, name) for name in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ExternalKind)) == 2
        assert session.scalar(select(func.count()).select_from(CreditRole)) == 2
        assert session.scalar(select(func.count()).select_from(EvidenceKind)) == 1
    assert "0 site kinds added, 0 site kinds already there" in capsys.readouterr().out


@pytest.mark.usefixtures("lists")
def test_a_dry_run_of_the_reference_lists_keeps_nothing(engine: Engine) -> None:
    assert run_reference(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ExternalKind)) == 0
    assert {state for state, *_ in became(engine, "TbLanguage").values()} == {LEGACY_LANDED}


def test_only_an_admin_brings_the_reference_lists(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(LISTS), EMAIL, LAND, dry_run=False) == 0
    assert run_reference(engine) == 1
    assert f"{EMAIL} is not an admin" in capsys.readouterr().err
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ExternalKind)) == 0
    assert owner_id


def test_what_landed_of_a_blob_stays_when_the_images_nothing_shows_go(app: webtest.TestApp, engine: Engine) -> None:
    land_for_alice(app, engine)
    with Session(engine) as session:
        before = sorted(session.scalars(select(Image.filename)))
    assert before == ["mysql-TbImage-4-origData.png", "mysql-TbImage-4-smallData.jpg"]
    # a change and a delete both drop the images nothing shows
    added = app.post_json("/api/organizations", {"name": "ACME"}).json
    app.put_json(f"/api/organizations/{added['id']}", {"name": "ACME Ltd"})
    app.delete(f"/api/organizations/{added['id']}")
    with Session(engine) as session:
        assert sorted(session.scalars(select(Image.filename))) == before


# ─── stage 4: organizations and logos ────────────────────────────────────────


def old_organization(source_id: int, name: str, slug: str, image: int, **more: Any) -> dict[str, Any]:
    """A row of TbOrganization: with a website, and nothing else unless said."""
    row = {
        "id": source_id,
        "name": name,
        "slug": slug,
        "remark": None,
        "url": f"http://www.{slug}.com",
        "imageId": image,
        "fromDate": None,
    }
    return {**row, "funcTeaching": 0, "funcConsulting": 0, "funcCertification": 0, **more}


# old organizations, each with a logo; two share one, and one logo is of no organization
FIRMS: dict[str, list[dict[str, Any]]] = {
    "TbOrganization": [
        old_organization(1, "Acme", "acme", 1, remark="makes anvils", fromDate="2001-02-03", funcTeaching=1),
        old_organization(2, "Bolt", "bolt", 2, funcConsulting=1),
        old_organization(3, "Hebrew University", "huji", 3),
        old_organization(4, "Bolt Training", "bolt-training", 2, funcTeaching=1, funcCertification=1),
        old_organization(105, "AWS Solutions Architect - Associate Level", "aws-sol", 5),
    ],
    "TbImage": [{"id": n, "name": f"logo {n}", "origData": PNG + bytes([n])} for n in (1, 2, 3, 5, 9)],
}


def run_organizations(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(FIRMS), EMAIL, ORGANIZATIONS, dry_run=dry_run)


@pytest.fixture(name="firms")
def fixture_firms(engine: Engine, owner_id: int) -> dict[str, int]:
    """
    The old organizations landed, and ours: Acme, found by its name, with
    nothing but a logo; Bolt, found by the old id it keeps, with a website
    and a relation of its own; the university, found by its old slug, with
    no logo; the training firm, with nothing; and the certification the
    fifth is. Their ids, by name.
    """
    assert import_mysql.import_mysql(engine, FakeSource(FIRMS), EMAIL, LAND, dry_run=False) == 0
    with Session(engine) as session:
        logos = [
            Image(owner_id=owner_id, filename=f"{name}.svg", content_type="image/svg+xml", sha256=name * 16)
            for name in ("acme", "bolt", "amzn")
        ]
        session.add_all(logos)
        session.flush()
        worked = RelationType(owner_id=owner_id, name="Worked there")
        rows = [
            Organization(owner_id=owner_id, name="ACME ", image_id=logos[0].id),
            Organization(
                owner_id=owner_id,
                name="Bolt Ltd",
                website="https://bolt.example",
                details={"id": 2, "slug": "bolt-ltd"},
                image_id=logos[1].id,
                relations=[worked],
            ),
            Organization(
                owner_id=owner_id, name="Hebrew University of Jerusalem", remark="in Jerusalem", details={"slug": "huji"}
            ),
            Organization(owner_id=owner_id, name="Bolt Training"),
            Organization(owner_id=owner_id, name="Amazon Web Services", image_id=logos[2].id),
        ]
        session.add_all(rows)
        session.flush()
        certification = Certification(
            owner_id=owner_id, name="AWS Certified Solutions Architect - Associate", organization_id=rows[4].id
        )
        session.add(certification)
        session.commit()
        return {
            **{row.name: row.id for row in rows},
            "certification": certification.id,
            **{logo.filename: logo.id for logo in logos},
        }


def test_an_old_organization_is_merged_into_ours_which_gets_only_what_it_lacks(
    engine: Engine, firms: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_organizations(engine) == 0
    assert became(engine, "TbOrganization") == {
        1: (LEGACY_MERGED, "organizations", firms["ACME "], ""),
        2: (LEGACY_MERGED, "organizations", firms["Bolt Ltd"], ""),
        3: (LEGACY_MERGED, "organizations", firms["Hebrew University of Jerusalem"], ""),
        4: (LEGACY_MERGED, "organizations", firms["Bolt Training"], ""),
        105: (LEGACY_MERGED, "certifications", firms["certification"], ""),
    }
    with Session(engine) as session:
        acme = session.get_one(Organization, firms["ACME "])
        assert (acme.name, acme.website, acme.remark) == ("ACME ", "http://www.acme.com", "makes anvils")
        assert acme.details == {"id": 1, "slug": "acme", "old_url": "http://www.acme.com", "from_date": "2001-02-03"}
        assert [relation.name for relation in acme.relations] == ["Teaching"]
        # what ours says stays: its website, its slug, its relations
        bolt = session.get_one(Organization, firms["Bolt Ltd"])
        assert (bolt.website, bolt.details) == (
            "https://bolt.example",
            {"id": 2, "slug": "bolt-ltd", "old_url": "http://www.bolt.com"},
        )
        assert [relation.name for relation in bolt.relations] == ["Worked there"]
        university = session.get_one(Organization, firms["Hebrew University of Jerusalem"])
        assert (university.remark, university.details["id"]) == ("in Jerusalem", 3)
        training = session.get_one(Organization, firms["Bolt Training"])
        assert sorted(relation.name for relation in training.relations) == ["Certification", "Teaching"]
        assert session.scalar(select(func.count()).select_from(Organization)) == 5
        assert sorted(session.scalars(select(RelationType.name))) == ["Certification", "Teaching", "Worked there"]
    out = capsys.readouterr().out
    assert "4 organizations merged, 1 certifications merged, 17 fields filled" in out
    assert "    Bolt Ltd: its relations (Worked there) are kept, the old database also says Consulting" in out
    assert (
        "    ACME : filled website, remark, details.id, details.slug, details.old_url, details.from_date, relation Teaching"
        in out
    )


def test_an_old_logo_is_merged_into_the_logo_its_organization_has(
    engine: Engine, firms: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_organizations(engine) == 0
    assert became(engine, "TbImage") == {
        1: (LEGACY_MERGED, "images", firms["acme.svg"], ""),
        # of two organizations: the logo of the one that has one
        2: (LEGACY_MERGED, "images", firms["bolt.svg"], ""),
        # its organization has no logo: it waits to be traced
        3: (LEGACY_LANDED, "", None, ""),
        # the logo of a certification: its issuer's
        5: (LEGACY_MERGED, "images", firms["amzn.svg"], ""),
        # of no organization
        9: (LEGACY_KEPT, "", None, ""),
    }
    out = capsys.readouterr().out
    assert "3 logos merged, 1 logos waiting to be traced, 1 logos of no organization kept as landed" in out
    assert "    Hebrew University of Jerusalem has no logo: the old one (logo 3) waits to be traced into an SVG" in out
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Organization).where(Organization.image_id.is_(None))) == 2


@pytest.mark.usefixtures("firms")
def test_the_organizations_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_organizations(engine) == 0
    first = (became(engine, "TbOrganization"), became(engine, "TbImage"))
    with Session(engine) as session:
        before = [
            (o.website, o.remark, o.details, sorted(r.name for r in o.relations))
            for o in session.scalars(select(Organization).order_by(Organization.id))
        ]
    capsys.readouterr()
    assert run_organizations(engine) == 0
    assert (became(engine, "TbOrganization"), became(engine, "TbImage")) == first
    with Session(engine) as session:
        assert before == [
            (o.website, o.remark, o.details, sorted(r.name for r in o.relations))
            for o in session.scalars(select(Organization).order_by(Organization.id))
        ]
    assert (
        "0 organizations merged, 0 certifications merged, 0 fields filled, 0 logos merged, 1 logos waiting to be traced"
        in capsys.readouterr().out
    )


def test_an_old_organization_that_is_none_of_ours_stops_the_stage(
    engine: Engine, firms: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(engine) as session:
        session.delete(session.get_one(Organization, firms["Bolt Training"]))
        session.commit()
    assert run_organizations(engine) == 1
    assert "TbOrganization 4 (Bolt Training) is none of the organizations here: match it by hand first" in capsys.readouterr().err
    assert {state for state, *_ in became(engine, "TbOrganization").values()} == {LEGACY_LANDED}
    with Session(engine) as session:
        assert session.get_one(Organization, firms["ACME "]).website == ""


def test_a_dry_run_of_the_organizations_says_what_it_would_fill_and_fills_nothing(
    engine: Engine, firms: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_organizations(engine, dry_run=True) == 0
    assert "    ACME : filled website" in capsys.readouterr().out
    with Session(engine) as session:
        assert session.get_one(Organization, firms["ACME "]).website == ""
    assert {state for state, *_ in became(engine, "TbOrganization").values()} == {LEGACY_LANDED}


# ─── stage 5: people ─────────────────────────────────────────────────────────

PEOPLE = [stage for stage in import_mysql.STAGES if stage.flag == "people"]


def old_person(source_id: int, first: str | None, surname: str | None, **more: Any) -> dict[str, Any]:
    """A row of TbIdPerson: a first name and a surname, and nothing else unless said."""
    return {
        "id": source_id,
        "honorificId": None,
        "firstname": first,
        "surname": surname,
        "othername": None,
        "ordinal": None,
        "remark": None,
        **more,
    }


# old people: the account's own, one who is here, one who is new with a surname of two words, two of one name, and friends
FOLK: dict[str, list[dict[str, Any]]] = {
    "TbIdHonorific": [
        {"id": 1, "name": "", "description": "no honorific"},
        {"id": 3, "name": "Prof.", "description": "Professor"},
    ],
    "TbExternalType": [
        {
            "id": 7,
            "name": "imdb_person_id",
            "remark": None,
            "idname": "imdb person id",
            "template": "http://www.imdb.com/name/nm$external_id/",
        },
        {"id": 9, "name": "blog_url", "remark": None, "idname": "blog url", "template": "$external_id"},
    ],
    "TbIdPerson": [
        old_person(1, "Dana", "Levi", remark="thats me!"),
        old_person(2, "Terry", "Gilliam", honorificId=3, ordinal=1, remark="Python"),
        old_person(3, "Brian", "De Palma", honorificId=1),
        old_person(14, "George", "Miller", ordinal=1),
        old_person(15, "George", "Miller", ordinal=2),
        old_person(16, None, None, remark="the guide at the Louvre"),
    ],
    "TbIdGrp": [{"id": 1, "name": "friends"}],
    "TbIdGrpPerson": [
        {"id": 1, "personId": 2, "groupId": 1},
        {"id": 2, "personId": 3, "groupId": 1},
        {"id": 3, "personId": 1, "groupId": 1},
    ],
    "TbIdPersonExternal": [
        {"id": 1, "externalCode": "0000416", "externalId": 7, "personId": 2, "checkedDate": "2014-10-15 02:48:52"},
        {"id": 2, "externalCode": "http://dana.example", "externalId": 9, "personId": 1, "checkedDate": None},
    ],
}


def run_people(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(FOLK), EMAIL, PEOPLE, dry_run=dry_run)


@pytest.fixture(name="folk")
def fixture_folk(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old people landed with the reference lists brought, and ours: the account's own person and Terry Gilliam. Their ids."""
    assert import_mysql.import_mysql(engine, FakeSource(FOLK), EMAIL, [*LAND, *REFERENCE], dry_run=False) == 0
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        terry = Person(owner_id=admin_id, first_name="Terry", surname="Gilliam", description="a director")
        session.add_all([me, terry])
        session.commit()
        return {"me": me.id, "terry": terry.id}


def test_an_old_person_is_one_of_ours_or_a_new_one(
    engine: Engine, folk: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_people(engine) == 0
    what = became(engine, "TbIdPerson")
    assert what[1] == (LEGACY_MERGED, "people", folk["me"], "")
    assert what[2] == (LEGACY_MERGED, "people", folk["terry"], "")
    assert {state for state, *_ in [what[n] for n in (3, 14, 15, 16)]} == {LEGACY_IMPORTED}
    with Session(engine) as session:
        # ours keeps what it says and gets what it lacks
        terry = session.get_one(Person, folk["terry"])
        assert (terry.honorific, terry.ordinal, terry.description) == ("Prof.", 1, "a director")
        me = session.get_one(Person, folk["me"])
        assert (me.is_self, me.description) == (True, "thats me!")
        # a new one has their name in its parts as ours are: a surname of two words hyphenated
        brian = session.get_one(Person, what[3][2])
        assert (brian.honorific, brian.first_name, brian.middle_name, brian.surname) == ("", "Brian", "", "De-Palma")
        # two of one name stay two, each told by which it is
        millers = [session.get_one(Person, what[n][2]) for n in (14, 15)]
        assert [(miller.name, miller.ordinal) for miller in millers] == [("George Miller", 1), ("George Miller", 2)]
        # one with no name goes by what is said of them
        guide = session.get_one(Person, what[16][2])
        assert (guide.first_name, guide.name) == ("", "the guide at the Louvre")
        assert session.scalar(select(func.count()).select_from(Person)) == 6
    out = capsys.readouterr().out
    assert (
        "4 people added, 2 people already there, 2 friends added, 1 friends already there, 2 ids on other sites added, 2 honorifics merged"
        in out
    )
    assert "    Prof. Terry Gilliam: filled honorific, ordinal" in out
    assert became(engine, "TbIdHonorific") == {
        1: (LEGACY_MERGED, "people", None, "honorific"),
        3: (LEGACY_MERGED, "people", None, "honorific Prof."),
    }


def test_the_members_of_the_group_of_friends_are_friends_of_the_account(engine: Engine, folk: dict[str, int]) -> None:
    with Session(engine) as session:
        kind = PersonRelationType(owner_id=session.get_one(Person, folk["me"]).owner_id, name="Friend of")
        session.add(kind)
        session.flush()
        # Terry is a friend already
        there = PersonRelation(person_id=folk["terry"], relation_type_id=kind.id, other_id=folk["me"])
        session.add(there)
        session.commit()
        kind_id, there_id = kind.id, there.id
    assert run_people(engine) == 0
    assert became(engine, "TbIdGrp") == {1: (LEGACY_MERGED, "person_relation_types", kind_id, "")}
    what = became(engine, "TbIdGrpPerson")
    assert what[1] == (LEGACY_MERGED, "person_relations", there_id, "")
    assert what[2][:2] == (LEGACY_IMPORTED, "person_relations")
    # the account's own person is in the group too: they are who the others are friends of
    assert what[3] == (LEGACY_MERGED, "people", folk["me"], "")
    with Session(engine) as session:
        brian = session.get_one(Person, became(engine, "TbIdPerson")[3][2])
        assert [(relation.relation_type.name, relation.other_id) for relation in brian.relations] == [("Friend of", folk["me"])]
        assert session.scalar(select(func.count()).select_from(PersonRelation)) == 2


def test_the_ids_on_other_sites_are_of_their_person_and_their_kind(engine: Engine, folk: dict[str, int]) -> None:
    assert run_people(engine) == 0
    with Session(engine) as session:
        [imdb] = session.get_one(Person, folk["terry"]).external_ids
        assert (imdb.kind.name, imdb.code, imdb.url, str(imdb.checked_at)) == (
            "imdb_person_id",
            "0000416",
            "http://www.imdb.com/name/nm0000416/",
            "2014-10-15 02:48:52",
        )
        [blog] = session.get_one(Person, folk["me"]).external_ids
        assert (blog.url, blog.checked_at, blog.owner_id) == ("http://dana.example", None, imdb.owner_id)
        assert became(engine, "TbIdPersonExternal") == {
            1: (LEGACY_IMPORTED, "external_ids", imdb.id, ""),
            2: (LEGACY_IMPORTED, "external_ids", blog.id, ""),
        }


@pytest.mark.usefixtures("folk")
def test_the_people_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_people(engine) == 0
    tables = ("TbIdPerson", "TbIdGrp", "TbIdGrpPerson", "TbIdPersonExternal", "TbIdHonorific")
    first = {table: became(engine, table) for table in tables}
    capsys.readouterr()
    assert run_people(engine) == 0
    assert {table: became(engine, table) for table in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Person)) == 6
        assert session.scalar(select(func.count()).select_from(ExternalId)) == 2
        assert session.scalar(select(func.count()).select_from(PersonRelation)) == 2
    assert (
        "0 people added, 0 people already there, 0 friends added, 0 friends already there, 0 ids on other sites added"
        in capsys.readouterr().out
    )


def test_a_name_two_people_here_have_stops_the_stage(
    engine: Engine, folk: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(engine) as session:
        owner = session.get_one(Person, folk["me"]).owner_id
        session.add(Person(owner_id=owner, first_name="Terry", surname="Gilliam", description="another"))
        # and a name one here has and two there have
        session.add(Person(owner_id=owner, first_name="George", surname="Miller"))
        session.commit()
    assert run_people(engine) == 1
    err = capsys.readouterr().err
    assert "settle by hand" in err
    assert "2 (terry gilliam: 2 here, 1 there); 14 (george miller: 1 here, 2 there); 15 (george miller: 1 here, 2 there)" in err
    assert {state for state, *_ in became(engine, "TbIdPerson").values()} == {LEGACY_LANDED}
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Person)) == 4


def test_a_dry_run_of_the_people_adds_no_one(engine: Engine, folk: dict[str, int]) -> None:
    assert run_people(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Person)) == 2
        assert session.get_one(Person, folk["terry"]).honorific == ""
        assert session.scalar(select(func.count()).select_from(ExternalId)) == 0


def test_a_person_says_their_ids_on_other_sites_and_which_of_a_name_they_are(app: webtest.TestApp) -> None:
    sign_in(app)
    added = app.post_json("/api/people", {"first_name": "George", "surname": "Miller", "ordinal": 2}).json
    assert (added["ordinal"], added["external_ids"]) == (2, [])
    # not sent, it stays; sent empty, it goes
    assert app.put_json(f"/api/people/{added['id']}", {"first_name": "George", "surname": "Miller"}).json["ordinal"] == 2
    assert (
        app.put_json(f"/api/people/{added['id']}", {"first_name": "George", "surname": "Miller", "ordinal": ""}).json["ordinal"]
        is None
    )


# ─── stage 6: locations and devices ──────────────────────────────────────────

WHERE = [stage for stage in import_mysql.STAGES if stage.flag == "locations"]

SPOTS: dict[str, list[dict[str, Any]]] = {
    "TbLocation": [
        {"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1},
        {"id": 3, "slug": "night-walk", "name": "Night walk", "remark": None, "isVideo": 0},
        {"id": 16, "slug": "lev-cinema-telaviv", "name": "Lev cinema, tel-aviv", "remark": "the small one", "isVideo": 1},
    ],
    "TbDevice": [
        {
            "id": 5,
            "slug": "laptop",
            "name": "Laptop",
            "description": "my laptop",
            "isVideo": 1,
            "isAudio": 1,
            "isText": 1,
            "isBrowser": 1,
        },
        {
            "id": 19,
            "slug": "vhs",
            "name": "VHS",
            "description": "my old VHS tape player",
            "isVideo": 1,
            "isAudio": 0,
            "isText": 0,
            "isBrowser": 0,
        },
    ],
}


def run_locations(engine: Engine) -> int:
    return import_mysql.import_mysql(engine, FakeSource(SPOTS), EMAIL, WHERE, dry_run=False)


@pytest.fixture(name="spots")
def fixture_spots(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old locations and devices landed, and ours: Home, Night Walks, and a laptop that says what it is. Their ids."""
    assert import_mysql.import_mysql(engine, FakeSource(SPOTS), EMAIL, LAND, dry_run=False) == 0
    with Session(engine) as session:
        home = Location(owner_id=admin_id, name="home")
        walks = Location(owner_id=admin_id, name="Night Walks", description="around the block")
        laptop = Device(owner_id=admin_id, name="Laptop", description="Laptop computer system")
        session.add_all([home, walks, laptop])
        session.commit()
        return {"home": home.id, "walks": walks.id, "laptop": laptop.id}


def test_an_old_location_or_device_is_the_one_of_its_name_or_a_new_one(
    engine: Engine, spots: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_locations(engine) == 0
    where = became(engine, "TbLocation")
    assert where[2] == (LEGACY_MERGED, "locations", spots["home"], "")
    # one of another name here, by hand
    assert where[3] == (LEGACY_MERGED, "locations", spots["walks"], "")
    assert where[16][:2] == (LEGACY_IMPORTED, "locations")
    what = became(engine, "TbDevice")
    assert what[5] == (LEGACY_MERGED, "devices", spots["laptop"], "")
    assert what[19][:2] == (LEGACY_IMPORTED, "devices")
    with Session(engine) as session:
        # ours keeps its name and what it says, and gets what it lacks
        home = session.get_one(Location, spots["home"])
        assert (home.name, home.slug, home.is_video) == ("home", "home", True)
        walks = session.get_one(Location, spots["walks"])
        assert (walks.name, walks.description, walks.slug, walks.is_video) == (
            "Night Walks",
            "around the block",
            "night-walk",
            False,
        )
        lev = session.get_one(Location, where[16][2])
        assert (lev.name, lev.description, lev.slug, lev.is_video) == (
            "Lev cinema, tel-aviv",
            "the small one",
            "lev-cinema-telaviv",
            True,
        )
        laptop = session.get_one(Device, spots["laptop"])
        assert (laptop.description, laptop.slug) == ("Laptop computer system", "laptop")
        assert (laptop.is_video, laptop.is_audio, laptop.is_text, laptop.is_browser) == (True, True, True, True)
        vhs = session.get_one(Device, what[19][2])
        assert (vhs.name, vhs.description, vhs.slug, vhs.is_video, vhs.is_audio) == (
            "VHS",
            "my old VHS tape player",
            "vhs",
            True,
            False,
        )
    out = capsys.readouterr().out
    assert (
        "--locations: 1 locations added, 2 locations already there, 0 locations joined, 1 devices added, 1 devices already there"
        in out
    )
    assert "    Night walk is Night Walks here" in out


@pytest.mark.usefixtures("spots")
def test_the_locations_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_locations(engine) == 0
    first = {table: became(engine, table) for table in SPOTS}
    capsys.readouterr()
    assert run_locations(engine) == 0
    assert {table: became(engine, table) for table in SPOTS} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Location)) == 3
        assert session.scalar(select(func.count()).select_from(Device)) == 2
    assert (
        "0 locations added, 0 locations already there, 0 locations joined, 0 devices added, 0 devices already there"
        in capsys.readouterr().out
    )


def test_a_location_by_hand_that_is_not_here_stops_the_stage(
    engine: Engine, spots: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(engine) as session:
        session.delete(session.get_one(Location, spots["walks"]))
        session.commit()
    assert run_locations(engine) == 1
    assert "TbLocation 3 is Night Walks by hand, and there is none of that name here" in capsys.readouterr().err


def test_a_row_says_where_by_a_location_or_by_its_name(app: webtest.TestApp, engine: Engine) -> None:
    sign_in(app)
    home = app.post_json("/api/locations", {"name": "Home", "is_video": True}, status=201).json
    assert (home["name"], home["is_video"], home["slug"], home["count"]) == ("Home", True, "", 0)
    course = app.post_json("/api/audio-courses", {"name": "Greeks", "location_id": home["id"]}, status=201).json
    assert (course["location"], course["listened_at"]) == ({"id": home["id"], "name": "Home"}, "Home")
    # by its name, as an import says it: the one there is, or a new one
    again = app.put_json(f"/api/audio-courses/{course['id']}", {"name": "Greeks", "listened_at": "Night Walks"}).json
    assert again["location"]["name"] == "Night Walks"
    assert [(row["name"], row["count"]) for row in app.get("/api/locations").json] == [("Home", 0), ("Night Walks", 1)]
    # one that rows are at stays
    app.delete(f"/api/locations/{again['location']['id']}", status=409)
    app.delete(f"/api/locations/{home['id']}", status=204)
    with Session(engine) as session:
        assert session.scalars(select(AudioCourse)).one().location_id == again["location"]["id"]


def test_a_location_added_before_the_hand_said_whose_it_is_joins_ours(
    engine: Engine, spots: dict[str, int], admin_id: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert spots
    assert run_locations(engine) == 0
    lev_id = became(engine, "TbLocation")[16][2]
    with Session(engine) as session:
        ours = Location(owner_id=admin_id, name="Lev")
        session.add_all([ours, AudioCourse(owner_id=admin_id, name="Greeks", location_id=lev_id)])
        session.commit()
        ours_id = ours.id
    capsys.readouterr()
    monkeypatch.setitem(legacy.LOCATIONS_BY_HAND, 16, "Lev")
    assert run_locations(engine) == 0
    assert became(engine, "TbLocation")[16] == (LEGACY_MERGED, "locations", ours_id, "")
    with Session(engine) as session:
        assert session.get(Location, lev_id) is None
        lev = session.get_one(Location, ours_id)
        # ours keeps its name, gets what the other said, and has its rows
        assert (lev.name, lev.description, lev.slug, lev.is_video) == ("Lev", "the small one", "lev-cinema-telaviv", True)
        assert session.scalars(select(AudioCourse)).one().location_id == ours_id
    out = capsys.readouterr().out
    assert "1 locations joined" in out
    assert "    Lev cinema, tel-aviv is Lev here" in out
    assert run_locations(engine) == 0
    assert "0 locations joined" in capsys.readouterr().out


# ─── stage 7: films ──────────────────────────────────────────────────────────

FILMS = [stage for stage in import_mysql.STAGES if stage.flag == "films"]
BEFORE_FILMS = [stage for stage in import_mysql.STAGES if stage.flag in ("land", "reference", "people", "locations")]


def old_work(source_id: int, name: str, **more: Any) -> dict[str, Any]:
    """A row of TbWkWork that is a film, two hours long, and nothing else unless said."""
    row = {
        "id": source_id,
        "name": name,
        "alternateName": None,
        "remark": None,
        "tagGrpId": None,
        "length": "7200.00",
        "size": None,
    }
    row |= {"chapters": None, "typeId": 15, "languageId": None, "tickets": None, "nameCheckedDate": None}
    return row | {"updatedLengthDate": None, "updatedSizeDate": None, "updatedAliasesDate": None} | more


def old_view(source_id: int, work: int, ended: str | None, **more: Any) -> dict[str, Any]:
    """A row of TbWkWorkView: a viewing at home on the laptop."""
    row: dict[str, Any] = {"id": source_id, "startViewDate": None, "endViewDate": ended, "locationId": 2, "deviceId": 5}
    row |= {"workId": work, "remark": None, "langId": None, "todo": None}
    return row | more


# old films: Heat, here already by its IMDb id, seen twice and reviewed once; Fresh, new, seen once in a cinema with
# company; Contact, seen once at a time not known and reviewed twice; and a book, which is no film
REEL: dict[str, list[dict[str, Any]]] = {
    "TbWkWorkType": [
        {"id": 11, "name": "text book", "remark": None, "isVideo": 0, "isAudio": 0, "isLive": 0, "isText": 1, "isStudy": 0},
        {"id": 15, "name": "video movie", "remark": None, "isVideo": 1, "isAudio": 0, "isLive": 0, "isText": 0, "isStudy": 0},
    ],
    "TbExternalType": [
        {
            "id": 1,
            "name": "imdb_title_id",
            "remark": None,
            "idname": "imdb title id",
            "template": "http://www.imdb.com/title/tt$external_id",
        }
    ],
    "TbWkWorkContribType": [{"id": 3, "slug": "director", "name": "Movie Director", "description": "Directed a movie"}],
    "TbAuthorization": [{"id": 15, "name": "view_cinema", "description": "Saw it in a movie theater"}],
    "TbLanguage": [{"id": 144, "name": "Russian", "iso_639_2B_code": "rus", "iso_639_2T_code": "rus", "iso_639_1_code": "ru"}],
    "TbIdHonorific": [],
    "TbIdPerson": [old_person(1, "Dana", "Levi"), old_person(2, "Michael", "Mann"), old_person(3, "Adel", None)],
    "TbLocation": [{"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1}],
    "TbDevice": [
        {"id": 5, "slug": "laptop", "name": "Laptop", "description": "", "isVideo": 1, "isAudio": 1, "isText": 1, "isBrowser": 1}
    ],
    "TbWkWork": [
        old_work(10, "Heat", length="10200.00"),
        old_work(11, "Fresh", tickets=2),
        old_work(12, "Contact", length=None),
        old_work(13, "Dune", typeId=11),
    ],
    "TbWkWorkExternal": [
        {"id": 1, "externalCode": "0113277", "externalId": 1, "workId": 10},
        {"id": 2, "externalCode": "0109842", "externalId": 1, "workId": 11},
        {"id": 3, "externalCode": "0118884", "externalId": 1, "workId": 12},
    ],
    "TbWkWorkAlias": [{"id": 1, "name": "Heat - La sfida", "workId": 10}, {"id": 2, "name": "Dune (French)", "workId": 13}],
    "TbWkWorkContrib": [
        {"id": 1, "workId": 10, "organizationId": None, "personId": 2, "typeId": 3, "checkedDate": "2014-06-28 05:55:20"},
        {"id": 2, "workId": 11, "organizationId": None, "personId": 2, "typeId": 3, "checkedDate": None},
    ],
    "TbWkWorkAuthorization": [{"id": 1, "authorizationId": 15, "workId": 11}],
    "TbWkWorkView": [
        old_view(1, 10, None),
        old_view(2, 10, "2010-07-01 22:30:00"),
        old_view(3, 11, "2012-01-15 23:00:00", remark="in Russian", langId=144),
        old_view(4, 12, "1970-01-01 02:00:00"),
        old_view(5, 13, "2011-01-01 10:00:00"),
    ],
    "TbWkWorkViewPerson": [
        {"id": 1, "viewId": 1, "viewerId": 1},
        {"id": 2, "viewId": 2, "viewerId": 1},
        {"id": 3, "viewId": 3, "viewerId": 1},
        {"id": 4, "viewId": 3, "viewerId": 3},
        {"id": 5, "viewId": 5, "viewerId": 1},
    ],
    "TbWkWorkReview": [
        {"id": 1, "ratingId": 9, "review": "Great", "reviewDate": "2010-07-02 00:10:00", "workId": 10, "reviewerId": 1},
        {"id": 2, "ratingId": 7, "review": "Good", "reviewDate": "1970-01-01 02:00:00", "workId": 12, "reviewerId": 1},
        {"id": 3, "ratingId": 8, "review": "Better", "reviewDate": "2015-03-03 12:00:00", "workId": 12, "reviewerId": 1},
        {"id": 4, "ratingId": 6, "review": "A book", "reviewDate": "2015-03-03 12:00:00", "workId": 13, "reviewerId": 1},
    ],
}


def run_films(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(REEL), EMAIL, FILMS, dry_run=dry_run)


@pytest.fixture(name="reel")
def fixture_reel(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old films landed with all they point to brought, and ours: the account's own person, and Heat. Their ids."""
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        heat = Film(name="Heat", kind="film", imdb_id="tt0113277", directors="M. Mann")
        session.add_all([me, heat])
        session.commit()
        ids = {"me": me.id, "heat": heat.id}
    assert import_mysql.import_mysql(engine, FakeSource(REEL), EMAIL, BEFORE_FILMS, dry_run=False) == 0
    return ids


def watches_of(session: Session, film_id: int | None) -> list[FilmWatch]:
    return list(session.scalars(select(FilmWatch).where(FilmWatch.film_id == film_id).order_by(FilmWatch.id)))


def test_the_films_are_films_here_by_their_imdb_id(
    engine: Engine, reel: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_films(engine) == 0
    works = became(engine, "TbWkWork")
    assert works[10] == (LEGACY_MERGED, "films", reel["heat"], "")
    assert works[11][:2] == works[12][:2] == (LEGACY_IMPORTED, "films")
    # a book is no film: it waits for its own stage, with all that is of it
    assert works[13][0] == LEGACY_LANDED
    assert became(engine, "TbWkWorkAlias")[2][0] == became(engine, "TbWkWorkView")[5][0] == LEGACY_LANDED
    assert became(engine, "TbWkWorkReview")[4][0] == became(engine, "TbWkWorkViewPerson")[5][0] == LEGACY_LANDED
    assert became(engine, "TbWkWorkExternal") == {
        1: (LEGACY_MERGED, "films", reel["heat"], "imdb_id"),
        2: (LEGACY_MERGED, "films", works[11][2], "imdb_id"),
        3: (LEGACY_MERGED, "films", works[12][2], "imdb_id"),
    }
    with Session(engine) as session:
        heat = session.get_one(Film, reel["heat"])
        # ours keeps what it says and gets how long it runs; its other title is a row
        assert (heat.name, heat.directors, heat.minutes, [t.title for t in heat.titles]) == (
            "Heat",
            "M. Mann",
            170,
            ["Heat - La sfida"],
        )
        fresh = session.get_one(Film, works[11][2])
        assert (fresh.name, fresh.kind, fresh.imdb_id, fresh.minutes, fresh.directors) == (
            "Fresh",
            "film",
            "tt0109842",
            120,
            "Michael Mann",
        )
        assert session.get_one(Film, works[12][2]).minutes is None
        # who directed is a credit of the person, who is a Film Director by profession
        mann = session.scalars(select(Person).where(Person.surname == "Mann")).one()
        assert sorted((c.film_id, c.role.name, str(c.checked_at)) for c in mann.credits) == sorted(
            [(heat.id, "Movie Director", "2014-06-28 05:55:20"), (fresh.id, "Movie Director", "None")]
        )
        assert [t.name for t in mann.types] == ["Film Director"]
        [known] = session.scalars(select(Evidence)).all()
        assert (known.film_id, known.kind.name, known.owner_id) == (fresh.id, "view_cinema", mann.owner_id)
    out = capsys.readouterr().out
    assert "2 films added, 1 films already there, 3 IMDb ids merged, 1 other titles added, 0 other titles already there" in out
    assert "2 credits added, 1 people made Film Directors, 1 films given their directors, 1 ways of knowing added" in out


def test_a_viewing_is_a_watch_and_a_review_is_of_the_watch_it_was_written_after(engine: Engine, reel: dict[str, int]) -> None:
    assert run_films(engine) == 0
    works, views = became(engine, "TbWkWork"), became(engine, "TbWkWorkView")
    with Session(engine) as session:
        early, late = watches_of(session, reel["heat"])
        # a viewing with no time has no date; the clock's time in Israel is kept in UTC
        assert (early.date_utcz, early.date_timezone, early.rating, early.review) == (None, "", None, "")
        assert (str(late.date_utcz), late.date_timezone) == ("2010-07-01 19:30:00", "Asia/Jerusalem")
        # the review, written that night, is of the watch before it
        assert (late.rating, late.review, str(late.reviewed_utcz)) == (9, "Great", "2010-07-01 21:10:00")
        assert (late.watched_at, late.device and late.device.name, late.status) == ("Home", "Laptop", "done")
        [fresh] = watches_of(session, works[11][2])
        assert (fresh.remark, fresh.language, fresh.tickets, [p.first_name for p in fresh.people]) == (
            "in Russian",
            "ru",
            2,
            ["Adel"],
        )
        # the time that says it is not known is no date; of two reviews one is of the viewing, the other a watch of its own
        first, second = watches_of(session, works[12][2])
        assert (first.date_utcz, first.rating, first.review, str(first.reviewed_utcz)) == (
            None,
            8,
            "Better",
            "2015-03-03 10:00:00",
        )
        assert (second.date_utcz, second.rating, second.review, second.reviewed_utcz, second.status) == (
            None,
            7,
            "Good",
            None,
            "done",
        )
        assert views[1] == (LEGACY_IMPORTED, "film_watches", early.id, "")
        assert became(engine, "TbWkWorkViewPerson") == {
            1: (LEGACY_MERGED, "film_watches", early.id, ""),
            2: (LEGACY_MERGED, "film_watches", late.id, ""),
            3: (LEGACY_MERGED, "film_watches", fresh.id, ""),
            4: (LEGACY_IMPORTED, "film_watch_companions", fresh.id, f"person {fresh.people[0].id}"),
            5: (LEGACY_LANDED, "", None, ""),
        }
        reviews = became(engine, "TbWkWorkReview")
        assert reviews[1] == (LEGACY_MERGED, "film_watches", late.id, "")
        assert reviews[3] == (LEGACY_MERGED, "film_watches", first.id, "")
        assert reviews[2] == (LEGACY_IMPORTED, "film_watches", second.id, "")


@pytest.mark.usefixtures("reel")
def test_the_films_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_films(engine) == 0
    tables = [table for table in REEL if table.startswith("TbWk")]
    first = {table: became(engine, table) for table in tables}
    capsys.readouterr()
    assert run_films(engine) == 0
    assert {table: became(engine, table) for table in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Film)) == 3
        assert session.scalar(select(func.count()).select_from(FilmWatch)) == 5
        assert session.scalar(select(func.count()).select_from(Credit)) == 2
    assert "0 films added, 0 films already there" in capsys.readouterr().out


def test_a_dry_run_of_the_films_adds_none(engine: Engine, reel: dict[str, int]) -> None:
    assert run_films(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Film)) == 1
        assert session.get_one(Film, reel["heat"]).minutes is None
        assert session.scalar(select(func.count()).select_from(FilmWatch)) == 0
    assert became(engine, "TbWkWork")[10][0] == LEGACY_LANDED


def test_only_an_admin_brings_the_films(engine: Engine, reel: dict[str, int], capsys: pytest.CaptureFixture[str]) -> None:
    assert reel
    with Session(engine) as session:
        session.scalars(select(User).where(User.email == EMAIL)).one().role = "user"
        session.commit()
    assert run_films(engine) == 1
    assert "films are shared by every account, and only an admin brings them" in capsys.readouterr().err


# ─── stages 8 and 9: YouTube clips, audio courses ────────────────────────────

CLIPS_AND_COURSES = [stage for stage in import_mysql.STAGES if stage.flag in ("youtube", "courses")]
BEFORE_CLIPS = [
    stage for stage in import_mysql.STAGES if stage.flag in ("land", "reference", "organizations", "people", "locations")
]


def old_review(source_id: int, work: int, rating: int, review: str, written: str) -> dict[str, Any]:
    """A row of TbWkWorkReview, by the user."""
    return {"id": source_id, "ratingId": rating, "review": review, "reviewDate": written, "workId": work, "reviewerId": 1}


# old clips: a talk on git, here already for its first viewing and watched again two years on, the first time
# with company; and a TED talk, which has no YouTube id. Old courses: one on the brain, here by its Great Courses
# id and finished here another day, so heard twice; and one on music, new, with its lecturer, maker and files
TUBE: dict[str, list[dict[str, Any]]] = {
    "TbWkWorkType": [
        {"id": 3, "name": "audio course", "remark": None, "isVideo": 0, "isAudio": 1, "isLive": 0, "isText": 0, "isStudy": 1},
        {"id": 12, "name": "video clip", "remark": None, "isVideo": 1, "isAudio": 0, "isLive": 0, "isText": 0, "isStudy": 0},
    ],
    "TbExternalType": [
        {"id": 2, "name": "ttc_course_id", "remark": None, "idname": "ttc course id", "template": None},
        {
            "id": 3,
            "name": "amazon_product_id",
            "remark": None,
            "idname": "amazon id",
            "template": "https://www.amazon.com/dp/$external_id",
        },
        {"id": 40, "name": "youtube_video_id", "remark": None, "idname": "youtube id", "template": None},
        {"id": 88, "name": "ted_video_id", "remark": None, "idname": "ted id", "template": None},
    ],
    "TbWkWorkContribType": [
        {"id": 1, "slug": "producer", "name": "Producer", "description": "Made it"},
        {"id": 2, "slug": "lecturer", "name": "Lecturer", "description": "Gave it"},
    ],
    "TbLanguage": [{"id": 144, "name": "English", "iso_639_2B_code": "eng", "iso_639_2T_code": "eng", "iso_639_1_code": "en"}],
    "TbIdHonorific": [],
    "TbIdPerson": [old_person(1, "Dana", "Levi"), old_person(2, "Adel", None), old_person(3, "Robert", "Greenberg")],
    "TbOrganization": [old_organization(7, "The Teaching Company", "ttc", 1)],
    "TbImage": [{"id": 1, "name": "logo 1", "origData": PNG}],
    "TbLocation": [{"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1}],
    "TbDevice": [
        {"id": 5, "slug": "laptop", "name": "Laptop", "description": "", "isVideo": 1, "isAudio": 1, "isText": 1, "isBrowser": 1}
    ],
    "TbWkWork": [
        old_work(20, "Linus on git", typeId=12, length="4000.40"),
        old_work(21, "A TED talk", typeId=12),
        old_work(30, "Understanding the Brain", typeId=3, length="86400.00", size=1000, chapters=3, languageId=144),
        old_work(31, "How to Listen to Great Music", typeId=3, length=None),
    ],
    "TbWkWorkExternal": [
        {"id": 1, "externalCode": "4XpnKHJAok8", "externalId": 40, "workId": 20},
        {"id": 2, "externalCode": "talk", "externalId": 88, "workId": 21},
        {"id": 3, "externalCode": "1580", "externalId": 2, "workId": 30},
        {"id": 4, "externalCode": "B000PBR3L8", "externalId": 3, "workId": 31},
    ],
    "TbWkWorkContrib": [
        {"id": 1, "workId": 31, "organizationId": None, "personId": 3, "typeId": 2, "checkedDate": None},
        {"id": 2, "workId": 31, "organizationId": 7, "personId": None, "typeId": 1, "checkedDate": None},
    ],
    "TbWkWorkChapter": [
        {"id": 1, "ordinal": 1, "name": "/a/01.mp3", "workId": 31},
        {"id": 2, "ordinal": 1, "name": "/a/01.mp3", "workId": 31},
        {"id": 3, "ordinal": 2, "name": "/a/02.mp3", "workId": 31},
        {"id": 4, "ordinal": 2, "name": "/b/02.mp3", "workId": 31},
        {"id": 5, "ordinal": 2, "name": "/a/02.mp3", "workId": 31},
    ],
    "TbWkWorkView": [
        old_view(1, 20, "2008-05-01 13:00:00", langId=144, remark="While doing baby sitter"),
        old_view(2, 20, "2010-06-02 21:00:00"),
        old_view(3, 21, "2011-01-01 10:00:00"),
        old_view(4, 30, "2015-03-01 20:00:00"),
        old_view(5, 31, "2016-01-01 20:00:00"),
    ],
    "TbWkWorkViewPerson": [
        {"id": 1, "viewId": 1, "viewerId": 1},
        {"id": 2, "viewId": 1, "viewerId": 2},
        {"id": 3, "viewId": 2, "viewerId": 1},
        {"id": 4, "viewId": 4, "viewerId": 1},
        {"id": 5, "viewId": 5, "viewerId": 1},
    ],
    "TbWkWorkReview": [
        old_review(1, 20, 9, "Better", "2010-06-02 22:00:00"),
        old_review(2, 20, 8, "Good", "2008-05-02 10:00:00"),
        old_review(3, 30, 8, "Great", "2015-03-02 10:00:00"),
        old_review(4, 31, 7, "Nice", "2016-01-02 10:00:00"),
    ],
}


def run_clips_and_courses(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(TUBE), EMAIL, CLIPS_AND_COURSES, dry_run=dry_run)


@pytest.fixture(name="tube")
def fixture_tube(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old clips and courses landed with all they point to brought, and ours: the user, the talk on git, the course on the brain."""
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        talk = YouTubeVideo(
            owner_id=admin_id,
            youtube_id="4XpnKHJAok8",
            name="Tech Talk: Linus Torvalds on git",
            date_utcz=naive_utc(2008, 5, 1, 8),
            date_timezone="Asia/Jerusalem",
        )
        brain = AudioCourse(
            owner_id=admin_id,
            name="Understanding the Brain",
            great_courses_id=1580,
            rating=9,
            review="Superb",
            date_utcz=naive_utc(2019, 1, 5, 12),
            date_timezone="Asia/Jerusalem",
        )
        ttc = Organization(owner_id=admin_id, name="The Teaching Company")
        session.add_all([me, talk, brain, ttc])
        session.commit()
        ids = {"me": me.id, "talk": talk.id, "brain": brain.id}
    assert import_mysql.import_mysql(engine, FakeSource(TUBE), EMAIL, BEFORE_CLIPS, dry_run=False) == 0
    return ids


def test_a_clip_viewing_is_a_video_row_and_a_rewatch_another(engine: Engine, tube: dict[str, int]) -> None:
    assert run_clips_and_courses(engine) == 0
    with Session(engine) as session:
        first, second = session.scalars(select(YouTubeVideo).order_by(YouTubeVideo.id)).all()
        # ours keeps its name and gets what it lacked; its viewing's company is who watched with the user
        assert (first.id, first.name, first.duration, first.language, first.remark) == (
            tube["talk"],
            "Tech Talk: Linus Torvalds on git",
            4000,
            "en",
            "While doing baby sitter",
        )
        assert (first.watched_at, first.device and first.device.name, [p.first_name for p in first.people]) == (
            "Home",
            "Laptop",
            ["Adel"],
        )
        # watched again: another row of the same video, with its own date
        assert (second.youtube_id, second.name, str(second.date_utcz), second.people) == (
            "4XpnKHJAok8",
            "Linus on git",
            "2010-06-02 18:00:00",
            [],
        )
        # each review is of the viewing it was written after
        assert (first.rating, first.review, str(first.reviewed_utcz)) == (8, "Good", "2008-05-02 07:00:00")
        assert (second.rating, second.review) == (9, "Better")
    works = became(engine, "TbWkWork")
    assert works[20] == (LEGACY_MERGED, "youtube_videos", tube["talk"], "")
    # a clip with no YouTube id waits for stage 14
    assert works[21][0] == became(engine, "TbWkWorkView")[3][0] == LEGACY_LANDED
    assert became(engine, "TbWkWorkExternal")[1] == (LEGACY_MERGED, "youtube_videos", tube["talk"], "youtube_id")
    views = became(engine, "TbWkWorkView")
    assert views[1] == (LEGACY_MERGED, "youtube_videos", first.id, "")
    assert views[2] == (LEGACY_IMPORTED, "youtube_videos", second.id, "")
    viewers = became(engine, "TbWkWorkViewPerson")
    assert viewers[2][:2] == (LEGACY_IMPORTED, "youtube_video_companions")
    assert viewers[1] == (LEGACY_MERGED, "youtube_videos", first.id, "")
    assert viewers[3] == (LEGACY_MERGED, "youtube_videos", second.id, "")


def test_an_audio_course_is_the_one_here_with_its_makers_files_and_hearings(engine: Engine, tube: dict[str, int]) -> None:
    assert run_clips_and_courses(engine) == 0
    with Session(engine) as session:
        brain, music, again = session.scalars(select(AudioCourse).order_by(AudioCourse.id)).all()
        # ours by its Great Courses id: it keeps its review and gets how long it runs, its size, parts and language
        assert (brain.id, brain.rating, brain.review, brain.minutes, brain.size, brain.parts, brain.language) == (
            tube["brain"],
            9,
            "Superb",
            1440,
            1000,
            3,
            "en",
        )
        # finished here another day than the old hearing: heard twice, the old hearing a row of its own, with its review
        assert (again.name, again.great_courses_id, str(again.date_utcz), again.rating, again.review) == (
            "Understanding the Brain",
            1580,
            "2015-03-01 18:00:00",
            8,
            "Great",
        )
        assert (music.name, [p.name for p in music.lecturers], music.rating, music.review) == (
            "How to Listen to Great Music",
            ["Robert Greenberg"],
            7,
            "Nice",
        )
        assert [(c.role.name, c.organization and c.organization.name, c.person_id) for c in music.credits] == [
            ("Producer", "The Teaching Company", None)
        ]
        assert [(e.kind.name, e.code, e.url) for e in music.external_ids] == [
            ("amazon_product_id", "B000PBR3L8", "https://www.amazon.com/dp/B000PBR3L8")
        ]
        # each part and path once, in order
        assert [(f.position, f.path) for f in music.files] == [(1, "/a/01.mp3"), (2, "/a/02.mp3"), (2, "/b/02.mp3")]
        assert session.scalar(select(func.count()).select_from(MediaFile)) == 3
    chapters = became(engine, "TbWkWorkChapter")
    assert [chapters[n][0] for n in range(1, 6)] == [
        LEGACY_IMPORTED,
        LEGACY_MERGED,
        LEGACY_IMPORTED,
        LEGACY_IMPORTED,
        LEGACY_MERGED,
    ]
    assert became(engine, "TbWkWorkExternal")[3] == (LEGACY_MERGED, "audio_courses", tube["brain"], "great_courses_id")
    assert became(engine, "TbWkWorkContrib")[1][:2] == (LEGACY_IMPORTED, "audio_course_lecturers")
    assert became(engine, "TbWkWorkContrib")[2][:2] == (LEGACY_IMPORTED, "credits")


@pytest.mark.usefixtures("tube")
def test_the_clips_and_courses_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_clips_and_courses(engine) == 0
    tables = [table for table in TUBE if table.startswith("TbWk")]
    first = {table: became(engine, table) for table in tables}
    capsys.readouterr()
    assert run_clips_and_courses(engine) == 0
    assert {table: became(engine, table) for table in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(YouTubeVideo)) == 2
        assert session.scalar(select(func.count()).select_from(AudioCourse)) == 3
        assert session.scalar(select(func.count()).select_from(MediaFile)) == 3
    out = capsys.readouterr().out
    assert "0 videos added, 0 videos already there" in out
    assert "0 courses added, 0 courses already there" in out


def test_a_dry_run_of_the_clips_and_courses_adds_none(engine: Engine, tube: dict[str, int]) -> None:
    assert run_clips_and_courses(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(YouTubeVideo)) == 1
        assert session.scalar(select(func.count()).select_from(AudioCourse)) == 1
        assert session.get_one(AudioCourse, tube["brain"]).minutes is None
    assert became(engine, "TbWkWork")[20][0] == LEGACY_LANDED


def test_an_audio_course_says_its_length_makers_and_files(app: webtest.TestApp, engine: Engine, tube: dict[str, int]) -> None:
    assert run_clips_and_courses(engine) == 0
    # signed in as the account the import was for
    with Session(engine) as session:
        owner = session.scalars(select(User).where(User.email == EMAIL)).one()
        session.add(Login(subject="google:42", owner_id=owner.id, email=EMAIL))
        session.commit()
    sign_in(app, "42")
    music = next(c for c in app.get("/api/audio-courses").json if c["name"].startswith("How to Listen"))
    assert (music["made_by"][0]["name"], music["made_by"][0]["role"], music["files"], music["external_ids"][0]["code"]) == (
        "The Teaching Company",
        "Producer",
        ["/a/01.mp3", "/a/02.mp3", "/b/02.mp3"],
        "B000PBR3L8",
    )
    brain = app.get("/api/audio-courses").json
    assert {(c["name"], c["language"], c["minutes"]) for c in brain if c["name"] == "Understanding the Brain"} == {
        ("Understanding the Brain", "en", 1440)
    }
    edited = app.put_json(
        f"/api/audio-courses/{tube['brain']}", {"name": "Understanding the Brain", "minutes": 1500, "parts": 36, "language": "en"}
    ).json
    assert (edited["minutes"], edited["parts"], edited["language"]) == (1500, 36, "en")
    app.put_json(f"/api/audio-courses/{tube['brain']}", {"name": "Understanding the Brain", "language": "xx"}, status=400)
    talk = next(v for v in app.get("/api/youtube-videos").json if v["id"] == tube["talk"])
    assert (talk["with"], talk["language"], talk["remark"], talk["reviewed"]) == (
        ["Adel"],
        "en",
        "While doing baby sitter",
        "2008-05-02",
    )


# ─── stage 10: audio books ───────────────────────────────────────────────────

BOOKS = [stage for stage in import_mysql.STAGES if stage.flag == "books"]

# old audio books: Pale Blue Dot, new, with its files, heard in English after starting it a week before; and The
# Greatest Show on Earth, here by its title with an Audible version the user heard and reviewed here, which the old
# MP3 files are another version of, read by the author and produced by Audible
SHELF: dict[str, list[dict[str, Any]]] = {
    "TbWkWorkType": [
        {"id": 2, "name": "audio book", "remark": None, "isVideo": 0, "isAudio": 1, "isLive": 0, "isText": 0, "isStudy": 0},
    ],
    "TbExternalType": [
        {"id": 5, "name": "goodreads_book_id", "remark": None, "idname": "goodreads id", "template": None},
        {"id": 6, "name": "audible_product_id", "remark": None, "idname": "audible id", "template": None},
        {
            "id": 7,
            "name": "wikipedia_en_id",
            "remark": None,
            "idname": "wikipedia id",
            "template": "https://en.wikipedia.org/wiki/$external_id",
        },
    ],
    "TbWkWorkContribType": [
        {"id": 1, "slug": "producer", "name": "Producer", "description": "Made it"},
        {"id": 3, "slug": "author", "name": "Author", "description": "Wrote it"},
        {"id": 4, "slug": "narrator", "name": "Narrator", "description": "Read it"},
    ],
    "TbLanguage": [{"id": 144, "name": "English", "iso_639_2B_code": "eng", "iso_639_2T_code": "eng", "iso_639_1_code": "en"}],
    "TbIdHonorific": [],
    "TbIdPerson": [old_person(1, "Dana", "Levi"), old_person(2, "Carl", "Sagan"), old_person(3, "Richard", "Dawkins")],
    "TbOrganization": [old_organization(8, "Audible", "audible", 1)],
    "TbImage": [{"id": 1, "name": "logo 1", "origData": PNG}],
    "TbLocation": [{"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1}],
    "TbDevice": [
        {"id": 5, "slug": "laptop", "name": "Laptop", "description": "", "isVideo": 1, "isAudio": 1, "isText": 1, "isBrowser": 1}
    ],
    "TbWkWork": [
        old_work(40, "Pale Blue Dot", typeId=2, length="37601.41", size=150405642, chapters=2, languageId=144),
        old_work(41, "The Greatest Show on Earth", typeId=2, length="52490.42", size=839846766, chapters=1),
    ],
    "TbWkWorkExternal": [
        {"id": 1, "externalCode": "61663", "externalId": 5, "workId": 40},
        {"id": 2, "externalCode": "Pale_Blue_Dot_(book)", "externalId": 7, "workId": 40},
        {"id": 3, "externalCode": "B002V0TPMQ", "externalId": 6, "workId": 41},
    ],
    "TbWkWorkContrib": [
        {"id": 1, "workId": 40, "organizationId": None, "personId": 2, "typeId": 3, "checkedDate": None},
        {"id": 2, "workId": 41, "organizationId": None, "personId": 3, "typeId": 3, "checkedDate": None},
        {"id": 3, "workId": 41, "organizationId": None, "personId": 3, "typeId": 4, "checkedDate": None},
        {"id": 4, "workId": 41, "organizationId": 8, "personId": None, "typeId": 1, "checkedDate": None},
    ],
    "TbWkWorkChapter": [
        {"id": 1, "ordinal": 1, "name": "/b/01.mp3", "workId": 40},
        {"id": 2, "ordinal": 2, "name": "/b/02.mp3", "workId": 40},
        {"id": 3, "ordinal": 1, "name": "/b/01.mp3", "workId": 40},
    ],
    "TbWkWorkView": [
        old_view(1, 40, "2009-08-01 20:00:00", startViewDate="2009-07-25 20:00:00", langId=144),
        old_view(2, 41, "2010-02-01 20:00:00"),
    ],
    "TbWkWorkViewPerson": [{"id": 1, "viewId": 1, "viewerId": 1}, {"id": 2, "viewId": 2, "viewerId": 1}],
    "TbWkWorkReview": [
        old_review(1, 40, 9, "Wonderful", "2009-08-02 10:00:00"),
        old_review(2, 41, 8, "Good", "2010-02-02 10:00:00"),
    ],
}


def run_books(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(SHELF), EMAIL, BOOKS, dry_run=dry_run)


@pytest.fixture(name="shelf")
def fixture_shelf(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old audio books landed with all they point to brought, and ours: the user, and The Greatest Show on Earth heard on Audible."""
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        book = AudioBook(name="The Greatest Show on Earth", subtitle="The Evidence for Evolution", authors="Richard Dawkins")
        audible = AudioBookVersion(book=book, kind="audible", asin="B002V0TPMQ", minutes=860)
        listen = AudioBookListen(owner_id=admin_id, version=audible, finished=True, date_utcz=naive_utc(2021, 1, 1, 12))
        heard = AudioBookHeard(owner_id=admin_id, book=book, rating=10, review="Superb")
        audible_firm = Organization(owner_id=admin_id, name="Audible")
        session.add_all([me, book, audible, listen, heard, audible_firm])
        session.commit()
        ids = {"me": me.id, "book": book.id, "audible": audible.id, "heard": heard.id}
    assert import_mysql.import_mysql(engine, FakeSource(SHELF), EMAIL, BEFORE_CLIPS, dry_run=False) == 0
    return ids


def test_an_audio_book_is_a_book_with_an_mp3_version_a_listen_and_a_review(engine: Engine, shelf: dict[str, int]) -> None:
    assert run_books(engine) == 0
    with Session(engine) as session:
        greatest, pale = session.scalars(select(AudioBook).order_by(AudioBook.id)).all()
        # a new book, by its author, with its Goodreads id; its MP3 version says how long, how big, in what language
        assert (pale.name, pale.authors, pale.goodreads_id) == ("Pale Blue Dot", "Carl Sagan", "61663")
        [mp3] = pale.versions
        assert (mp3.kind, mp3.minutes, mp3.size, mp3.parts, mp3.language) == ("mp3", 627, 150405642, 2, "en")
        assert [(f.position, f.path) for f in mp3.files] == [(1, "/b/01.mp3"), (2, "/b/02.mp3")]
        [listen] = mp3.listens
        assert (listen.finished, str(listen.date_utcz), str(listen.started_utcz), listen.language, listen.listened_at) == (
            True,
            "2009-08-01 17:00:00",
            "2009-07-25 17:00:00",
            "en",
            "Home",
        )
        [heard] = pale.heard
        assert (heard.rating, heard.review, str(heard.reviewed_utcz)) == (9, "Wonderful", "2009-08-02 07:00:00")
        assert [(e.kind.name, e.url) for e in pale.external_ids] == [
            ("wikipedia_en_id", "https://en.wikipedia.org/wiki/Pale_Blue_Dot_(book)")
        ]
        assert [(c.role.name, c.person and c.person.name) for c in pale.credits] == [("Author", "Carl Sagan")]
        # ours, by its title: it keeps its subtitle, authors and review, and gets the old MP3 files as a version of it,
        # read by its author and produced by Audible
        assert (greatest.id, greatest.subtitle, greatest.authors) == (
            shelf["book"],
            "The Evidence for Evolution",
            "Richard Dawkins",
        )
        audible, old_mp3 = greatest.versions
        assert (audible.id, old_mp3.kind, old_mp3.narrators, old_mp3.minutes) == (shelf["audible"], "mp3", "Richard Dawkins", 875)
        assert [(c.role.name, c.organization and c.organization.name) for c in old_mp3.credits] == [
            ("Narrator", None),
            ("Producer", "Audible"),
        ]
        [again] = old_mp3.listens
        assert str(again.date_utcz) == "2010-02-01 18:00:00"
        [ours] = greatest.heard
        assert (ours.id, ours.rating, ours.review, str(ours.reviewed_utcz)) == (
            shelf["heard"],
            10,
            "Superb",
            "2010-02-02 08:00:00",
        )
        assert greatest.external_ids == []
    works = became(engine, "TbWkWork")
    assert works[40][:2] == (LEGACY_IMPORTED, "audio_book_versions")
    assert works[41][:2] == (LEGACY_IMPORTED, "audio_book_versions")
    externals = became(engine, "TbWkWorkExternal")
    assert externals[1] == (LEGACY_MERGED, "audio_books", pale.id, "goodreads_id")
    assert externals[2][:2] == (LEGACY_IMPORTED, "external_ids")
    # the Audible id is the ASIN of the book's Audible version
    assert externals[3] == (LEGACY_MERGED, "audio_book_versions", shelf["audible"], "asin")
    assert [became(engine, "TbWkWorkChapter")[n][0] for n in (1, 2, 3)] == [LEGACY_IMPORTED, LEGACY_IMPORTED, LEGACY_MERGED]
    assert became(engine, "TbWkWorkView")[1][:2] == (LEGACY_IMPORTED, "audio_book_listens")
    assert became(engine, "TbWkWorkViewPerson")[1][:2] == (LEGACY_MERGED, "audio_book_listens")
    assert became(engine, "TbWkWorkReview")[2] == (LEGACY_MERGED, "audio_books_heard", shelf["heard"], "")
    assert {state for state, *_ in became(engine, "TbWkWorkContrib").values()} == {LEGACY_IMPORTED}


@pytest.mark.usefixtures("shelf")
def test_the_audio_books_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_books(engine) == 0
    tables = [table for table in SHELF if table.startswith("TbWk")]
    first = {table: became(engine, table) for table in tables}
    capsys.readouterr()
    assert run_books(engine) == 0
    assert {table: became(engine, table) for table in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AudioBookVersion)) == 3
        assert session.scalar(select(func.count()).select_from(AudioBookListen)) == 3
    assert "0 books added, 0 books already there" in capsys.readouterr().out


@pytest.mark.usefixtures("shelf")
def test_a_dry_run_of_the_audio_books_adds_none(engine: Engine) -> None:
    assert run_books(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AudioBook)) == 1
    assert became(engine, "TbWkWork")[40][0] == LEGACY_LANDED


def test_a_version_heard_here_on_another_day_stops_the_stage(
    engine: Engine, shelf: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(engine) as session:
        book = session.get_one(AudioBook, shelf["book"])
        mp3 = AudioBookVersion(book=book, kind="mp3")
        session.add(mp3)
        session.add(
            AudioBookListen(owner_id=session.scalars(select(User)).one().id, version=mp3, date_utcz=naive_utc(2020, 1, 1))
        )
        session.commit()
    assert run_books(engine) == 1
    assert "was heard here on another day" in capsys.readouterr().err


@pytest.mark.usefixtures("shelf")
def test_an_audio_book_says_its_files_makers_and_language(app: webtest.TestApp, engine: Engine) -> None:
    assert run_books(engine) == 0
    with Session(engine) as session:
        owner = session.scalars(select(User).where(User.email == EMAIL)).one()
        session.add(Login(subject="google:42", owner_id=owner.id, email=EMAIL))
        session.commit()
    sign_in(app, "42")
    pale = next(v for v in app.get("/api/audio-book-versions").json if v["name"] == "Pale Blue Dot (MP3)")
    assert (pale["language"], pale["size"], pale["files"], pale["made_by"], pale["external_ids"][0]["code"]) == (
        "en",
        150405642,
        ["/b/01.mp3", "/b/02.mp3"],
        [{"name": "Carl Sagan", "role": "Author", "view": "people", "id": pale["made_by"][0]["id"]}],
        "Pale_Blue_Dot_(book)",
    )
    [listen] = [row for row in app.get("/api/audio-book-listens").json if row["name"] == "Pale Blue Dot"]
    assert (listen["language"], listen["remark"]) == ("en", "")
    edited = app.put_json(
        f"/api/audio-book-listens/{listen['id']}", {"version_id": pale["id"], "language": "he", "remark": "on the bus"}
    ).json
    assert (edited["language"], edited["remark"]) == ("he", "on the bus")
    [heard] = [row for row in app.get("/api/audio-books-heard").json if row["name"] == "Pale Blue Dot"]
    assert heard["reviewed"] == "2009-08-02"


# ─── stage 11: books and articles ────────────────────────────────────────────

LIBRARY = [stage for stage in import_mysql.STAGES if stage.flag == "library"]

# old: an article on the web; Unweaving the Rainbow, in the library already with a reading of no day and a review;
# Thinking Strategically, new, written in English and read in Hebrew, with its ISBN and its page at Simania
SHELVES: dict[str, list[dict[str, Any]]] = {
    "TbWkWorkType": [
        {"id": 9, "name": "text article", "remark": None, "isVideo": 0, "isAudio": 0, "isLive": 0, "isText": 1, "isStudy": 0},
        {"id": 11, "name": "text book", "remark": None, "isVideo": 0, "isAudio": 0, "isLive": 0, "isText": 1, "isStudy": 0},
    ],
    "TbExternalType": [
        {"id": 1, "name": "url", "remark": None, "idname": "url", "template": "$external_id"},
        {"id": 2, "name": "ISBN_id", "remark": None, "idname": "isbn", "template": None},
        {
            "id": 7,
            "name": "wikipedia_en_id",
            "remark": None,
            "idname": "wikipedia id",
            "template": "https://en.wikipedia.org/wiki/$external_id",
        },
    ],
    "TbWkWorkContribType": [{"id": 3, "slug": "author", "name": "Author", "description": "Wrote it"}],
    "TbLanguage": [
        {"id": 144, "name": "English", "iso_639_2B_code": "eng", "iso_639_2T_code": "eng", "iso_639_1_code": "en"},
        {"id": 194, "name": "Hebrew", "iso_639_2B_code": "heb", "iso_639_2T_code": "heb", "iso_639_1_code": "he"},
    ],
    "TbIdHonorific": [],
    "TbIdPerson": [
        old_person(1, "Dana", "Levi"),
        old_person(2, "Neil", "Brown"),
        old_person(3, "Richard", "Dawkins"),
        old_person(4, "Barry", "Nalebuff"),
    ],
    "TbOrganization": [],
    "TbImage": [],
    "TbLocation": [{"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1}],
    "TbDevice": [
        {"id": 5, "slug": "laptop", "name": "Laptop", "description": "", "isVideo": 1, "isAudio": 1, "isText": 1, "isBrowser": 1}
    ],
    "TbWkWork": [
        old_work(111, "Ghosts of Unix Past", typeId=9, length=None),
        old_work(269, "Thinking Strategically", typeId=11, length=None, languageId=144),
        old_work(274, "Unweaving the Rainbow", typeId=11, length=None, languageId=144),
    ],
    "TbWkWorkExternal": [
        {"id": 1, "externalCode": "http://lwn.net/Articles/411845/", "externalId": 1, "workId": 111},
        {"id": 2, "externalCode": "965-511-314-0", "externalId": 2, "workId": 269},
        {"id": 3, "externalCode": "http://simania.co.il/bookdetails.php?item_id=40717", "externalId": 1, "workId": 269},
        {"id": 4, "externalCode": "Unweaving_the_Rainbow", "externalId": 7, "workId": 274},
    ],
    "TbWkWorkContrib": [
        {"id": 1, "workId": 111, "organizationId": None, "personId": 2, "typeId": 3, "checkedDate": None},
        {"id": 2, "workId": 269, "organizationId": None, "personId": 4, "typeId": 3, "checkedDate": None},
        {"id": 3, "workId": 274, "organizationId": None, "personId": 3, "typeId": 3, "checkedDate": None},
    ],
    "TbWkWorkView": [
        old_view(1, 111, "2010-11-24 01:04:36"),
        old_view(2, 269, "2007-03-18 14:23:18", langId=194),
        old_view(3, 274, "2007-03-03 23:31:02", langId=144),
    ],
    "TbWkWorkViewPerson": [
        {"id": 1, "viewId": 1, "viewerId": 1},
        {"id": 2, "viewId": 2, "viewerId": 1},
        {"id": 3, "viewId": 3, "viewerId": 1},
    ],
    "TbWkWorkReview": [
        old_review(1, 111, 7, "Good history", "2010-11-24 01:04:36"),
        old_review(2, 269, 7, "Game theory", "2007-03-18 14:23:18"),
        old_review(3, 274, 8, "Beautiful", "2007-03-03 23:31:02"),
    ],
}


def run_library(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(SHELVES), EMAIL, LIBRARY, dry_run=dry_run)


@pytest.fixture(name="shelves")
def fixture_shelves(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old books and articles landed with all they point to brought, and ours: the user, and Unweaving the Rainbow read once."""
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        # here with its subtitle, which the old title lacks
        work = Work(owner_id=admin_id, kind="book", title="Unweaving the Rainbow: Science, Delusion and the Appetite for Wonder")
        entry = UserWork(owner_id=admin_id, work=work, reads=[Read(status="done", rating=9, review="Superb")])
        session.add_all([me, work, entry])
        session.commit()
        ids = {"me": me.id, "rainbow": work.id}
    assert import_mysql.import_mysql(engine, FakeSource(SHELVES), EMAIL, BEFORE_CLIPS, dry_run=False) == 0
    return ids


def test_a_book_or_an_article_is_an_entry_of_the_library_with_its_readings(
    engine: Engine, shelves: dict[str, int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_library(engine) == 0
    out = capsys.readouterr().out
    assert "Unweaving the Rainbow: Science, Delusion and the Appetite for Wonder: keeps its review here; the old one was 8" in out
    with Session(engine) as session:
        rainbow, article, strategic = (
            session.get_one(UserWork, (1, w.id)) for w in session.scalars(select(Work).order_by(Work.id))
        )
        # an article is a kind of its own, read on the web at its address
        assert (article.work.kind, article.work.title, article.work.url, article.work.creator) == (
            "article",
            "Ghosts of Unix Past",
            "http://lwn.net/Articles/411845/",
            "Neil Brown",
        )
        [read] = article.reads
        assert (str(read.read_on), read.rating, read.review, read.status) == ("2010-11-24", 7, "Good history", "done")
        assert (session.get_one(Device, read.device_id).name, session.get_one(Location, read.location_id).name) == (
            "Laptop",
            "Home",
        )
        assert [p.name for p in article.authors] == ["Neil Brown"]
        # written in English, read in Hebrew; its ISBN and its id at Simania its own
        work = strategic.work
        assert (work.title_language, work.original_language, work.isbn, work.simania_id) == ("en", "en", "9655113140", "40717")
        assert [(str(r.read_on), r.language) for r in strategic.reads] == [("2007-03-18", "he")]
        # ours: its reading of no day gets the day and keeps its review; it gets its author and its other id
        assert rainbow.work_id == shelves["rainbow"]
        [ours] = rainbow.reads
        assert (str(ours.read_on), ours.language, ours.rating, ours.review) == ("2007-03-03", "en", 9, "Superb")
        assert [p.name for p in rainbow.authors] == ["Richard Dawkins"]
        assert [(e.kind.name, e.url) for e in rainbow.work.external_ids] == [
            ("wikipedia_en_id", "https://en.wikipedia.org/wiki/Unweaving_the_Rainbow")
        ]
    works = became(engine, "TbWkWork")
    assert works[274] == (LEGACY_MERGED, "library_works", shelves["rainbow"], "")
    assert works[111][:2] == (LEGACY_IMPORTED, "library_works")
    externals = became(engine, "TbWkWorkExternal")
    assert [externals[n][3] for n in (1, 2, 3)] == ["url", "isbn", "simania_id"]
    assert externals[4][:2] == (LEGACY_IMPORTED, "external_ids")
    views = became(engine, "TbWkWorkView")
    assert (views[1][:2], views[3][:2]) == ((LEGACY_IMPORTED, "library_reads"), (LEGACY_MERGED, "library_reads"))
    assert became(engine, "TbWkWorkViewPerson")[1][:2] == (LEGACY_MERGED, "library_reads")
    assert became(engine, "TbWkWorkReview")[3][:2] == (LEGACY_MERGED, "library_reads")
    assert became(engine, "TbWkWorkContrib")[1][:2] == (LEGACY_IMPORTED, "library_entry_authors")


@pytest.mark.usefixtures("shelves")
def test_the_books_and_articles_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_library(engine) == 0
    tables = [table for table in SHELVES if table.startswith("TbWk")]
    first = {table: became(engine, table) for table in tables}
    capsys.readouterr()
    assert run_library(engine) == 0
    assert {table: became(engine, table) for table in tables} == first
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Read)) == 3
    assert "0 works added, 0 works already there" in capsys.readouterr().out


@pytest.mark.usefixtures("shelves")
def test_a_dry_run_of_the_books_and_articles_adds_none(engine: Engine) -> None:
    assert run_library(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Work)) == 1
    assert became(engine, "TbWkWork")[111][0] == LEGACY_LANDED


@pytest.mark.usefixtures("shelves")
def test_an_article_says_its_page_and_a_reading_where_it_was(app: webtest.TestApp, engine: Engine) -> None:
    assert run_library(engine) == 0
    with Session(engine) as session:
        owner = session.scalars(select(User).where(User.email == EMAIL)).one()
        session.add(Login(subject="google:42", owner_id=owner.id, email=EMAIL))
        session.commit()
        laptop = session.scalars(select(Device)).one().id
    sign_in(app, "42")
    [article] = app.get("/api/library-entries?kind=article").json
    assert (article["url"], article["reads"][0]["device_id"], article["external_ids"]) == (
        "http://lwn.net/Articles/411845/",
        laptop,
        [],
    )
    [book] = [e for e in app.get("/api/library-entries?kind=book").json if e["title"].startswith("Unweaving the Rainbow")]
    assert book["external_ids"][0]["code"] == "Unweaving_the_Rainbow"
    # saved with its readings as the dialog sends them, a reading keeps where it was and on what
    edited = app.put_json(
        f"/api/library-entries/{article['work_id']}",
        {"url": "https://lwn.net/Articles/411845/", "reads": [{**article["reads"][0], "location_id": None}]},
    ).json
    assert (edited["url"], edited["reads"][0]["device_id"], edited["reads"][0]["location_id"]) == (
        "https://lwn.net/Articles/411845/",
        laptop,
        None,
    )
    app.put_json(f"/api/library-entries/{article['work_id']}", {"url": "lwn.net"}, status=400)


# ─── stage 12: the activity log ──────────────────────────────────────────────

ACTIVITIES = [stage for stage in import_mysql.STAGES if stage.flag == "activities"]

# old: drum training, done twice at home, once at no time known; and a talk to the family, here already
LOG: dict[str, list[dict[str, Any]]] = {
    "TbIdHonorific": [],
    "TbIdPerson": [old_person(1, "Dana", "Levi")],
    "TbOrganization": [],
    "TbImage": [],
    "TbLocation": [{"id": 2, "slug": "home", "name": "Home", "remark": None, "isVideo": 1}],
    "TbDevice": [],
    "TbTdActivity": [{"id": 1, "name": "drum training", "remark": None}, {"id": 5, "name": "Family", "remark": None}],
    "TbTdDone": [
        {"id": 1, "start": None, "end": "2010-11-25 00:17:31", "personId": 1, "locationId": 2, "activityId": 1, "remark": None},
        {"id": 2, "start": None, "end": "1970-01-01 02:00:00", "personId": 1, "locationId": 2, "activityId": 1, "remark": None},
        {
            "id": 3,
            "start": None,
            "end": "2010-11-26 19:23:25",
            "personId": 1,
            "locationId": 2,
            "activityId": 5,
            "remark": "called my brother.",
        },
    ],
}


def run_activities(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(LOG), EMAIL, ACTIVITIES, dry_run=dry_run)


@pytest.fixture(name="log")
def fixture_log(engine: Engine, admin_id: int) -> dict[str, int]:
    """The old activity log landed with the people and locations brought, and ours: the user, and the activity Family."""
    with Session(engine) as session:
        me = Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True)
        family = Activity(owner_id=admin_id, name="family")
        session.add_all([me, family])
        session.commit()
        ids = {"family": family.id}
    before = [stage for stage in BEFORE_CLIPS if stage.flag != "reference"]
    assert import_mysql.import_mysql(engine, FakeSource(LOG), EMAIL, before, dry_run=False) == 0
    return ids


def test_the_activity_log_is_the_activities_and_each_time_one_was_done(engine: Engine, log: dict[str, int]) -> None:
    assert run_activities(engine) == 0
    with Session(engine) as session:
        family, drums = session.scalars(select(Activity).order_by(Activity.id)).all()
        assert (family.id, family.name, drums.name) == (log["family"], "family", "drum training")
        done = session.scalars(select(ActivityDone).order_by(ActivityDone.id)).all()
        assert [(d.activity.name, str(d.date_utcz), d.date_timezone, d.location and d.location.name, d.remark) for d in done] == [
            ("drum training", "2010-11-24 22:17:31", "Asia/Jerusalem", "Home", ""),
            ("drum training", "None", "", "Home", ""),
            ("family", "2010-11-26 17:23:25", "Asia/Jerusalem", "Home", "called my brother."),
        ]
    assert became(engine, "TbTdActivity")[5] == (LEGACY_MERGED, "activities", log["family"], "")
    assert became(engine, "TbTdActivity")[1][:2] == (LEGACY_IMPORTED, "activities")
    assert {state for state, *_ in became(engine, "TbTdDone").values()} == {LEGACY_IMPORTED}


@pytest.mark.usefixtures("log")
def test_the_activity_log_again_changes_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_activities(engine) == 0
    capsys.readouterr()
    assert run_activities(engine) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ActivityDone)) == 3
    assert "0 activities added, 0 activities already there, 0 things done added" in capsys.readouterr().out


@pytest.mark.usefixtures("log")
def test_a_dry_run_of_the_activity_log_adds_none(engine: Engine) -> None:
    assert run_activities(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(ActivityDone)) == 0
    assert became(engine, "TbTdDone")[1][0] == LEGACY_LANDED


# ─── stage 13: the smaller sets ──────────────────────────────────────────────

SMALLER = [stage for stage in import_mysql.STAGES if stage.flag == "smaller"]

TRACK = "/music/Wynton Kelly/Comin' In The Back Door/01 Little Tracy.mp3"

# old: two tracks played, three courses (one here), a graph of two points, two colors, two calendars (one here), a backup
SMALL: dict[str, list[dict[str, Any]]] = {
    "TbMsHearing": [
        {
            "id": 1,
            "title": "Little Tracy",
            "track": "1",
            "artist": "Wynton Kelly",
            "album": "Comin' In The Back Door",
            "comment": "",
            "year": "1963",
            "genre": "Jazz",
            "filename": TRACK,
            "date": "2011-04-24 09:42:12",
        },
        {
            "id": 2,
            "title": None,
            "track": None,
            "artist": "Wynton Kelly",
            "album": None,
            "comment": None,
            "year": None,
            "genre": None,
            "filename": "/music/untitled.mp3",
            "date": "2011-04-24 09:44:52",
        },
    ],
    "TbBsCourses": [
        {"id": 1, "category": "Java", "name": "Programming"},
        {"id": 2, "category": "Java", "name": "Extreme"},
        {"id": 3, "category": "Linux", "name": "Programming"},
    ],
    "TbGraph": [{"id": 40, "name": "openbook_progress", "description": None, "remark": None}],
    "TbGraphData": [
        {"id": 24950, "dt": "2010-06-25 21:12:19", "value": 37, "tag": "d207d350", "graphId": 40},
        {"id": 24951, "dt": "2010-06-25 21:12:41", "value": 35, "tag": "4624d93d", "graphId": 40},
    ],
    "TbRsColor": [
        {"id": 1, "name": "snow", "added": "2010-02-11 05:47:26", "red": 255, "green": 250, "blue": 250},
        {"id": 2, "name": "ghost white", "added": "2010-02-11 05:47:26", "red": 248, "green": 248, "blue": 255},
    ],
    "TbClCalendar": [{"id": 1, "name": "Interbit"}, {"id": 6, "name": "Personal"}],
    "TbBackup": [{"id": 1, "backupDate": "2011-06-05 00:29:46"}],
}


def run_smaller(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(SMALL), EMAIL, SMALLER, dry_run=dry_run)


@pytest.fixture(name="small")
def fixture_small(engine: Engine, admin_id: int) -> dict[str, int]:
    """The smaller sets landed, and ours: the course Java Programming and the calendar Personal."""
    with Session(engine) as session:
        java = TaughtCourse(owner_id=admin_id, category="Java", name="programming")
        personal = Calendar(owner_id=admin_id, name="personal")
        session.add_all([java, personal])
        session.commit()
        ids = {"java": java.id, "personal": personal.id}
    land = [stage for stage in import_mysql.STAGES if stage.flag == "land"]
    assert import_mysql.import_mysql(engine, FakeSource(SMALL), EMAIL, land, dry_run=False) == 0
    return ids


def test_the_smaller_sets_are_each_a_table_of_ours(engine: Engine, small: dict[str, int]) -> None:
    assert run_smaller(engine) == 0
    with Session(engine) as session:
        plays = session.scalars(select(MusicPlay).order_by(MusicPlay.id)).all()
        assert [(p.name, p.artist, p.genre, p.path, str(p.date_utcz)) for p in plays] == [
            ("Little Tracy", "Wynton Kelly", "Jazz", TRACK, "2011-04-24 06:42:12"),
            ("untitled.mp3", "Wynton Kelly", "", "/music/untitled.mp3", "2011-04-24 06:44:52"),
        ]
        courses = session.scalars(select(TaughtCourse).order_by(TaughtCourse.id)).all()
        assert [(c.id == small["java"], c.category, c.name) for c in courses] == [
            (True, "Java", "programming"),
            (False, "Java", "Extreme"),
            (False, "Linux", "Programming"),
        ]
        [graph] = session.scalars(select(Graph)).all()
        assert [(str(p.at_utcz), p.value, p.tag) for p in graph.points] == [
            ("2010-06-25 18:12:19", 37, "d207d350"),
            ("2010-06-25 18:12:41", 35, "4624d93d"),
        ]
        assert [(c.name, c.red, c.green, c.blue) for c in session.scalars(select(Color).order_by(Color.id))] == [
            ("snow", 255, 250, 250),
            ("ghost white", 248, 248, 255),
        ]
        assert sorted(c.name for c in session.scalars(select(Calendar))) == ["Interbit", "personal"]
        assert [str(b.at_utcz) for b in session.scalars(select(Backup))] == ["2011-06-04 21:29:46"]
    assert became(engine, "TbBsCourses")[1] == (LEGACY_MERGED, "taught_courses", small["java"], "")
    assert became(engine, "TbClCalendar")[6] == (LEGACY_MERGED, "calendars", small["personal"], "")
    assert {state for state, *_ in became(engine, "TbGraphData").values()} == {LEGACY_IMPORTED}
    assert {table for _state, table, *_ in became(engine, "TbGraphData").values()} == {"graph_points"}


@pytest.mark.usefixtures("small")
def test_the_smaller_sets_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_smaller(engine) == 0
    capsys.readouterr()
    assert run_smaller(engine) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(MusicPlay)) == 2
        assert session.scalar(select(func.count()).select_from(GraphPoint)) == 2
    out = capsys.readouterr().out
    assert "0 music plays added, 0 courses taught added, 0 courses taught already there" in out
    assert "0 backups added, 0 backups already there" in out


@pytest.mark.usefixtures("small")
def test_a_dry_run_of_the_smaller_sets_adds_none(engine: Engine) -> None:
    assert run_smaller(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(MusicPlay)) == 0
    assert became(engine, "TbMsHearing")[1][0] == LEGACY_LANDED


# ─── stage 14: the works left for the end ────────────────────────────────────

LAST_STAGE = [stage for stage in import_mysql.STAGES if stage.flag == "last"]
EVERY_STAGE = [stage for stage in import_mysql.STAGES if stage.flag == "every"]

# besides the old clips and courses of stages 8 and 9: a video course with its lecturer, maker and files; an audio
# show, with who took part and its files; and the TED talk, which has no YouTube id, watched a second time and reviewed
LAST: dict[str, list[dict[str, Any]]] = {
    **TUBE,
    # one tag group, which names nothing: there are no tags
    "TbTgTagGrp": [{"id": 1}],
    "TbTgTag": [],
    "TbTgTagGrpMembers": [],
    "TbTgTagRelation": [],
    "TbWkWorkType": [
        *TUBE["TbWkWorkType"],
        {"id": 5, "name": "audio show", "remark": None, "isVideo": 0, "isAudio": 1, "isLive": 0, "isText": 0, "isStudy": 1},
        {"id": 13, "name": "video course", "remark": None, "isVideo": 1, "isAudio": 0, "isLive": 0, "isText": 0, "isStudy": 1},
    ],
    "TbWkWorkContribType": [*TUBE["TbWkWorkContribType"], {"id": 3, "slug": "part", "name": "Participant", "description": ""}],
    "TbWkWork": [
        *TUBE["TbWkWork"],
        old_work(40, "Joy of Mathematics", typeId=13, length="44378.63", chapters=2),
        old_work(41, "The Myth of Free Will", typeId=5, length="2435.00", size=900, chapters=2, languageId=144),
    ],
    "TbWkWorkExternal": [
        *TUBE["TbWkWorkExternal"],
        {"id": 5, "externalCode": "1411", "externalId": 2, "workId": 40},
        {"id": 6, "externalCode": " hkjvWzJ2e3Q ", "externalId": 40, "workId": 41},
    ],
    "TbWkWorkContrib": [
        *TUBE["TbWkWorkContrib"],
        {"id": 3, "workId": 40, "organizationId": None, "personId": 3, "typeId": 2, "checkedDate": None},
        {"id": 4, "workId": 40, "organizationId": 7, "personId": None, "typeId": 1, "checkedDate": None},
        {"id": 5, "workId": 41, "organizationId": None, "personId": 2, "typeId": 3, "checkedDate": None},
    ],
    "TbWkWorkChapter": [
        *TUBE["TbWkWorkChapter"],
        {"id": 6, "ordinal": 1, "name": "/v/01.mp4", "workId": 40},
        {"id": 7, "ordinal": 2, "name": "/v/02.mp4", "workId": 40},
        {"id": 8, "ordinal": 1, "name": "/s/01.mp3", "workId": 41},
        {"id": 9, "ordinal": 2, "name": "/s/02.mp3", "workId": 41},
        {"id": 10, "ordinal": 2, "name": "/s/02.mp3", "workId": 41},
    ],
    "TbWkWorkView": [
        *TUBE["TbWkWorkView"],
        old_view(6, 21, "2012-02-02 10:00:00"),
        old_view(7, 40, "2017-01-01 20:00:00"),
        old_view(8, 41, "2018-01-01 20:00:00"),
    ],
    "TbWkWorkViewPerson": [
        *TUBE["TbWkWorkViewPerson"],
        {"id": 6, "viewId": 3, "viewerId": 1},
        {"id": 7, "viewId": 6, "viewerId": 1},
        {"id": 8, "viewId": 7, "viewerId": 1},
        {"id": 9, "viewId": 8, "viewerId": 1},
    ],
    "TbWkWorkReview": [
        *TUBE["TbWkWorkReview"],
        old_review(5, 21, 6, "Fine", "2012-02-03 10:00:00"),
        old_review(6, 40, 9, "Lovely", "2017-01-02 10:00:00"),
    ],
}


def run_last(engine: Engine, *, dry_run: bool = False) -> int:
    return import_mysql.import_mysql(engine, FakeSource(LAST), EMAIL, LAST_STAGE, dry_run=dry_run)


@pytest.fixture(name="last")
def fixture_last(engine: Engine, admin_id: int) -> None:
    """The old works landed, with the stages before brought: what is left is the video course, the show and the TED talk."""
    with Session(engine) as session:
        session.add_all(
            [
                Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True),
                Organization(owner_id=admin_id, name="The Teaching Company"),
            ]
        )
        session.commit()
    before = [*BEFORE_CLIPS, *CLIPS_AND_COURSES]
    assert import_mysql.import_mysql(engine, FakeSource(LAST), EMAIL, before, dry_run=False) == 0


@pytest.mark.usefixtures("last")
def test_a_video_course_is_an_audio_course_marked_video(engine: Engine) -> None:
    assert run_last(engine) == 0
    with Session(engine) as session:
        joy = session.scalars(select(AudioCourse).where(AudioCourse.name == "Joy of Mathematics")).one()
        assert (joy.video, joy.great_courses_id, joy.minutes, joy.rating, joy.review) == (True, 1411, 740, 9, "Lovely")
        assert ([p.name for p in joy.lecturers], [f.path for f in joy.files]) == (
            ["Robert Greenberg"],
            ["/v/01.mp4", "/v/02.mp4"],
        )
        assert [c.organization.name for c in joy.credits if c.organization] == ["The Teaching Company"]
        assert not any(c.video for c in session.scalars(select(AudioCourse).where(AudioCourse.name != "Joy of Mathematics")))


@pytest.mark.usefixtures("last")
def test_a_talk_is_a_row_of_talks_and_watched_again_another(engine: Engine) -> None:
    assert run_last(engine) == 0
    with Session(engine) as session:
        first, again, show = session.scalars(select(Talk).order_by(Talk.date_utcz)).all()
        assert (first.name, first.kind, str(first.date_utcz), first.rating) == (
            "A TED talk",
            "video",
            "2011-01-01 08:00:00",
            None,
        )
        assert (again.name, str(again.date_utcz), again.rating, again.review) == ("A TED talk", "2012-02-02 08:00:00", 6, "Fine")
        # the one watched again has its ids too, a row of its own
        assert [e.code for e in first.external_ids] == [e.code for e in again.external_ids] == ["talk"]
        assert (show.kind, show.minutes, show.size, show.parts, show.language) == ("show", 41, 900, 2, "en")
        assert [(c.person.name if c.person else "", c.role.name) for c in show.credits] == [("Adel", "Participant")]
        assert ([e.code for e in show.external_ids], [f.path for f in show.files]) == (
            ["hkjvWzJ2e3Q"],
            ["/s/01.mp3", "/s/02.mp3"],
        )
        assert (show.location and show.location.name, show.device and show.device.name) == ("Home", "Laptop")
    assert became(engine, "TbWkWork")[41][:2] == (LEGACY_IMPORTED, "talks")
    assert became(engine, "TbWkWorkView")[6][:2] == (LEGACY_IMPORTED, "talks")
    assert became(engine, "TbWkWorkChapter")[10][:2] == (LEGACY_MERGED, "media_files")
    for table in (
        "TbWkWork",
        "TbWkWorkExternal",
        "TbWkWorkContrib",
        "TbWkWorkChapter",
        "TbWkWorkView",
        "TbWkWorkViewPerson",
        "TbWkWorkReview",
    ):
        assert LEGACY_LANDED not in {state for state, *_ in became(engine, table).values()}, table
    # the empty tag group stays as it landed, for good
    assert became(engine, "TbTgTagGrp") == {1: (LEGACY_KEPT, "", None, "")}


@pytest.mark.usefixtures("last")
def test_the_reconciliation_agrees_and_finds_what_is_lost(engine: Engine) -> None:
    assert run_last(engine) == 0
    with Session(engine) as session:
        owner = legacy.find_owner(session, EMAIL)
        check = reconcile.Reconciler(session, owner.id, FakeSource(LAST))
        assert [line for line in [*check.found(), *check.totals()] if not line.ok] == []
        # the show, field by field: its name, its viewing, its id and its credit
        spots = check.spot(41)
        assert {spot.field for spot in spots} >= {"name", "language", "viewing 8: when (UTC)", "id youtube_video_id", "credit 5"}
        assert [spot for spot in spots if not spot.ok] == []
        session.delete(session.scalars(select(Talk).where(Talk.kind == "show")).one())
        session.flush()
        check = reconcile.Reconciler(session, owner.id, FakeSource(LAST))
        wrong = {line.what for line in [*check.found(), *check.totals()] if not line.ok}
        assert {"TbWkWork", "works: audio show", "viewings: audio show", "credits: Participant"} <= wrong
        assert not all(spot.ok for spot in check.spot(41))


@pytest.mark.usefixtures("last")
def test_the_audit_sees_every_column_and_finds_a_value_that_is_not_here(engine: Engine) -> None:
    assert run_last(engine) == 0
    with Session(engine) as session:
        owner = legacy.find_owner(session, EMAIL)
        columns = {(c.table, c.column): c for c in audit.Audit(session, owner.id, FakeSource(LAST)).run()}
        assert [c for c in columns.values() if c.rule == "NO RULE"] == []
        before = columns["TbWkWork", "name"]
        assert before.filled > 0
        assert before.differ == 0
        session.execute(text("update talks set name = 'Another name' where kind = 'show'"))
        session.flush()
        after = audit.Audit(session, owner.id, FakeSource(LAST)).run()
        assert next(c for c in after if (c.table, c.column) == ("TbWkWork", "name")).differ == 1


@pytest.mark.usefixtures("last")
def test_every_value_puts_what_the_audit_found_in_a_table_of_ours(engine: Engine) -> None:
    assert run_last(engine) == 0
    assert import_mysql.import_mysql(engine, FakeSource(LAST), EMAIL, EVERY_STAGE, dry_run=False) == 0
    with Session(engine) as session:
        owner = legacy.find_owner(session, EMAIL)
        columns = audit.Audit(session, owner.id, FakeSource(LAST)).run()
        assert [(c.table, c.column, c.rule, c.differing) for c in columns if c.differ] == []
        # the tag group is a row of ours now, and a second run changes nothing
        assert became(engine, "TbTgTagGrp")[1][0] == LEGACY_IMPORTED
    assert import_mysql.import_mysql(engine, FakeSource(LAST), EMAIL, EVERY_STAGE, dry_run=False) == 0


def test_a_tag_group_with_tags_stops_the_last_works(engine: Engine, admin_id: int) -> None:
    with Session(engine) as session:
        session.add(Person(owner_id=admin_id, first_name="Dana", surname="Levi", is_self=True))
        session.commit()
    tagged = {**LAST, "TbTgTag": [{"id": 1}]}
    assert import_mysql.import_mysql(engine, FakeSource(tagged), EMAIL, LAND, dry_run=False) == 0
    assert import_mysql.import_mysql(engine, FakeSource(tagged), EMAIL, LAST_STAGE, dry_run=False) == 1


@pytest.mark.usefixtures("last")
def test_the_last_works_again_change_nothing(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_last(engine) == 0
    capsys.readouterr()
    assert run_last(engine) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Talk)) == 3
    out = capsys.readouterr().out
    assert "0 video courses added" in out
    assert "0 talks added" in out


@pytest.mark.usefixtures("last")
def test_a_dry_run_of_the_last_works_adds_none(engine: Engine) -> None:
    assert run_last(engine, dry_run=True) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Talk)) == 0
    assert became(engine, "TbWkWork")[41][0] == LEGACY_LANDED


def test_a_film_says_its_titles_its_people_and_how_it_is_known(app: webtest.TestApp, engine: Engine) -> None:
    sign_in_admin(app, engine)
    film = app.post_json(
        "/api/films", {"name": "Heat", "kind": "film", "minutes": 170, "titles": "Heat - La sfida\nHeat  1995\n"}, status=201
    ).json
    assert (film["minutes"], film["titles"], film["credits"], film["known_by"]) == (
        170,
        ["Heat - La sfida", "Heat 1995"],
        [],
        [],
    )
    # not sent, they stay
    assert app.put_json(f"/api/films/{film['id']}", {"name": "Heat", "kind": "film"}).json["titles"] == [
        "Heat - La sfida",
        "Heat 1995",
    ]
    watch = app.post_json(
        "/api/film-watches", {"film_id": film["id"], "remark": "with Adel", "tickets": 2, "language": "he"}, status=201
    ).json
    assert (watch["remark"], watch["tickets"], watch["language"], watch["minutes"], watch["reviewed"]) == (
        "with Adel",
        2,
        "he",
        170,
        "",
    )
    app.put_json(f"/api/film-watches/{watch['id']}", {"film_id": film["id"], "language": "xx"}, status=400)
    with Session(engine) as session:
        # a review written at 23:30 in UTC was written the next day in Israel, where the watch was
        seen = session.get_one(FilmWatch, watch["id"])
        seen.reviewed_utcz, seen.date_timezone = naive_utc(2015, 3, 3, 23, 30), "Asia/Jerusalem"
        session.commit()
    assert app.get("/api/film-watches").json[0]["reviewed"] == "2015-03-04"
    with Session(engine) as session:
        owner = session.scalars(select(User)).one().id
        bob = Person(owner_id=owner, first_name="Bob")
        role, kind = CreditRole(slug="director", name="Movie Director"), EvidenceKind(name="view_cinema")
        session.add_all([bob, role, kind])
        session.flush()
        session.add_all(
            [
                Credit(owner_id=owner, film_id=film["id"], person=bob, role=role),
                Evidence(owner_id=owner, film_id=film["id"], kind=kind),
            ]
        )
        session.commit()
        bob_id = bob.id
    [listed] = app.get("/api/films").json
    assert (listed["credits"], listed["known_by"]) == ([{"id": bob_id, "name": "Bob", "role": "Movie Director"}], ["view_cinema"])


# ─── where MySQL is not: the rows that landed are the old database ──────────


@pytest.mark.usefixtures("reel")
def test_a_stage_runs_from_the_rows_that_landed(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    source = legacy.LandedSource(engine, EMAIL)
    assert source.tables() == sorted(REEL)
    assert source.ids("TbWkWork") == [10, 11, 12, 13]
    assert [row["name"] for row in source.rows("TbWkWork")] == ["Heat", "Fresh", "Contact", "Dune"]
    assert source.definition("TbWkWork")
    capsys.readouterr()
    assert import_mysql.import_mysql(engine, source, EMAIL, FILMS, dry_run=False) == 0
    out = capsys.readouterr().out
    assert f"the old database as it landed for {EMAIL} into" in out
    assert "2 films added, 1 films already there" in out
    assert ", 0 not here yet" in out


@pytest.mark.usefixtures("tube")
def test_what_landed_is_checked_against_itself_with_its_blobs(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    # a logo landed as what is kept of its bytes, which the check takes as it is
    assert check_mysql_import.check(engine, legacy.LandedSource(engine, EMAIL), EMAIL, safe=True) == 0
    assert "safe here" in capsys.readouterr().out


def test_the_rows_that_landed_are_of_an_account_there_is(engine: Engine) -> None:
    with pytest.raises(legacy.LegacyError, match=r"no account for nobody@example\.com"):
        legacy.LandedSource(engine, "nobody@example.com")
