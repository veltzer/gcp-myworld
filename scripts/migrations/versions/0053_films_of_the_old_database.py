"""
What the films of the old MySQL database need (adds, before the deploy;
plan.md, stage 7): how long a film runs and the other titles it goes by
(film_titles), who did what in it (credits) and how the user knows they
saw it (evidence), and of a watch its remark, the language it was watched
in, the tickets bought and when its review was written.
"""

import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

WATCH_COLUMNS = ("remark", "language", "tickets", "reviewed_utcz")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "minutes" not in {column["name"] for column in inspector.get_columns("films")}:
        op.add_column("films", sa.Column("minutes", sa.Integer(), nullable=True))
    if "film_titles" not in tables:
        op.create_table(
            "film_titles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("film_id", sa.Integer(), sa.ForeignKey("films.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(length=500), nullable=False),
            sa.UniqueConstraint("film_id", "title", name="uq_film_title"),
        )
        op.create_index("ix_film_titles_film_id", "film_titles", ["film_id"])
    if "credits" not in tables:
        op.create_table(
            "credits",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role_id", sa.Integer(), sa.ForeignKey("credit_roles.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("person_id", sa.Integer(), sa.ForeignKey("people.id", ondelete="CASCADE"), nullable=False),
            sa.Column("film_id", sa.Integer(), sa.ForeignKey("films.id", ondelete="CASCADE"), nullable=True),
            sa.Column("checked_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("owner_id", "film_id", "person_id", "role_id", name="uq_credit"),
        )
        for column in ("owner_id", "role_id", "person_id", "film_id"):
            op.create_index(f"ix_credits_{column}", "credits", [column])
    if "evidence" not in tables:
        op.create_table(
            "evidence",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind_id", sa.Integer(), sa.ForeignKey("evidence_kinds.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("film_id", sa.Integer(), sa.ForeignKey("films.id", ondelete="CASCADE"), nullable=True),
            sa.UniqueConstraint("owner_id", "film_id", "kind_id", name="uq_evidence"),
        )
        for column in ("owner_id", "kind_id", "film_id"):
            op.create_index(f"ix_evidence_{column}", "evidence", [column])
    if "remark" not in {column["name"] for column in inspector.get_columns("film_watches")}:
        with op.batch_alter_table("film_watches") as batch:
            batch.add_column(sa.Column("remark", sa.Text(), nullable=False, server_default=""))
            batch.add_column(sa.Column("language", sa.String(length=10), nullable=True))
            batch.add_column(sa.Column("tickets", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("reviewed_utcz", sa.DateTime(), nullable=True))
            batch.create_foreign_key("fk_film_watches_language", "languages", ["language"], ["code"])


def downgrade() -> None:
    with op.batch_alter_table("film_watches") as batch:
        batch.drop_constraint("fk_film_watches_language", type_="foreignkey")
        for column in WATCH_COLUMNS:
            batch.drop_column(column)
    for table in ("evidence", "credits", "film_titles"):
        op.drop_table(table)
    with op.batch_alter_table("films") as batch:
        batch.drop_column("minutes")
