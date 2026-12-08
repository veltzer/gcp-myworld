"""
What the books and articles of the old MySQL database need (adds, before
the deploy; plan.md, stage 11).

A work of the library gets its page on the web (an article's address); a
reading where it was read and on what (one of the user's locations and
devices); an id on another site can be of a work of the library.
"""

import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def _columns(inspector: sa.Inspector, table: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "url" not in _columns(inspector, "library_works"):
        with op.batch_alter_table("library_works") as batch:
            batch.add_column(sa.Column("url", sa.String(length=1000), nullable=False, server_default=""))
    if "device_id" not in _columns(inspector, "library_reads"):
        with op.batch_alter_table("library_reads") as batch:
            batch.add_column(sa.Column("device_id", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("location_id", sa.Integer(), nullable=True))
            batch.create_index("ix_library_reads_location_id", ["location_id"])
            batch.create_foreign_key("fk_library_reads_device_id", "devices", ["device_id"], ["id"], ondelete="SET NULL")
            batch.create_foreign_key("fk_library_reads_location_id", "locations", ["location_id"], ["id"], ondelete="SET NULL")
    if "library_work_id" not in _columns(inspector, "external_ids"):
        with op.batch_alter_table("external_ids") as batch:
            batch.add_column(sa.Column("library_work_id", sa.Integer(), nullable=True))
            batch.create_index("ix_external_ids_library_work_id", ["library_work_id"])
            batch.create_foreign_key(
                "fk_external_ids_library_work_id", "library_works", ["library_work_id"], ["id"], ondelete="CASCADE"
            )


def downgrade() -> None:
    # an id of a work of the library has no place without its column
    op.execute("DELETE FROM external_ids WHERE library_work_id IS NOT NULL")
    with op.batch_alter_table("external_ids") as batch:
        batch.drop_constraint("fk_external_ids_library_work_id", type_="foreignkey")
        batch.drop_index("ix_external_ids_library_work_id")
        batch.drop_column("library_work_id")
    with op.batch_alter_table("library_reads") as batch:
        batch.drop_constraint("fk_library_reads_location_id", type_="foreignkey")
        batch.drop_constraint("fk_library_reads_device_id", type_="foreignkey")
        batch.drop_index("ix_library_reads_location_id")
        batch.drop_column("location_id")
        batch.drop_column("device_id")
    with op.batch_alter_table("library_works") as batch:
        batch.drop_column("url")
