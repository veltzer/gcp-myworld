"""
Where the bytes of the images are kept: a Cloud Storage bucket for the
site, a directory beside the sqlite file in development and in the tests.
The images table keeps what an image is (whose, its type, its hash), never
its bytes.

An image is named after what it is: the SHA-256 of its bytes, with the
extension of its type. So an address shows the same picture for ever and
may be kept for ever by whoever fetched it; a picture that changes has
another name. The same picture uploaded twice, by one account or by two,
is one object, and it goes when the last row that names it goes.

The browser fetches an image from the bucket itself, which anyone may read
by a name (nobody may list them): the app only says the address, to those
who may see the row that shows the image. A name cannot be guessed, and
that is all that keeps an image private: whoever was given an address has
the picture for as long as it is kept. The app, the import job and the
scripts write to the bucket, the first two as the service account. A
Directory is served by the app itself (myworld.pictures), the way the
bucket would.

The store in use is one for the process (current): the bucket BUCKET names
(gcp_bucket in .gcp.conf), which goes with a database that is not the local
one, or the directory beside the local sqlite file.
"""

import hashlib
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import google.cloud.exceptions as gcs_exceptions
import google.cloud.storage as gcs
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from myworld.logos import SVG_TYPE
from myworld.models import Image, database_url

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

logger = logging.getLogger(__name__)

# what the bucket and the app say of an image: a name never changes what it shows
CACHE_CONTROL = "public, max-age=31536000, immutable"
# the types an image is kept as, and what its name ends with
EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", SVG_TYPE: ".svg"}
# what an image is called: no path separators, so a name is a file of the directory
NAME = re.compile(r"[0-9a-f]{64}\.[a-z]+")
# how many images are sent, fetched or deleted at a time: each is a trip to the bucket
WORKERS = 16
SQLITE = "sqlite:///"
# where the app serves the images of a Directory: this, then the image's name
LOCAL_ADDRESS = "/images/"
# in a session's info: the names of the images whose rows it has deleted and not yet committed
DELETED = "images_deleted"


class StorageError(Exception):
    pass


def name_of(sha256: str, content_type: str) -> str:
    """ What the image with this hash and type is called. """
    extension = EXTENSIONS.get(content_type)
    if extension is None:
        raise StorageError(f"{content_type!r} is not a type an image is kept as")
    name = sha256 + extension
    if not NAME.fullmatch(name):
        raise StorageError(f"not the hash of an image: {sha256!r}")
    return name


def name(image: Image) -> str:
    return name_of(image.sha256, image.content_type)


def content_type_of(name: str) -> str:
    extension = Path(name).suffix
    found = next((content_type for content_type, known in EXTENSIONS.items() if known == extension), None)
    if found is None or not NAME.fullmatch(name):
        raise StorageError(f"not the name of an image: {name}")
    return found


class Store(Protocol):
    # where its images are fetched from: this, then the image's name
    address: str

    def names(self) -> set[str]:
        """ The name of every image there is. """

    def put(self, name: str, data: bytes) -> None:
        """ Keep the image under its name; its type is the one its name says. """

    def get(self, name: str) -> bytes:
        """ The bytes of the image. """

    def delete(self, name: str) -> None:
        """ Delete the image; one that is not there is fine. """


class Directory:
    """ Development and tests: the images are the files of a directory. """

    address = LOCAL_ADDRESS

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    @classmethod
    def local(cls) -> Directory:
        """ The directory beside the local sqlite file. """
        url = database_url()
        if not url.startswith(SQLITE) or url == SQLITE + ":memory:":
            raise StorageError(f"{url}: not a sqlite file, so there is no directory beside it for the images")
        return cls(Path(url.removeprefix(SQLITE)).parent / "images")

    def path(self, name: str) -> Path:
        content_type_of(name)
        return self.directory / name

    def names(self) -> set[str]:
        return {path.name for path in self.directory.iterdir()}

    def put(self, name: str, data: bytes) -> None:
        self.path(name).write_bytes(data)

    def get(self, name: str) -> bytes:
        return self.path(name).read_bytes()

    def delete(self, name: str) -> None:
        self.path(name).unlink(missing_ok=True)


