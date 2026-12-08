"""
What the audio books of the old MySQL database need (adds, before the
deploy; plan.md, stage 10).

A version of an audio book gets how many bytes its files are and the
language it is in; a listen the language it was heard in and a remark;
what a user thinks of a book when the review was written. A credit can be
of an audio book (its author, translator, publisher) or of a version of
it (its narrator, producer); an id on another site of an audio book; and
a file of a version of one.
"""

import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def _columns(inspector: sa.Inspector, table: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "size" not in _columns(inspector, "audio_book_versions"):
        with op.batch_alter_table("audio_book_versions") as batch:
            batch.add_column(sa.Column("size", sa.BigInteger(), nullable=True))
            batch.add_column(sa.Column("language", sa.String(length=10), nullable=True))
            batch.create_foreign_key("fk_audio_book_versions_language", "languages", ["language"], ["code"])
    if "language" not in _columns(inspector, "audio_book_listens"):
        with op.batch_alter_table("audio_book_listens") as batch:
            batch.add_column(sa.Column("language", sa.String(length=10), nullable=True))
            batch.add_column(sa.Column("remark", sa.Text(), nullable=False, server_default=""))
            batch.create_foreign_key("fk_audio_book_listens_language", "languages", ["language"], ["code"])
    if "reviewed_utcz" not in _columns(inspector, "audio_books_heard"):
        with op.batch_alter_table("audio_books_heard") as batch:
            batch.add_column(sa.Column("reviewed_utcz", sa.DateTime(), nullable=True))
    if "audio_book_id" not in _columns(inspector, "credits"):
        with op.batch_alter_table("credits") as batch:
            batch.add_column(sa.Column("audio_book_id", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("audio_book_version_id", sa.Integer(), nullable=True))
            batch.create_index("ix_credits_audio_book_id", ["audio_book_id"])
            batch.create_index("ix_credits_audio_book_version_id", ["audio_book_version_id"])
            batch.create_foreign_key("fk_credits_audio_book_id", "audio_books", ["audio_book_id"], ["id"], ondelete="CASCADE")
            batch.create_foreign_key(
                "fk_credits_audio_book_version_id", "audio_book_versions", ["audio_book_version_id"], ["id"], ondelete="CASCADE"
            )
    if "audio_book_id" not in _columns(inspector, "external_ids"):
        with op.batch_alter_table("external_ids") as batch:
            batch.add_column(sa.Column("audio_book_id", sa.Integer(), nullable=True))
            batch.create_index("ix_external_ids_audio_book_id", ["audio_book_id"])
            batch.create_foreign_key(
                "fk_external_ids_audio_book_id", "audio_books", ["audio_book_id"], ["id"], ondelete="CASCADE"
            )
    if "audio_book_version_id" not in _columns(inspector, "media_files"):
        with op.batch_alter_table("media_files") as batch:
            batch.add_column(sa.Column("audio_book_version_id", sa.Integer(), nullable=True))
            batch.create_index("ix_media_files_audio_book_version_id", ["audio_book_version_id"])
            batch.create_foreign_key(
                "fk_media_files_audio_book_version_id",
                "audio_book_versions",
                ["audio_book_version_id"],
                ["id"],
                ondelete="CASCADE",
            )
            batch.create_unique_constraint("uq_media_file_of_version", ["audio_book_version_id", "position", "path"])


def downgrade() -> None:
    # a file, a credit or an id of an audio book has no place without its column
    op.execute("DELETE FROM media_files WHERE audio_book_version_id IS NOT NULL")
    with op.batch_alter_table("media_files") as batch:
        batch.drop_constraint("uq_media_file_of_version", type_="unique")
        batch.drop_constraint("fk_media_files_audio_book_version_id", type_="foreignkey")
        batch.drop_index("ix_media_files_audio_book_version_id")
        batch.drop_column("audio_book_version_id")
    op.execute("DELETE FROM external_ids WHERE audio_book_id IS NOT NULL")
    with op.batch_alter_table("external_ids") as batch:
        batch.drop_constraint("fk_external_ids_audio_book_id", type_="foreignkey")
        batch.drop_index("ix_external_ids_audio_book_id")
        batch.drop_column("audio_book_id")
    op.execute("DELETE FROM credits WHERE audio_book_id IS NOT NULL OR audio_book_version_id IS NOT NULL")
    with op.batch_alter_table("credits") as batch:
        batch.drop_constraint("fk_credits_audio_book_version_id", type_="foreignkey")
        batch.drop_constraint("fk_credits_audio_book_id", type_="foreignkey")
        batch.drop_index("ix_credits_audio_book_version_id")
        batch.drop_index("ix_credits_audio_book_id")
        batch.drop_column("audio_book_version_id")
        batch.drop_column("audio_book_id")
    with op.batch_alter_table("audio_books_heard") as batch:
        batch.drop_column("reviewed_utcz")
    with op.batch_alter_table("audio_book_listens") as batch:
        batch.drop_constraint("fk_audio_book_listens_language", type_="foreignkey")
        batch.drop_column("remark")
        batch.drop_column("language")
    with op.batch_alter_table("audio_book_versions") as batch:
        batch.drop_constraint("fk_audio_book_versions_language", type_="foreignkey")
        batch.drop_column("language")
        batch.drop_column("size")
