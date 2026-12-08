"""
The texts that said where go, the second step (after the deploy; plan.md,
stage 6): what the old code wrote between 0051 and the deploy becomes
locations too, every row that said where is checked to point to a
location, and the text columns are dropped.
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    first = context.script.get_revision(down_revision).module
    # what 0051 did, again: for the rows added since
    first.to_locations(bind)
    for table, column in first.WHERE:
        if column not in {c["name"] for c in sa.inspect(bind).get_columns(table)}:
            continue
        lost = bind.execute(
            sa.text(f"SELECT count(*) FROM {table} WHERE trim({column}) <> '' AND location_id IS NULL")
        ).scalar_one()
        if lost:
            raise RuntimeError(f"{lost} rows of {table} say where in {column} and point to no location: the text stays")
        with op.batch_alter_table(table) as batch:
            batch.drop_column(column)


def downgrade() -> None:
    bind = op.get_bind()
    for table, column in context.script.get_revision(down_revision).module.WHERE:
        op.add_column(table, sa.Column(column, sa.String(length=100), nullable=False, server_default=""))
        # the text says again what the location is called
        bind.execute(
            sa.text(
                f"UPDATE {table} SET {column} = (SELECT name FROM locations WHERE locations.id = {table}.location_id)"
                " WHERE location_id IS NOT NULL"
            )
        )
