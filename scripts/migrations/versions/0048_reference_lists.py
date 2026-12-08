"""
The reference lists of the old MySQL database (adds, before the deploy;
plan.md, stage 3), shared by every account: external_kinds, the kinds of id
on other sites, each with the address its ids have there; credit_roles, what
someone did in a work; evidence_kinds, the ways a work is known to have been
seen or to be had. And legacy_rows.target_key: what a landed row became,
where a number cannot say it (a language's code).
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "external_kinds" not in tables:
        op.create_table(
            "external_kinds",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=50), nullable=False, unique=True),
            sa.Column("label", sa.String(length=100), nullable=False, server_default=""),
            sa.Column("template", sa.String(length=300), nullable=False, server_default=""),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        )
    if "credit_roles" not in tables:
        op.create_table(
            "credit_roles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("slug", sa.String(length=50), nullable=False, unique=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
    if "evidence_kinds" not in tables:
        op.create_table(
            "evidence_kinds",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=100), nullable=False, unique=True),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
        )
    if "target_key" not in {column["name"] for column in inspector.get_columns("legacy_rows")}:
        op.add_column("legacy_rows", sa.Column("target_key", sa.String(length=100), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("legacy_rows") as batch:
        batch.drop_column("target_key")
    op.drop_table("evidence_kinds")
    op.drop_table("credit_roles")
    op.drop_table("external_kinds")
