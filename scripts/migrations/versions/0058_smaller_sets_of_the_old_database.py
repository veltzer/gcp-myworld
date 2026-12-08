"""
The smaller sets of the old MySQL database (adds, before the deploy;
plan.md, stage 13): the music the user played, the courses they teach, a
graph and its points, named colors, calendars and backups.
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def _owner() -> sa.Column[Any]:
    return sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def _text(name: str, length: int | None = None) -> sa.Column[Any]:
    kind = sa.Text() if length is None else sa.String(length=length)
    return sa.Column(name, kind, nullable=False, server_default="")


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "music_plays" not in tables:
        op.create_table(
            "music_plays",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            _text("title", 300),
            _text("track", 100),
            _text("artist", 300),
            _text("album", 300),
            _text("year", 20),
            _text("genre", 100),
            _text("comment"),
            _text("path", 1024),
            sa.Column("date_utcz", sa.DateTime(), nullable=True),
            sa.Column("date_ymd", sa.Date(), nullable=True),
            sa.Column("date_my", sa.String(length=7), nullable=False),
            sa.Column("date_y", sa.Integer(), nullable=True),
            sa.Column("date_timezone", sa.String(length=64), nullable=False),
        )
        op.create_index("ix_music_plays_owner_id", "music_plays", ["owner_id"])
    if "taught_courses" not in tables:
        op.create_table(
            "taught_courses",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            _text("category", 100),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.UniqueConstraint("owner_id", "category", "name", name="uq_taught_course"),
        )
        op.create_index("ix_taught_courses_owner_id", "taught_courses", ["owner_id"])
    if "graphs" not in tables:
        op.create_table(
            "graphs",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            sa.Column("name", sa.String(length=200), nullable=False),
            _text("description"),
            _text("remark"),
            sa.UniqueConstraint("owner_id", "name", name="uq_graph_name"),
        )
        op.create_index("ix_graphs_owner_id", "graphs", ["owner_id"])
    if "graph_points" not in tables:
        op.create_table(
            "graph_points",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "graph_id",
                sa.Integer(),
                sa.ForeignKey("graphs.id", ondelete="CASCADE", name="fk_graph_points_graph_id"),
                nullable=False,
            ),
            sa.Column("at_utcz", sa.DateTime(), nullable=False),
            sa.Column("value", sa.Integer(), nullable=False),
            _text("tag", 256),
        )
        op.create_index("ix_graph_points_graph_id", "graph_points", ["graph_id"])
    if "colors" not in tables:
        op.create_table(
            "colors",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("red", sa.Integer(), nullable=False),
            sa.Column("green", sa.Integer(), nullable=False),
            sa.Column("blue", sa.Integer(), nullable=False),
            sa.Column("added_utcz", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("owner_id", "name", name="uq_color_name"),
            sa.CheckConstraint(
                "red BETWEEN 0 AND 255 AND green BETWEEN 0 AND 255 AND blue BETWEEN 0 AND 255", name="ck_color_components"
            ),
        )
        op.create_index("ix_colors_owner_id", "colors", ["owner_id"])
    if "calendars" not in tables:
        op.create_table(
            "calendars",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.UniqueConstraint("owner_id", "name", name="uq_calendar_name"),
        )
        op.create_index("ix_calendars_owner_id", "calendars", ["owner_id"])
    if "backups" not in tables:
        op.create_table(
            "backups",
            sa.Column("id", sa.Integer(), primary_key=True),
            _owner(),
            sa.Column("at_utcz", sa.DateTime(), nullable=False),
            _text("remark"),
        )
        op.create_index("ix_backups_owner_id", "backups", ["owner_id"])


def downgrade() -> None:
    for table in ("backups", "calendars", "colors", "graph_points", "graphs", "taught_courses", "music_plays"):
        op.drop_table(table)
