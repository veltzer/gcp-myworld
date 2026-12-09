"""
A place for every value of the old MySQL database that had none (adds,
before the deploy; scripts/audit_mysql.py found them): how long a work runs
in seconds (seconds), when its name, other titles, length and size were
last refreshed (*_checked_utcz), a clip's size, a film's parts, a course's
remark, an audio book version's own title, when a reading was finished and
its review written, a language's ISO 639-2 name, the honorifics and what
they mean (honorifics), and the old database's tag group (tag_groups) with
the works in it (tag_group_id).
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def _seconds() -> sa.Column[Any]:
    return sa.Column("seconds", sa.Double(), nullable=True)


def _checked(what: str) -> sa.Column[Any]:
    return sa.Column(f"{what}_checked_utcz", sa.DateTime(), nullable=True)


def _text(name: str, length: int | None = None) -> sa.Column[Any]:
    kind = sa.String(length=length) if length else sa.Text()
    return sa.Column(name, kind, nullable=False, server_default="")


# the columns each table gets
COLUMNS = {
    "films": lambda: [
        _seconds(),
        sa.Column("parts", sa.Integer(), nullable=True),
        _checked("name"),
        _checked("titles"),
        _checked("length"),
    ],
    "youtube_videos": lambda: [
        _seconds(),
        sa.Column("size", sa.BigInteger(), nullable=True),
        _checked("length"),
        _checked("size"),
    ],
    "audio_courses": lambda: [_seconds(), _checked("length"), _text("remark")],
    "audio_book_versions": lambda: [_seconds(), _checked("length"), _text("title", 500)],
    "talks": lambda: [_seconds(), _checked("length"), _checked("size")],
    "library_reads": lambda: [
        sa.Column("read_utcz", sa.DateTime(), nullable=True),
        sa.Column("reviewed_utcz", sa.DateTime(), nullable=True),
    ],
    "languages": lambda: [_text("iso_name", 200)],
}
# the tables whose rows may be in a tag group
TAGGED = ("audio_courses", "audio_book_listens", "talks")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "honorifics" not in tables:
        op.create_table(
            "honorifics",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=50), nullable=False, unique=True),
            sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        )
    if "tag_groups" not in tables:
        op.create_table(
            "tag_groups",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index("ix_tag_groups_owner_id", "tag_groups", ["owner_id"])
    for table, columns in COLUMNS.items():
        there = {column["name"] for column in inspector.get_columns(table)}
        wanted = [column for column in columns() if column.name not in there]
        if wanted:
            with op.batch_alter_table(table) as batch:
                for column in wanted:
                    batch.add_column(column)
    for table in TAGGED:
        if "tag_group_id" in {column["name"] for column in inspector.get_columns(table)}:
            continue
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("tag_group_id", sa.Integer(), nullable=True))
            batch.create_index(f"ix_{table}_tag_group_id", ["tag_group_id"])
            batch.create_foreign_key(f"fk_{table}_tag_group_id", "tag_groups", ["tag_group_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    for table in TAGGED:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_tag_group_id", type_="foreignkey")
            batch.drop_index(f"ix_{table}_tag_group_id")
            batch.drop_column("tag_group_id")
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for column in columns():
                batch.drop_column(column.name)
    op.drop_index("ix_tag_groups_owner_id", table_name="tag_groups")
    op.drop_table("tag_groups")
    op.drop_table("honorifics")
