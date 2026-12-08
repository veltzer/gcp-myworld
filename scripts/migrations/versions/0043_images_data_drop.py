"""
The bytes of the images go to the store, the second step (after the
deploy): the images the old code added between 0042 and the deploy are kept
in the store too, every row is checked to have its bytes there, and the
bytes go from the table.

On PostgreSQL the table still takes the room the bytes took until it is
written afresh, which no migration can do (it runs in a transaction):
scripts/migrate.sh does it once the migrations are through.
"""

import sqlalchemy as sa
from alembic import context, op

from myworld import storage

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "data" not in {column["name"] for column in sa.inspect(bind).get_columns("images")}:
        return
    # what 0042 did, again: for the images added since
    context.script.get_revision(down_revision).module.to_storage(bind)
    kept = storage.current().names()
    rows = bind.execute(sa.text("SELECT id, sha256, content_type FROM images ORDER BY id")).all()
    lost = [image_id for image_id, sha256, content_type in rows if storage.name_of(sha256, content_type) not in kept]
    if lost:
        raise RuntimeError(
            f"{len(lost)} images have no bytes in the store, the first of them image {min(lost)}: the table keeps its bytes"
        )
    with op.batch_alter_table("images") as batch:
        batch.drop_column("data")


def downgrade() -> None:
    raise NotImplementedError("0043 drops the bytes of the images, which are in the store now")
