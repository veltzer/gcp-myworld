"""
The rows of the old MySQL database, as they were (adds, before the deploy):
legacy_rows keeps each row of each of its tables whole (the table, its id
there, its columns as JSON), once per account by table and id, with what
became of it (landed, imported, merged, kept) and the row of ours it became
or was folded into. scripts/import_mysql.py fills it (plan.md).
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "legacy_rows" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "legacy_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("target_table", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.UniqueConstraint("owner_id", "source_table", "source_id", name="uq_legacy_row_source"),
        sa.CheckConstraint("state IN ('landed', 'imported', 'merged', 'kept')", name="ck_legacy_row_state"),
    )
    op.create_index("ix_legacy_rows_owner_id", "legacy_rows", ["owner_id"])


def downgrade() -> None:
    op.drop_table("legacy_rows")
