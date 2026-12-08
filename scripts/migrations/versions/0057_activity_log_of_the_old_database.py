"""
The activity log of the old MySQL database (adds, before the deploy;
plan.md, stage 12): the activities the user keeps a log of, and each time
one was done, when, where and with a remark.
"""

import sqlalchemy as sa
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "activities" not in tables:
        op.create_table(
            "activities",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.UniqueConstraint("owner_id", "name", name="uq_activity_name"),
        )
        op.create_index("ix_activities_owner_id", "activities", ["owner_id"])
    if "activity_log" not in tables:
        op.create_table(
            "activity_log",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "activity_id",
                sa.Integer(),
                sa.ForeignKey("activities.id", ondelete="RESTRICT", name="fk_activity_log_activity_id"),
                nullable=False,
            ),
            sa.Column(
                "location_id",
                sa.Integer(),
                sa.ForeignKey("locations.id", ondelete="SET NULL", name="fk_activity_log_location_id"),
                nullable=True,
            ),
            sa.Column("remark", sa.Text(), nullable=False, server_default=""),
            sa.Column("date_utcz", sa.DateTime(), nullable=True),
            sa.Column("date_ymd", sa.Date(), nullable=True),
            sa.Column("date_my", sa.String(length=7), nullable=False),
            sa.Column("date_y", sa.Integer(), nullable=True),
            sa.Column("date_timezone", sa.String(length=64), nullable=False),
        )
        op.create_index("ix_activity_log_owner_id", "activity_log", ["owner_id"])
        op.create_index("ix_activity_log_activity_id", "activity_log", ["activity_id"])
        op.create_index("ix_activity_log_location_id", "activity_log", ["location_id"])


def downgrade() -> None:
    op.drop_table("activity_log")
    op.drop_table("activities")
