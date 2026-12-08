#!/usr/bin/env python

"""
Set the store of the images (src/myworld/storage.py) against the images
table: delete the bytes no row names, and say which rows have no bytes.

Bytes are left with no row when an upload was never saved, when an account
was deleted (the database deletes its images' rows itself, and the app does
not see them go), or when the store could not be reached as a row went. A
row with no bytes is a picture that shows as broken; nothing here can mend
it, so it is only said.

  scripts/sweep_images.py            delete the bytes no row names
  scripts/sweep_images.py --dry-run  only say what would be deleted

The database is DATABASE_URL (default: the local sqlite file) and the store
is the one that goes with it; for the live site run it through
scripts/with_cloud.sh scripts/sweep_images.py. Do not run it while images
are being added (an import, an upload): bytes are kept before their row is,
and would be taken for bytes no row names. Exits 1 when a row has no bytes.
"""

import argparse
import os
import sys
from pathlib import Path

# the myworld package is in src/, not installed (see scripts/check.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import select
from sqlalchemy.orm import Session

from myworld import storage
from myworld.models import Image, make_engine

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1] if __doc__ else None)
    parser.add_argument("--dry-run", action="store_true", help="only say what would be deleted")
    args = parser.parse_args()
    engine = make_engine()
    try:
        with Session(engine) as session:
            rows = {storage.name(image): image.id for image in session.scalars(select(Image).order_by(Image.id.desc()))}
    finally:
        engine.dispose()
    kept = storage.current().names()
    unnamed = sorted(kept - set(rows))
    lost = sorted(set(rows) - kept)
    for name in unnamed:
        print(f"{'would delete' if args.dry_run else 'deleting'} {name}")
    if not args.dry_run:
        storage.remove(unnamed)
    for name in lost:
        print(f"image {rows[name]} has no bytes in the store ({name})")
    print(
        f"{len(rows)} images named by rows, {len(unnamed)} named by none{'' if args.dry_run else ', deleted'}, {len(lost)} rows with no bytes"
    )
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
