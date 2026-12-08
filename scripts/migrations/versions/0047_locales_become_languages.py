"""
The languages are called languages: the locales table is renamed languages,
and so is every column that points at it (users.locale, library_works'
title_locale and original_locale, the locale of library_work_titles,
library_reads, library_ownings, person_names and spoken_languages, and
country_languages.locale_code), with the constraints named after them. The
rows are untouched: a rename moves nothing. A check an admin turned off
keeps its new name (locale-scripts is language-scripts).

A language is English or Hebrew; a locale is a language as it is used
somewhere (en_US). The table always held the first.

A rename serves neither the code before it nor the code after it in both
orders: deploy, then run this at once. The site fails in between.
"""

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

OLD, NEW = "locale", "language"
# the columns that point at a language: table, as it was, as it is
COLUMNS = (
    ("users", "locale", "language"),
    ("library_works", "title_locale", "title_language"),
    ("library_works", "original_locale", "original_language"),
    ("library_work_titles", "locale", "language"),
    ("library_reads", "locale", "language"),
    ("library_ownings", "locale", "language"),
    ("person_names", "locale", "language"),
    ("spoken_languages", "locale", "language"),
    ("country_languages", "locale_code", "language_code"),
)
# the unique constraints named after such a column: table, as it was, as it is, its columns as they are
UNIQUES = (
    ("library_work_titles", "uq_work_title_locale", "uq_work_title_language", ("work_id", "language")),
    ("library_ownings", "uq_library_owning_locale", "uq_library_owning_language", ("owner_id", "work_id", "language")),
    ("person_names", "uq_person_name_locale", "uq_person_name_language", ("person_id", "language")),
    ("spoken_languages", "uq_spoken_language_locale", "uq_spoken_language_language", ("owner_id", "language")),
)
# the one foreign key the models name
NAMED_KEY = ("spoken_languages", "fk_spoken_languages_locale", "fk_spoken_languages_language", "language")
# the checks named after the table
CHECKS = (("locale-scripts", "language-scripts"), ("locale-native-names", "language-native-names"))


def _swapped(rows: tuple[tuple[str, ...], ...], *, back: bool) -> list[tuple[str, str, str]]:
    """ (table, from, to) of each row, the other way round when going back. """
    return [(row[0], row[2], row[1]) if back else (row[0], row[1], row[2]) for row in rows]


def _rename(*, back: bool) -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    was, now = ("languages", "locales") if back else ("locales", "languages")
    # what a column that is called language now is called once this is done
    word = OLD if back else NEW
    if was not in set(inspector.get_table_names()):
        # a database marked as being at an older step may already have the tables of today
        return
    postgres = bind.dialect.name == "postgresql"
    op.rename_table(was, now)
    if postgres:
        bind.execute(sa.text(f"ALTER TABLE {now} RENAME CONSTRAINT {was}_pkey TO {now}_pkey"))
        bind.execute(sa.text(f"ALTER TABLE {now} RENAME CONSTRAINT {was}_name_key TO {now}_name_key"))
    for table, old, new in _swapped(COLUMNS, back=back):
        bind.execute(sa.text(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}"))
        if postgres:
            # the keys the database named itself, after the column
            for key in sa.inspect(bind).get_foreign_keys(table):
                if key["name"] == f"{table}_{old}_fkey":
                    bind.execute(sa.text(f"ALTER TABLE {table} RENAME CONSTRAINT {table}_{old}_fkey TO {table}_{new}_fkey"))
    key_table, key_old, key_new = _swapped((NAMED_KEY[:3],), back=back)[0]
    if postgres:
        for table, old, new in _swapped(tuple(row[:3] for row in UNIQUES), back=back):
            bind.execute(sa.text(f"ALTER TABLE {table} RENAME CONSTRAINT {old} TO {new}"))
        bind.execute(sa.text(f"ALTER TABLE {key_table} RENAME CONSTRAINT {key_old} TO {key_new}"))
    else:
        # sqlite cannot rename a constraint: the table is copied, with the constraint under its new name
        for (table, old, new), row in zip(_swapped(tuple(row[:3] for row in UNIQUES), back=back), UNIQUES, strict=True):
            columns = [column.replace(NEW, word) for column in row[3]]
            with op.batch_alter_table(table) as batch:
                batch.drop_constraint(old, type_="unique")
                batch.create_unique_constraint(new, columns)
                if table == key_table:
                    batch.drop_constraint(key_old, type_="foreignkey")
                    batch.create_foreign_key(key_new, now, [NAMED_KEY[3].replace(NEW, word)], ["code"])
    for old, new in [(b, a) if back else (a, b) for a, b in CHECKS]:
        bind.execute(sa.text("UPDATE disabled_checks SET check_name = :new WHERE check_name = :old"), {"old": old, "new": new})


def upgrade() -> None:
    _rename(back=False)


def downgrade() -> None:
    _rename(back=True)
