"""
The tables of the old MySQL database (adds, before the deploy):
legacy_tables keeps, once per account by its name, how each was defined
there and how many rows it had when it was landed, so a table that was
empty is known to have been. scripts/import_mysql.py --land fills it
(plan.md).
"""

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "legacy_tables" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "legacy_tables",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("rows", sa.Integer(), nullable=False),
        sa.UniqueConstraint("owner_id", "name", name="uq_legacy_table_name"),
    )
    op.create_index("ix_legacy_tables_owner_id", "legacy_tables", ["owner_id"])


def downgrade() -> None:
    op.drop_table("legacy_tables")
