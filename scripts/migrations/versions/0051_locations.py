"""
Locations, and what the devices of the old MySQL database say (adds, before
the deploy; plan.md, stage 6). Where something was watched or heard was a
text of its row ("Home", "Night Walks"); it is now a row of locations, the
user's own list, which the five tables point to (location_id). Every text
there is becomes a location of its account and its rows point to it. The
texts stay until 0052, after the deploy, with a default so that the new
code, which no longer writes them, can add rows. Devices get the slug and
the four flags the old database kept.
"""

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

# the tables that say where, and the text column that said it
WHERE = (
    ("audio_courses", "listened_at"),
    ("audio_book_listens", "listened_at"),
    ("episodes_heard", "listened_at"),
    ("youtube_videos", "watched_at"),
    ("film_watches", "watched_at"),
)
DEVICE_FLAGS = ("is_video", "is_audio", "is_text", "is_browser")


def to_locations(bind: sa.Connection) -> None:
    """Every text that says where, of a row that points to no location yet, is a location of its account, and the row points to it."""
    have = {(owner, name): row_id for row_id, owner, name in bind.execute(sa.text("SELECT id, owner_id, name FROM locations"))}
    for table, column in WHERE:
        if column not in {c["name"] for c in sa.inspect(bind).get_columns(table)}:
            continue
        said = bind.execute(
            sa.text(f"SELECT DISTINCT owner_id, {column} FROM {table} WHERE {column} <> '' AND location_id IS NULL")
        ).all()
        for owner, written in said:
            name = " ".join(written.split())
            if not name:
                continue
            if (owner, name) not in have:
                bind.execute(
                    sa.text("INSERT INTO locations (owner_id, name, description) VALUES (:owner, :name, '')"),
                    {"owner": owner, "name": name},
                )
                have[(owner, name)] = bind.execute(
                    sa.text("SELECT id FROM locations WHERE owner_id = :owner AND name = :name"), {"owner": owner, "name": name}
                ).scalar_one()
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET location_id = :location WHERE owner_id = :owner AND {column} = :written AND location_id IS NULL"
                ),
                {"location": have[(owner, name)], "owner": owner, "written": written},
            )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "locations" not in set(inspector.get_table_names()):
        op.create_table(
            "locations",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("slug", sa.String(length=100), nullable=False, server_default=""),
            sa.Column("is_video", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.UniqueConstraint("owner_id", "name", name="uq_location_name"),
        )
        op.create_index("ix_locations_owner_id", "locations", ["owner_id"])
    device_columns = {column["name"] for column in inspector.get_columns("devices")}
    if "slug" not in device_columns:
        op.add_column("devices", sa.Column("slug", sa.String(length=100), nullable=False, server_default=""))
    for flag in DEVICE_FLAGS:
        if flag not in device_columns:
            op.add_column("devices", sa.Column(flag, sa.Boolean(), nullable=False, server_default=sa.false()))
    for table, column in WHERE:
        if "location_id" in {c["name"] for c in inspector.get_columns(table)}:
            continue
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("location_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(f"fk_{table}_location_id", "locations", ["location_id"], ["id"], ondelete="SET NULL")
            batch.create_index(f"ix_{table}_location_id", ["location_id"])
            # the code after this migration no longer writes the text
            batch.alter_column(column, existing_type=sa.String(length=100), existing_nullable=False, server_default="")
    to_locations(bind)


def downgrade() -> None:
    for table, _column in WHERE:
        with op.batch_alter_table(table) as batch:
            batch.drop_index(f"ix_{table}_location_id")
            batch.drop_constraint(f"fk_{table}_location_id", type_="foreignkey")
            batch.drop_column("location_id")
    with op.batch_alter_table("devices") as batch:
        for column in ("slug", *DEVICE_FLAGS):
            batch.drop_column(column)
    op.drop_table("locations")
