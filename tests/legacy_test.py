"""
The import of the old MySQL database (plan.md): the rows as they land
(legacy_rows), the frame of the importer (scripts/import_mysql.py) and the
count of how far it is (scripts/check_mysql_import.py), against a source
that is shaped like the old database and is not MySQL.
"""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import check_mysql_import
import import_mysql
import legacy
from myworld.models import LEGACY_IMPORTED, LEGACY_KEPT, LEGACY_LANDED, LEGACY_MERGED, LegacyRow, User

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

EMAIL = "me@example.com"


class FakeSource:
    """ What the old database has, said by a test: the ids of the rows of each table. """

    def __init__(self, tables: dict[str, list[int]]) -> None:
        self.rows = tables

    def describe(self) -> str:
        return "a fake MySQL"

    def tables(self) -> list[str]:
        return sorted(self.rows)

    def ids(self, table: str) -> list[int]:
        return sorted(self.rows[table])


# a small old database: works, the people who made them, and a table with nothing in it
OLD: dict[str, list[int]] = {"TbIdPerson": [1, 2], "TbRsTag": [], "TbWkWork": [3, 5, 8]}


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
    for table, ids in OLD.items():
        for source_id in ids:
            land(engine, owner_id, table, source_id, state)


def count(engine: Engine) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(LegacyRow)) or 0


def tallies(engine: Engine, owner_id: int) -> dict[str, legacy.Tally]:
    with Session(engine) as session:
        return {tally.table: tally for tally in legacy.tallies(session, session.get_one(User, owner_id), FakeSource(OLD))}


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
        session.add(LegacyRow(owner_id=owner_id, source_table="TbWkWork", source_id=3, data={"id": 3, "name": "Brazil", "length": None}))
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


# ─── the tallies ─────────────────────────────────────────────────────────────

def test_nothing_landed_is_all_missing(engine: Engine, owner_id: int) -> None:
    found = tallies(engine, owner_id)
    assert list(found) == ["TbIdPerson", "TbRsTag", "TbWkWork"]
    assert (found["TbWkWork"].source, found["TbWkWork"].here, found["TbWkWork"].missing, found["TbWkWork"].unknown) == (3, 0, 3, 0)
    assert not found["TbWkWork"].whole
    # a table with no rows has nothing to wait for
    assert found["TbRsTag"].whole
    whole = legacy.total(list(found.values()))
    assert legacy.summary(whole) == "5 rows: 0 landed, 0 imported, 0 merged, 0 kept, 5 not here yet"


def test_a_table_is_whole_when_every_row_is_here_and_none_is_merely_landed(engine: Engine, owner_id: int) -> None:
    land(engine, owner_id, "TbWkWork", 3, LEGACY_IMPORTED)
    land(engine, owner_id, "TbWkWork", 5, LEGACY_MERGED)
    land(engine, owner_id, "TbWkWork", 8)
    found = tallies(engine, owner_id)["TbWkWork"]
    assert found.states == {LEGACY_LANDED: 1, LEGACY_IMPORTED: 1, LEGACY_MERGED: 1, LEGACY_KEPT: 0}
    assert (found.missing, found.whole) == (0, False)
    with Session(engine) as session:
        session.scalars(select(LegacyRow).where(LegacyRow.source_id == 8)).one().state = LEGACY_KEPT
        session.commit()
    assert tallies(engine, owner_id)["TbWkWork"].whole


def test_what_is_here_and_not_in_the_source_is_unknown(engine: Engine, owner_id: int) -> None:
    for source_id in OLD["TbWkWork"]:
        land(engine, owner_id, "TbWkWork", source_id, LEGACY_IMPORTED)
    # a row of a table the source has, and one of a table it does not
    land(engine, owner_id, "TbWkWork", 13, LEGACY_IMPORTED)
    land(engine, owner_id, "TbGone", 1, LEGACY_KEPT)
    found = tallies(engine, owner_id)
    assert (found["TbWkWork"].unknown, found["TbWkWork"].whole) == (1, False)
    assert (found["TbGone"].source, found["TbGone"].unknown, found["TbGone"].whole) == (0, 1, False)
    assert legacy.summary(legacy.total(list(found.values()))).endswith("2 not here yet, 2 here that the source does not have")


