"""
What the people of the old MySQL database need (adds, before the deploy;
plan.md, stage 5): people.ordinal, which of several people of the same name
one is; and external_ids, the ids a person has on other sites, each of a
kind (external_kinds), with when it was last checked.
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "ordinal" not in {column["name"] for column in inspector.get_columns("people")}:
        op.add_column("people", sa.Column("ordinal", sa.Integer(), nullable=True))
    if "external_ids" not in set(inspector.get_table_names()):
        op.create_table(
            "external_ids",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind_id", sa.Integer(), sa.ForeignKey("external_kinds.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("code", sa.String(length=300), nullable=False),
            sa.Column("checked_at", sa.DateTime(), nullable=True),
            sa.Column("person_id", sa.Integer(), sa.ForeignKey("people.id", ondelete="CASCADE"), nullable=True),
        )
        for column in ("owner_id", "kind_id", "person_id"):
            op.create_index(f"ix_external_ids_{column}", "external_ids", [column])


def downgrade() -> None:
    op.drop_table("external_ids")
    with op.batch_alter_table("people") as batch:
        batch.drop_column("ordinal")
