#!/usr/bin/env python
"""
What the ops job runs (scripts/cloud_run.sh starts it): one of the scripts
of scripts/, beside the database, where a statement costs a millisecond
and not the 150 a round trip from a desk through the Cloud SQL proxy does.

The environment says what to do:

  OPS_ARGV    the script and its arguments, a JSON list, base64
  OPS_BUCKET  the bucket runs keep their files in (gcp_ops_bucket)
  OPS_RUN     this run's name: its files are under runs/<name>/ there

The files under runs/<name>/in/ are fetched into a folder the script finds
in OPS_IN; what the script writes into the folder OPS_OUT is kept under
runs/<name>/out/, with what it printed (output.txt) and how it ended
(status, its exit code). The script is run from the root of the code, as
it is at a desk.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from google.cloud import storage

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


class JobError(Exception):
    """The run cannot be done as asked; the message says why."""


def command() -> list[str]:
    """The script to run and its arguments, as OPS_ARGV says: a script of scripts/, and no other program."""
    try:
        argv = json.loads(base64.b64decode(os.environ["OPS_ARGV"]))
    except (KeyError, ValueError) as e:
        raise JobError(f"OPS_ARGV: expected a JSON list, base64 ({e})") from e
    if not isinstance(argv, list) or not argv or not all(isinstance(word, str) for word in argv):
        raise JobError("OPS_ARGV: expected a list of a script and its arguments")
    script = (ROOT / argv[0]).resolve()
    if SCRIPTS not in script.parents or not script.is_file():
        raise JobError(f"{argv[0]}: not a script of scripts/")
    return [str(script), *argv[1:]]


def fetch(bucket: storage.Bucket, prefix: str, folder: Path) -> int:
    """The files of the run, into folder; how many."""
    fetched = 0
    for blob in bucket.list_blobs(prefix=prefix):
        name = blob.name.removeprefix(prefix)
        if not name or name.endswith("/"):
            continue
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        blob.download_to_filename(str(target))
        fetched += 1
    return fetched


def keep(bucket: storage.Bucket, prefix: str, folder: Path) -> None:
    """What is in folder, kept under prefix."""
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            bucket.blob(f"{prefix}{path.relative_to(folder).as_posix()}").upload_from_filename(str(path))


def run(argv: list[str], folder_in: Path, folder_out: Path) -> int:
    """Run the script, its output printed as it comes and written to output.txt; its exit code."""
    env = {**os.environ, "OPS_IN": str(folder_in), "OPS_OUT": str(folder_out), "PYTHONUNBUFFERED": "1"}
    with (folder_out / "output.txt").open("w", encoding="utf-8") as kept:
        process = subprocess.Popen(
            [sys.executable, *argv], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            kept.write(line)
        return process.wait()


def main() -> int:
    try:
        argv = command()
        bucket = storage.Client().bucket(os.environ["OPS_BUCKET"])
        prefix = f"runs/{os.environ['OPS_RUN']}/"
    except (JobError, KeyError) as e:
        print(f"job: {e}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as work:
        folder_in, folder_out = Path(work) / "in", Path(work) / "out"
        folder_in.mkdir()
        folder_out.mkdir()
        fetch(bucket, f"{prefix}in/", folder_in)
        status = run(argv, folder_in, folder_out)
        (folder_out / "status").write_text(f"{status}\n", encoding="utf-8")
        keep(bucket, f"{prefix}out/", folder_out)
    return status


if __name__ == "__main__":
    sys.exit(main())
