"""
What the YouTube clips and the audio courses of the old MySQL database
need (adds, before the deploy; plan.md, stages 8 and 9).

A YouTube video watched again is another row (the old database has ten
watched more than once), so a video is no longer once per account: the
unique constraint becomes a plain index. A video gets who watched it with
the user (youtube_video_companions), when its review was written, the
language it was watched in and a remark.

An audio course gets how long it runs, how many bytes and parts it is,
the language it was heard in and when its review was written; its files
(media_files), its ids on other sites (external_ids.audio_course_id), and
who made it: a credit can now be an organization's (credits.organization_id,
person_id no longer required) and of an audio course.
"""

import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

COURSE_COLUMNS = ("minutes", "size", "parts", "language", "reviewed_utcz")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "media_files" not in tables:
        op.create_table(
            "media_files",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("audio_course_id", sa.Integer(), sa.ForeignKey("audio_courses.id", ondelete="CASCADE"), nullable=True),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("path", sa.String(length=1024), nullable=False),
            sa.UniqueConstraint("audio_course_id", "position", "path", name="uq_media_file"),
        )
        op.create_index("ix_media_files_owner_id", "media_files", ["owner_id"])
        op.create_index("ix_media_files_audio_course_id", "media_files", ["audio_course_id"])
    if "youtube_video_companions" not in tables:
        op.create_table(
            "youtube_video_companions",
            sa.Column(
                "youtube_video_id",
                sa.Integer(),
                sa.ForeignKey("youtube_videos.id", ondelete="CASCADE", name="fk_youtube_video_companions_youtube_video_id"),
                primary_key=True,
            ),
            sa.Column(
                "person_id",
                sa.Integer(),
                sa.ForeignKey("people.id", ondelete="CASCADE", name="fk_youtube_video_companions_person_id"),
                primary_key=True,
            ),
        )
    if "minutes" not in {column["name"] for column in inspector.get_columns("audio_courses")}:
        with op.batch_alter_table("audio_courses") as batch:
            batch.add_column(sa.Column("minutes", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("size", sa.BigInteger(), nullable=True))
            batch.add_column(sa.Column("parts", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("language", sa.String(length=10), nullable=True))
            batch.add_column(sa.Column("reviewed_utcz", sa.DateTime(), nullable=True))
            batch.create_foreign_key("fk_audio_courses_language", "languages", ["language"], ["code"])
    if "organization_id" not in {column["name"] for column in inspector.get_columns("credits")}:
        with op.batch_alter_table("credits") as batch:
            batch.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("audio_course_id", sa.Integer(), nullable=True))
            batch.alter_column("person_id", existing_type=sa.Integer(), nullable=True)
            batch.create_index("ix_credits_organization_id", ["organization_id"])
            batch.create_index("ix_credits_audio_course_id", ["audio_course_id"])
            batch.create_foreign_key(
                "fk_credits_organization_id", "organizations", ["organization_id"], ["id"], ondelete="CASCADE"
            )
            batch.create_foreign_key(
                "fk_credits_audio_course_id", "audio_courses", ["audio_course_id"], ["id"], ondelete="CASCADE"
            )
            batch.create_check_constraint("ck_credit_someone", "person_id IS NOT NULL OR organization_id IS NOT NULL")
    if "audio_course_id" not in {column["name"] for column in inspector.get_columns("external_ids")}:
        with op.batch_alter_table("external_ids") as batch:
            batch.add_column(sa.Column("audio_course_id", sa.Integer(), nullable=True))
            batch.create_index("ix_external_ids_audio_course_id", ["audio_course_id"])
            batch.create_foreign_key(
                "fk_external_ids_audio_course_id", "audio_courses", ["audio_course_id"], ["id"], ondelete="CASCADE"
            )
    if "reviewed_utcz" not in {column["name"] for column in inspector.get_columns("youtube_videos")}:
        with op.batch_alter_table("youtube_videos") as batch:
            batch.add_column(sa.Column("reviewed_utcz", sa.DateTime(), nullable=True))
            batch.add_column(sa.Column("language", sa.String(length=10), nullable=True))
            batch.add_column(sa.Column("remark", sa.Text(), nullable=False, server_default=""))
            batch.create_foreign_key("fk_youtube_videos_language", "languages", ["language"], ["code"])
            batch.drop_constraint("uq_youtube_video_id", type_="unique")
            batch.create_index("ix_youtube_videos_owner_youtube_id", ["owner_id", "youtube_id"])


def downgrade() -> None:
    # a video watched more than once cannot be once again: its later rows go
    op.execute("DELETE FROM youtube_videos WHERE id NOT IN (SELECT min(id) FROM youtube_videos GROUP BY owner_id, youtube_id)")
    with op.batch_alter_table("youtube_videos") as batch:
        batch.drop_index("ix_youtube_videos_owner_youtube_id")
        batch.create_unique_constraint("uq_youtube_video_id", ["owner_id", "youtube_id"])
        batch.drop_constraint("fk_youtube_videos_language", type_="foreignkey")
        for column in ("reviewed_utcz", "language", "remark"):
            batch.drop_column(column)
    with op.batch_alter_table("external_ids") as batch:
        batch.drop_constraint("fk_external_ids_audio_course_id", type_="foreignkey")
        batch.drop_index("ix_external_ids_audio_course_id")
        batch.drop_column("audio_course_id")
    # a credit of an organization has no place without its column
    op.execute("DELETE FROM credits WHERE person_id IS NULL")
    with op.batch_alter_table("credits") as batch:
        batch.drop_constraint("ck_credit_someone", type_="check")
        batch.drop_constraint("fk_credits_audio_course_id", type_="foreignkey")
        batch.drop_constraint("fk_credits_organization_id", type_="foreignkey")
        batch.drop_index("ix_credits_organization_id")
        batch.drop_index("ix_credits_audio_course_id")
        batch.alter_column("person_id", existing_type=sa.Integer(), nullable=False)
        batch.drop_column("audio_course_id")
        batch.drop_column("organization_id")
    with op.batch_alter_table("audio_courses") as batch:
        batch.drop_constraint("fk_audio_courses_language", type_="foreignkey")
        for column in COURSE_COLUMNS:
            batch.drop_column(column)
    op.drop_table("youtube_video_companions")
    op.drop_table("media_files")
