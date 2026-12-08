"""
The works left for the end of the old MySQL database (adds, before the
deploy; plan.md, stage 14): video courses are audio courses marked as
video, and talks (a TED talk, a conference talk, a lecture, a radio show,
an essay read aloud) are a table of their own, with their credits, their
ids on other sites and their files.
"""

import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def _columns(inspector: sa.Inspector, table: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "video" not in _columns(inspector, "audio_courses"):
        with op.batch_alter_table("audio_courses") as batch:
            batch.add_column(sa.Column("video", sa.Boolean(), nullable=False, server_default=sa.false()))
    if "talks" not in inspector.get_table_names():
        op.create_table(
            "talks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(length=20), nullable=False, server_default="video"),
            sa.Column("name", sa.String(length=500), nullable=False),
            sa.Column("rating", sa.Integer(), nullable=True),
            sa.Column("review", sa.Text(), nullable=False, server_default=""),
            sa.Column("reviewed_utcz", sa.DateTime(), nullable=True),
            sa.Column(
                "device_id",
                sa.Integer(),
                sa.ForeignKey("devices.id", ondelete="SET NULL", name="fk_talks_device_id"),
                nullable=True,
            ),
            sa.Column(
                "location_id",
                sa.Integer(),
                sa.ForeignKey("locations.id", ondelete="SET NULL", name="fk_talks_location_id"),
                nullable=True,
            ),
            sa.Column("language", sa.String(length=10), sa.ForeignKey("languages.code", name="fk_talks_language"), nullable=True),
            sa.Column("minutes", sa.Integer(), nullable=True),
            sa.Column("size", sa.BigInteger(), nullable=True),
            sa.Column("parts", sa.Integer(), nullable=True),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.Column("date_utcz", sa.DateTime(), nullable=True),
            sa.Column("date_ymd", sa.Date(), nullable=True),
            sa.Column("date_my", sa.String(length=7), nullable=False),
            sa.Column("date_y", sa.Integer(), nullable=True),
            sa.Column("date_timezone", sa.String(length=64), nullable=False),
            sa.CheckConstraint("rating IS NULL OR (rating >= 1 AND rating <= 10)", name="ck_talk_rating_range"),
        )
        op.create_index("ix_talks_owner_id", "talks", ["owner_id"])
        op.create_index("ix_talks_device_id", "talks", ["device_id"])
        op.create_index("ix_talks_location_id", "talks", ["location_id"])
    for table, unique in (("credits", None), ("external_ids", None), ("media_files", "uq_media_file_of_talk")):
        if "talk_id" in _columns(inspector, table):
            continue
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("talk_id", sa.Integer(), nullable=True))
            batch.create_index(f"ix_{table}_talk_id", ["talk_id"])
            batch.create_foreign_key(f"fk_{table}_talk_id", "talks", ["talk_id"], ["id"], ondelete="CASCADE")
            if unique:
                batch.create_unique_constraint(unique, ["talk_id", "position", "path"])


def downgrade() -> None:
    # a file, a credit or an id of a talk has no place without its column
    for table, unique in (("media_files", "uq_media_file_of_talk"), ("external_ids", None), ("credits", None)):
        op.execute(f"DELETE FROM {table} WHERE talk_id IS NOT NULL")
        with op.batch_alter_table(table) as batch:
            if unique:
                batch.drop_constraint(unique, type_="unique")
            batch.drop_constraint(f"fk_{table}_talk_id", type_="foreignkey")
            batch.drop_index(f"ix_{table}_talk_id")
            batch.drop_column("talk_id")
    op.drop_table("talks")
    with op.batch_alter_table("audio_courses") as batch:
        batch.drop_column("video")