def test_the_rows_of_another_account_are_not_counted(engine: Engine, owner_id: int) -> None:
    with Session(engine) as session:
        other = User(email="other@example.com")
        session.add(other)
        session.commit()
        land_all(engine, other.id, LEGACY_IMPORTED)
    assert legacy.total(list(tallies(engine, owner_id).values())).here == 0


def test_the_tallies_are_printed_as_a_table_with_the_total_last(engine: Engine, owner_id: int) -> None:
    land(engine, owner_id, "TbWkWork", 3, LEGACY_IMPORTED)
    lines = legacy.table_lines(list(tallies(engine, owner_id).values()))
    assert [line.split() for line in lines] == [
        ["table", "source", "landed", "imported", "merged", "kept", "missing", "unknown"],
        ["TbIdPerson", "2", "0", "0", "0", "0", "2", "0"],
        ["TbRsTag", "0", "0", "0", "0", "0", "0", "0"],
        ["TbWkWork", "3", "0", "1", "0", "0", "2", "0"],
        ["3", "tables", "5", "0", "1", "0", "0", "4", "0"],
    ]
    # the columns line up: the last one is set to the right, so every line is as long
    assert len({len(line) for line in lines}) == 1


def test_a_name_is_quoted_whatever_is_in_it() -> None:
    assert legacy.quoted("TbWkWork") == "`TbWkWork`"
    assert legacy.quoted("odd`name") == "`odd``name`"


# ─── the importer's frame ────────────────────────────────────────────────────

def add_a_row(session: Session, owner: User, source: legacy.Source) -> dict[str, int]:
    """ A stage for the tests: lands the first row of the first table that has one. """
    table = next(name for name in source.tables() if source.ids(name))
    session.add(LegacyRow(owner_id=owner.id, source_table=table, source_id=source.ids(table)[0], data={}))
    return {"rows landed": 1}


STAGE = import_mysql.Stage("land-one", "land one row", add_a_row)


def test_a_run_with_no_stage_reads_both_and_changes_nothing(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [], dry_run=False) == 0
    assert count(engine) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"a fake MySQL into sqlite://, for {EMAIL} (account {owner_id})"
    assert out[1] == "no stage was asked for, so nothing was changed. The stages: none is written yet"
    assert out[2] == "3 tables, 5 rows: 0 landed, 0 imported, 0 merged, 0 kept, 5 not here yet"


@pytest.mark.usefixtures("owner_id")
def test_a_stage_is_done_and_kept(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [STAGE], dry_run=False) == 0
    assert count(engine) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "--land-one: 1 rows landed"
    assert out[2] == "3 tables, 5 rows: 1 landed, 0 imported, 0 merged, 0 kept, 4 not here yet"


@pytest.mark.usefixtures("owner_id")
def test_a_dry_run_says_what_it_did_and_rolls_it_back(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert import_mysql.import_mysql(engine, FakeSource(OLD), EMAIL, [STAGE], dry_run=True) == 0
    assert count(engine) == 0
    assert capsys.readouterr().out.splitlines()[2] == "3 tables, 5 rows: 1 landed, 0 imported, 0 merged, 0 kept, 4 not here yet (dry run: rolled back)"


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
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"a fake MySQL in sqlite://, for {EMAIL} (account {owner_id})"
    assert out[-1] == "not whole: 2 of 3 tables have rows that are missing, merely landed or unknown"
    assert count(engine) == 0


def test_the_check_fails_while_a_row_is_merely_landed(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    land_all(engine, owner_id, LEGACY_LANDED)
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith("not whole: 2 of 3 tables")


def test_the_check_passes_when_every_row_is_accounted_for(engine: Engine, owner_id: int, capsys: pytest.CaptureFixture[str]) -> None:
    land_all(engine, owner_id, LEGACY_IMPORTED)
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "whole: every row of the 3 tables is here and accounted for"


def test_the_check_fails_on_a_row_the_source_does_not_have(engine: Engine, owner_id: int) -> None:
    land_all(engine, owner_id, LEGACY_KEPT)
    land(engine, owner_id, "TbWkWork", 13, LEGACY_KEPT)
    assert check_mysql_import.check(engine, FakeSource(OLD), EMAIL) == 1


def test_the_check_of_an_account_that_is_not_there_is_an_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_mysql_import.check(engine, FakeSource(OLD), "nobody@example.com") == 1
    assert capsys.readouterr().err == "check_mysql_import: no account for nobody@example.com: sign in once first\n"
