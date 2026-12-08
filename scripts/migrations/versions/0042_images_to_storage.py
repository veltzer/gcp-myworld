"""
The bytes of the images go to the store (myworld.storage), the first step
(before the deploy): every image is kept there under its hash, and the
images table may from now on have a row with no bytes, which is what the
new code writes. The old code goes on reading and writing the bytes in the
table until the deploy; 0043 takes them out of it.

What an image is called is the hash of its bytes, so the hash a row says
is made right here, from the bytes: an old import may have said another.

Run through scripts/migrate.sh, which names the store with the database:
the bucket of .gcp.conf, or the directory beside the local sqlite file.
"""

import hashlib

import sqlalchemy as sa
from alembic import op

from myworld import storage

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

# how many images are read at a time: a photo is megabytes
BATCH = 50


def to_storage(bind: sa.Connection) -> int:
    """
    Keep in the store every image whose bytes the table has and the store
    lacks, and make each such row say the hash of its bytes. Returns how
    many rows have bytes.
    """
    kept = storage.current().names()
    images = sa.table("images", sa.column("id"), sa.column("content_type"), sa.column("sha256"), sa.column("data"))
    last = 0
    count = 0
    while True:
        rows = bind.execute(
            sa.select(images.c.id, images.c.content_type, images.c.sha256, images.c.data)
            .where(images.c.id > last, images.c.data.is_not(None))
            .order_by(images.c.id)
            .limit(BATCH),
        ).all()
        if not rows:
            return count
        missing: dict[str, bytes] = {}
        for image_id, content_type, sha256, data in rows:
            found = hashlib.sha256(data).hexdigest()
            if found != sha256:
                bind.execute(sa.update(images).where(images.c.id == image_id).values(sha256=found))
            name = storage.name_of(found, content_type)
            if name not in kept:
                missing[name] = bytes(data)
        storage.send(missing)
        kept |= set(missing)
        count += len(rows)
        last = rows[-1][0]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "data" not in {column["name"] for column in inspector.get_columns("images")}:
        # a database made by the models after the bytes had gone
        return
    to_storage(bind)
    indexes = {index["name"] for index in inspector.get_indexes("images")}
    with op.batch_alter_table("images") as batch:
        batch.alter_column("data", existing_type=sa.LargeBinary(), nullable=True)
        if "ix_images_sha256" not in indexes:
            batch.create_index("ix_images_sha256", ["sha256"])


def downgrade() -> None:
    raise NotImplementedError("0042 keeps the images in the store: the table would lack the bytes of those added since")
