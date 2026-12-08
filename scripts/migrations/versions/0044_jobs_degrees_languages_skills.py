"""
Jobs, degrees, spoken languages and skills (adds, before the deploy): what a
CV says of an account, each its own. A job: what the user was there, the
organization (one deleted leaves no one known), its kind, from when to when,
where, what the work was and a remark. A degree: its name, its field, the
school, from when to when and a remark. A spoken language: one of the shared
languages (once in an account), how well and a remark. A skill: its name
(once in an account), its area and a remark.
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "jobs" not in tables:
        op.create_table(
            "jobs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(length=300), nullable=False, server_default=""),
            sa.Column(
                "organization_id",
                sa.Integer(),
                sa.ForeignKey("organizations.id", ondelete="SET NULL", name="fk_jobs_organization_id"),
                nullable=True,
            ),
            sa.Column("kind", sa.String(length=50), nullable=False, server_default=""),
            sa.Column("location", sa.String(length=300), nullable=False, server_default=""),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.Column("started", sa.String(length=10), nullable=False, server_default=""),
            sa.Column("ended", sa.String(length=10), nullable=False, server_default=""),
        )
        op.create_index("ix_jobs_owner_id", "jobs", ["owner_id"])
        op.create_index("ix_jobs_organization_id", "jobs", ["organization_id"])
    if "degrees" not in tables:
        op.create_table(
            "degrees",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=300), nullable=False),
            sa.Column("field", sa.String(length=300), nullable=False, server_default=""),
            sa.Column(
                "organization_id",
                sa.Integer(),
                sa.ForeignKey("organizations.id", ondelete="SET NULL", name="fk_degrees_organization_id"),
                nullable=True,
            ),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.Column("started", sa.String(length=10), nullable=False, server_default=""),
            sa.Column("ended", sa.String(length=10), nullable=False, server_default=""),
        )
        op.create_index("ix_degrees_owner_id", "degrees", ["owner_id"])
        op.create_index("ix_degrees_organization_id", "degrees", ["organization_id"])
    if "spoken_languages" not in tables:
        op.create_table(
            "spoken_languages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "locale", sa.String(length=10), sa.ForeignKey("locales.code", name="fk_spoken_languages_locale"), nullable=False
            ),
            sa.Column("level", sa.String(length=20), nullable=False, server_default=""),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.UniqueConstraint("owner_id", "locale", name="uq_spoken_language_locale"),
        )
        op.create_index("ix_spoken_languages_owner_id", "spoken_languages", ["owner_id"])
    if "skills" not in tables:
        op.create_table(
            "skills",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=300), nullable=False),
            sa.Column("area", sa.String(length=100), nullable=False, server_default=""),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.UniqueConstraint("owner_id", "name", name="uq_skill_name"),
        )
        op.create_index("ix_skills_owner_id", "skills", ["owner_id"])


def downgrade() -> None:
    op.drop_table("skills")
    op.drop_table("spoken_languages")
    op.drop_table("degrees")
    op.drop_table("jobs")
