#!/usr/bin/env python
"""
Say what files a run of the ops job was sent (scripts/cloud_run.sh --file):
each with its size and its SHA-256, printed and written to manifest.txt in
the folder that comes back (--out). For checking that a file arrived whole
before a script that reads it is run, and that the job's files work at all:

  scripts/cloud_run.sh --file dump.sql.gz --out /tmp/back scripts/job_files.py
"""

import hashlib
import os
import sys
from pathlib import Path


def main() -> int:
    try:
        folder_in, folder_out = Path(os.environ["OPS_IN"]), Path(os.environ["OPS_OUT"])
    except KeyError as e:
        print(f"job_files: {e} is not set: this is run in the ops job, by scripts/cloud_run.sh", file=sys.stderr)
        return 2
    lines = []
    for path in sorted(folder_in.rglob("*")):
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as file:
                for chunk in iter(lambda: file.read(1 << 20), b""):
                    digest.update(chunk)
            lines.append(f"{digest.hexdigest()}  {path.stat().st_size:>12,}  {path.relative_to(folder_in).as_posix()}")
    print("\n".join(lines) if lines else "no files were sent")
    (folder_out / "manifest.txt").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
