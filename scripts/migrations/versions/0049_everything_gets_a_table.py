"""
Every row of the old MySQL database goes into a table of ours (adds, before
the deploy; plan.md, decided on 2026-12-08): genres, media_kinds and
work_kinds, shared by every account, for the lists that had none; and the
two three-letter codes of a language (languages.iso_639_2b, iso_639_2t), so
that every language of ISO 639-2 can be one of ours.
"""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

FLAGS = ("is_video", "is_audio", "is_live", "is_text", "is_study")
CODES = ("iso_639_2b", "iso_639_2t")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "genres" not in tables:
        op.create_table(
            "genres",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("slug", sa.String(length=100), nullable=False, unique=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        )
    if "media_kinds" not in tables:
        op.create_table(
            "media_kinds",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
    if "work_kinds" not in tables:
        op.create_table(
            "work_kinds",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            *(sa.Column(flag, sa.Boolean(), nullable=False, server_default=sa.false()) for flag in FLAGS),
        )
    have = {column["name"] for column in inspector.get_columns("languages")}
    for code in CODES:
        if code not in have:
            op.add_column("languages", sa.Column(code, sa.String(length=10), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("languages") as batch:
        for code in CODES:
            batch.drop_column(code)
    op.drop_table("work_kinds")
    op.drop_table("media_kinds")
    op.drop_table("genres")