class Bucket:
    """ A Cloud Storage bucket, with the credentials of the process: the service account's on Cloud Run, yours in a script. """

    def __init__(self, bucket: str) -> None:
        self.bucket = gcs.Client().bucket(bucket)
        self.address = f"https://storage.googleapis.com/{bucket}/"

    def names(self) -> set[str]:
        return {blob.name for blob in self.bucket.list_blobs()}

    def put(self, name: str, data: bytes) -> None:
        blob = self.bucket.blob(name)
        blob.cache_control = CACHE_CONTROL
        blob.upload_from_string(data, content_type=content_type_of(name))

    def get(self, name: str) -> bytes:
        content_type_of(name)
        data: bytes = self.bucket.blob(name).download_as_bytes()
        return data

    def delete(self, name: str) -> None:
        try:
            self.bucket.blob(name).delete()
        except gcs_exceptions.NotFound:
            return


def bucket_name() -> str | None:
    """
    The bucket the images are in, named by BUCKET (gcp_bucket in .gcp.conf),
    or None with the local sqlite file, whose images are in a directory. The
    two go together: a database's rows name the images of its own storage.
    """
    bucket = os.environ.get("BUCKET")
    local = database_url().startswith("sqlite:")
    if bucket and local:
        raise StorageError(f"BUCKET is {bucket} but the database is the local one, whose images are in a directory")
    if not bucket and not local:
        raise StorageError("BUCKET is not set: a database that is not the local one has its images in a bucket (scripts/with_cloud.sh)")
    return bucket or None


_STORE: list[Store] = []


def use(store: Store | None) -> None:
    """ The store of this process from now on (the tests give each test its own); None: the one the environment names. """
    _STORE.clear()
    if store is not None:
        _STORE.append(store)


def current() -> Store:
    """ The store of this process: the one given (use), or the one the environment names, made once. """
    if not _STORE:
        bucket = bucket_name()
        _STORE.append(Directory.local() if bucket is None else Bucket(bucket))
    return _STORE[0]


def address(image: Image) -> str:
    """ Where a browser fetches the image from. """
    return current().address + name(image)


def image(*, owner_id: int, filename: str, content_type: str, data: bytes) -> Image:
    """
    A new row of the images table for these bytes, which are kept in the
    store now, before the row is: a row always has its bytes. If the row is
    never committed the bytes stay, named by no row (scripts/sweep_images.py
    removes those).
    """
    row = Image(owner_id=owner_id, filename=filename, content_type=content_type, sha256=hashlib.sha256(data).hexdigest())
    current().put(name(row), data)
    return row


def _each[T, R](work: Callable[[T], R], items: Collection[T]) -> list[R]:
    """ Do the work for every item, several at a time, and give what it gave, in order; the first failure is raised. """
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(work, items))


def fetch(names: Collection[str]) -> dict[str, bytes]:
    """ The bytes of these images, by name. """
    wanted = sorted(set(names))
    return dict(zip(wanted, _each(current().get, wanted), strict=True))


def send(images: dict[str, bytes]) -> None:
    """ Keep these images, each under its name. """
    store = current()

    def put(name: str) -> None:
        store.put(name, images[name])

    _each(put, sorted(images))


def remove(names: Collection[str]) -> None:
    _each(current().delete, sorted(set(names)))


# ─── an image goes when the last row that names it goes ──────────────────────
#
# A row of images deleted through a session (a picture replaced, a book
# deleted) takes its bytes with it once the session commits, unless another
# row, of any account, still names them. Rows the database deletes by itself
# (an account deleted, whose images go with it) are not seen here: their
# bytes are those scripts/sweep_images.py removes.

@event.listens_for(Session, "persistent_to_deleted")
def _deleted(session: Session, row: object) -> None:
    if isinstance(row, Image):
        session.info.setdefault(DELETED, set()).add(name(row))


@event.listens_for(Session, "after_rollback")
def _kept(session: Session) -> None:
    session.info.pop(DELETED, None)


@event.listens_for(Session, "after_commit")
def _forget(session: Session) -> None:
    names: set[str] = session.info.pop(DELETED, set())
    if not names:
        return
    # the session is between transactions and can ask nothing: a connection of its own
    with session.get_bind().engine.connect() as connection:
        named = set(connection.scalars(select(Image.sha256).where(Image.sha256.in_({found[:64] for found in names}))))
    gone = {found for found in names if found[:64] not in named}
    try:
        remove(gone)
    except Exception:
        # the rows are gone, and that was committed: the bytes left behind are named by no row, and are swept
        logger.exception("could not delete %d images from the store: %s", len(gone), ", ".join(sorted(gone)))
