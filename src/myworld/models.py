"""
Database schema.

Works (books, films, ...) are rows of the account that has them, as
everything is: nothing is shared between accounts. What a user thinks about a
work (status, rating, dates, notes) lives in its UserWork row, apart from what
the work is, so that works can be shared later.
Adding a new kind of work is a matter of adding it to KINDS.

Concerts, visits (to museums, ...), the people they were shared with and
the organizations those people work at are a second, separate part: each
row belongs to one user (owner_id) and is never shared.

Some data is shared instead: the same rows for every account, which
everyone sees and only admins change, with nothing personal on them (no
remark, no rating). A shared table has no owner_id (is_shared): the
languages, currencies, countries, regions, cities, places and
their kinds (place_kinds), and the types of visit (visit_types). An admin
changes them by hand only with Edit shared data turned on (may_edit_shared),
and the Locale importer brings the countries, currencies, languages and
cities of the world into them. A user's rows point
into them: a concert to its place, a visit to the place visited, an
organization to its city. A person may be linked
to several organizations, each link of a kind ("Worked at", "Studied at":
person_organizations, PersonOrganization).
What their photos are is in the images table; the bytes of a photo are in the
bucket (myworld.storage), named by their hash.
They are loaded by scripts/import_world.py.
"""

import datetime as dt
import os
import re
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    false,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from myworld.addresses import compose

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Connection, Engine

# kind -> (display name, plural, what the "creator" column is called for that kind)
KINDS: dict[str, tuple[str, str, str]] = {
    "book": ("Book", "Books", "Author"),
    "article": ("Article", "Articles", "Author"),
}

STATUSES: dict[str, str] = {
    "wishlist": "Want to",
    "in_progress": "In progress",
    "done": "Done",
    "abandoned": "Abandoned",
}

# the languages a name, a title or a reading can be in, as the languages table
# starts out (code, name, the script it is written in, named as Unicode names
# its letters: "HEBREW LETTER ALEF"), in the order the forms offer them. The
# table is what counts: make_engine adds the ones missing from it. A person's
# own name parts are their English name ("en"); a book is shown in the
# language it was read in, with its authors' names in it
SEED_LANGUAGES: list[tuple[str, str, str]] = [
    ("en", "English", "Latin"),
    ("he", "Hebrew", "Hebrew"),
    ("ar", "Arabic", "Arabic"),
    ("yi", "Yiddish", "Hebrew"),
    ("fr", "French", "Latin"),
    ("de", "German", "Latin"),
    ("es", "Spanish", "Latin"),
    ("it", "Italian", "Latin"),
    ("pt", "Portuguese", "Latin"),
    ("ru", "Russian", "Cyrillic"),
    ("cs", "Czech", "Latin"),
    ("el", "Greek", "Greek"),
]
DEFAULT_LANGUAGE = "en"
# what each of them is called in itself, written in its own script: what its picture shows
LANGUAGE_NATIVE: dict[str, str] = {
    "en": "English",
    "he": "עברית",
    "ar": "العربية",
    "yi": "ייִדיש",
    "fr": "Français",
    "de": "Deutsch",
    "es": "Español",
    "it": "Italiano",
    "pt": "Português",
    "ru": "Русский",
    "cs": "Čeština",
    "el": "Ελληνικά",
}

RATING_MIN = 1
RATING_MAX = 10


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    pass


# how the pages look, each user's own (Settings): "system" follows the device
THEMES = ("system", "light", "dark")
DEFAULT_THEME = "system"

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLES = (ROLE_USER, ROLE_ADMIN)


# a username: 3 to 30 of lowercase letters, digits, ".", "-" and "_", starting with a letter
USERNAME_MIN = 3
USERNAME_MAX = 30
USERNAME_PATTERN = rf"[a-z][a-z0-9._-]{{{USERNAME_MIN - 1},{USERNAME_MAX - 1}}}"
# names no one may take: they would read as the site's own
USERNAMES_RESERVED = frozenset(
    {"admin", "administrator", "root", "system", "support", "help", "api", "app", "www", "myworld", "anonymous", "null", "none"}
)


class User(Base):
    """
    A person with an account, one per email, who owns the data. They sign
    in through any number of logins (Login): with Google, with GitHub, with
    a password. Only a proven email gets an account: one Google or GitHub
    vouches for (email_verified, the verified primary address), or one whose
    mailed verification link was followed (EmailVerification). So a login
    joins the user of its email and the same person signing in any way
    reaches the same data; an address merely typed into a form gets nothing.
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("username", name="uq_user_username"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # proven to be this person's by the provider of the login that made the account
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    # the name the account is known by, chosen by its user (USERNAME_PATTERN, lowercase): one account's
    # alone; None until chosen (the app asks for it before anything else)
    username: Mapped[str | None] = mapped_column(String(USERNAME_MAX), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    picture: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # what the account may do on the site, one of ROLES: an admin can also see
    # every account and change its role (the Users page) and run checks over
    # the whole database. The first admin is made by scripts/migrate.sh.
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=ROLE_USER, server_default=ROLE_USER)
    # the language they prefer (Settings): a book with titles in several languages is
    # shown by its title in this one, and its authors by their names in it
    language: Mapped[str] = mapped_column(
        ForeignKey("languages.code"), nullable=False, default=DEFAULT_LANGUAGE, server_default=DEFAULT_LANGUAGE
    )
    # light, dark, or the device's (THEMES)
    theme: Mapped[str] = mapped_column(String(10), nullable=False, default=DEFAULT_THEME, server_default=DEFAULT_THEME)
    # an admin's own lock on the shared data (may_edit_shared): off, even an admin cannot change it by
    # hand, so it is not changed by accident; Settings turns it on. A regular user never may.
    edit_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_login: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    works: Mapped[list[UserWork]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    # every way this person signs in
    logins: Mapped[list[Login]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        order_by=lambda: Login.id,
    )


class Login(Base):
    """
    One way of signing in, keyed by the provider-qualified subject: the
    stable identity the provider vouches for, never the email, which can
    change and be given to someone else.

        google:<sub>      Sign in with Google (the ID token's "sub")
        github:<id>       GitHub (the numeric user id)
        email:<address>   email and password, made once the mailed link was followed
        dev:<address>     the local development login (never on Cloud Run)

    A login joins a user once and stays: should the provider's address change
    later, the login keeps its user rather than moving to another.
    """

    __tablename__ = "logins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str] = mapped_column(String(400), unique=True, nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # what the provider last reported
    email: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    picture: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # only for an email login; werkzeug hash
    password_hash: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_login: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship(back_populates="logins")

    @property
    def method(self) -> str:
        """How it signs in: google, github, email or dev."""
        return self.subject.partition(":")[0]

    @property
    def provider_id(self) -> str:
        """Who the provider says it is: the Google sub, the GitHub user id, the email address."""
        return self.subject.partition(":")[2]


class EmailVerification(Base):
    """
    An email address someone asked to sign up (or to set a new password)
    with, waiting for its mailed link to be followed. The link carries a
    secret token that only the mail holds; here is its SHA-256, so the
    table alone lets no one in. Whoever brings the token back reads that
    mailbox: only then do they choose a password and get an email login
    (see auth). Until then the address can be used for nothing.
    """

    __tablename__ = "email_verifications"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    sent_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class Language(Base):
    """
    A language a title, a name or a reading can be in: every language column
    points here (library_works.title_language, library_work_titles.language,
    library_entries.language, person_names.language). The same for every
    account, as the works are.
    """

    __tablename__ = "languages"

    code: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    # the script it is written in ("Hebrew"): a text in other letters is not in this language
    script: Mapped[str] = mapped_column(String(50), nullable=False)
    # where the forms list it; the first of a script is the one its letters suggest
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    # what it is called in itself, in its own script ("עברית"): its picture is this, written out
    native: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    # its three-letter codes, as ISO 639-2 has them: the one of libraries ("ger") and the one of its own name ("deu")
    iso_639_2b: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    iso_639_2t: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    # its name in the ISO 639-2 list ("Greek, Modern (1453-)"), where that is not the name it goes by
    iso_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")


@event.listens_for(Language.__table__, "after_create")
def _fill_languages(target: Table, connection: Connection, **_: Any) -> None:
    """A languages table just made starts with the languages of SEED_LANGUAGES."""
    connection.execute(
        insert(target),
        [
            {"code": code, "name": name, "script": script, "position": position, "native": LANGUAGE_NATIVE.get(code, "")}
            for position, (code, name, script) in enumerate(SEED_LANGUAGES)
        ],
    )


def is_shared(model: Any) -> bool:
    """Whether model's rows are everyone's (no owner_id): seen by every account, changed by admins only."""
    return "owner_id" not in model.__table__.c


def may_edit_shared(user: User) -> bool:
    """Whether user may change the shared rows by hand: an admin who has turned on Edit shared data (Settings)."""
    return user.role == ROLE_ADMIN and user.edit_shared


class Work(Base):
    __tablename__ = "library_works"
    __table_args__ = (UniqueConstraint("owner_id", "kind", "title", "creator", "year", name="uq_work_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # the account whose work it is: another account that has the same book has a row of its own
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    creator: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # books: the ISBN (of the edition read, when it is known which) and the Open
    # Library work ("OL27482W"); scripts/fetch_book_details.py fills them and the year
    isbn: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    openlibrary_id: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    # films: filled from The Movie Database when the work is added through the search (see movies.py)
    imdb_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rotten_tomatoes_id: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # books: Goodreads, and Simania (a Hebrew catalog) for a book read in Hebrew
    goodreads_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    simania_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # the language the title is in; the work's titles in other languages are in titles
    title_language: Mapped[str] = mapped_column(
        ForeignKey("languages.code"), nullable=False, default=DEFAULT_LANGUAGE, server_default=DEFAULT_LANGUAGE
    )
    # the language it was first written in (Dune: English, whatever it was read in); empty while not known
    original_language: Mapped[str | None] = mapped_column(ForeignKey("languages.code"), nullable=True)
    # its page on the web: where an article is read
    url: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")

    users: Mapped[list[UserWork]] = relationship(back_populates="work")
    titles: Mapped[list[WorkTitle]] = relationship(
        back_populates="work",
        cascade="all, delete-orphan",
        order_by=lambda: WorkTitle.id,
    )
    # its ids on other sites (Amazon, Wikipedia, ...): plan.md, stage 11
    external_ids: Mapped[list[ExternalId]] = relationship(
        cascade="all, delete-orphan", order_by=lambda: (ExternalId.kind_id, ExternalId.id), lazy="selectin"
    )

    def language_for(self, preferred: str) -> str:
        """The language the work is shown in to someone who prefers one: that one when it has a title in it, else its main title's."""
        if preferred == self.title_language or any(other.language == preferred for other in self.titles):
            return preferred
        return self.title_language

    def title_in(self, language: str | None) -> str:
        """The title in language: the main one when it is in it, else the other title in it, else the main one."""
        if language and language != self.title_language:
            for other in self.titles:
                if other.language == language:
                    return other.title
        return self.title


class WorkTitle(Base):
    """
    The title of a work in another language than its main title's:
    "אינטליגנציה מלאכותית" (he) of "Artificial Intelligence". One per
    language: a work's titles are told apart by their language.
    """

    __tablename__ = "library_work_titles"
    __table_args__ = (UniqueConstraint("work_id", "language", name="uq_work_title_language"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_id: Mapped[int] = mapped_column(ForeignKey("library_works.id", ondelete="CASCADE"), nullable=False, index=True)
    language: Mapped[str] = mapped_column(ForeignKey("languages.code"), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)

    work: Mapped[Work] = relationship(back_populates="titles")


class DisabledCheck(Base):
    """
    A database check (checks/) an admin turned off for themselves, one
    they cannot pass yet: Run all skips it, on the Checks page and on its
    data's page, and so does scripts/check.py --email. Turned back on, the
    row goes.
    """

    __tablename__ = "disabled_checks"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    check_name: Mapped[str] = mapped_column(String(100), primary_key=True)


class UserWork(Base):
    __tablename__ = "library_entries"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    work_id: Mapped[int] = mapped_column(ForeignKey("library_works.id", ondelete="CASCADE"), primary_key=True)
    # anything worth keeping about it (where they have it, ...); where the user is with it, their
    # rating and what they thought of it belong to each reading (reads)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # the cover: an image of the user's own. An entry
    # may have several: this is the first, the one its card shows, and the
    # others are in more_covers
    image_id: Mapped[int | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="works")
    work: Mapped[Work] = relationship(back_populates="users", lazy="joined")
    # who wrote it (a book's authors): the user's own people
    authors: Mapped[list[Person]] = relationship(
        secondary=lambda: library_entry_authors,
        back_populates="wrote",
        order_by=lambda: Person.id,
    )
    # the times the user read it (or means to), each with its status, rating, review, days and language, in the order they were added
    reads: Mapped[list[Read]] = relationship(
        back_populates="entry",
        cascade="all, delete-orphan",
        order_by=lambda: Read.id,
        lazy="selectin",
    )

    # its covers after the first (image_id), in the order they were added
    more_covers: Mapped[list[Cover]] = relationship(cascade="all, delete-orphan", order_by=lambda: Cover.id, lazy="selectin")

    # the languages the user owns it in, one row each, in the order they were added
    ownings: Mapped[list[Owning]] = relationship(cascade="all, delete-orphan", order_by=lambda: Owning.id, lazy="selectin")

    @property
    def owned(self) -> list[str]:
        """The languages the user owns it in (their codes)."""
        return [owning.language for owning in self.ownings]

    @owned.setter
    def owned(self, codes: list[str]) -> None:
        """The user owns it in these languages, each once, in this order: rows of languages kept are kept."""
        kept = {owning.language: owning for owning in self.ownings}
        self.ownings = [kept.get(language) or Owning(language=language) for language in dict.fromkeys(codes)]

    @property
    def cover_ids(self) -> list[int]:
        """The images of all its covers: the first (image_id), then the others."""
        return ([self.image_id] if self.image_id is not None else []) + [cover.image_id for cover in self.more_covers]

    @cover_ids.setter
    def cover_ids(self, image_ids: list[int]) -> None:
        """Its covers become these images, in this order: rows of images kept are kept."""
        self.image_id = image_ids[0] if image_ids else None
        kept = {cover.image_id: cover for cover in self.more_covers}
        self.more_covers = [kept.get(image_id) or Cover(image_id=image_id) for image_id in image_ids[1:]]

    @property
    def last_read(self) -> Read | None:
        """
        The reading the entry goes by: the last one still open (no day, and not
        done: wanted, in progress), else the latest that has a day, else the
        last one added; none when it has no reading.
        """
        still_open = [read for read in self.reads if read.read_on is None and read.status in ("wishlist", "in_progress")]
        if still_open:
            return still_open[-1]
        dated = [read for read in self.reads if read.read_on is not None]
        if dated:
            return max(dated, key=lambda read: read.read_on or dt.date.min)
        return self.reads[-1] if self.reads else None

    @property
    def language(self) -> str | None:
        """The language the user read it in, last (none when not known)."""
        read = self.last_read
        return read.language if read else None

    @property
    def finished_on(self) -> dt.date | None:
        """The day the user finished it, last."""
        read = self.last_read
        return read.read_on if read else None

    @property
    def started_on(self) -> dt.date | None:
        """The day the user started it, last."""
        read = self.last_read
        return read.started_on if read else None

    @property
    def status(self) -> str:
        """Where the user is with it: the status of the reading it goes by; never read, it is wanted."""
        read = self.last_read
        return read.status if read else "wishlist"

    def _latest(self, said: Callable[[Read], bool]) -> Read | None:
        """The reading it goes by when it says something, else the latest one that does."""
        read = self.last_read
        if read is not None and said(read):
            return read
        saying = [read for read in self.reads if said(read)]
        return max(saying, key=lambda read: (read.read_on or dt.date.min, read.id or 0)) if saying else None

    @property
    def rating(self) -> int | None:
        """The user's rating of it: that of the reading it goes by, else of the latest reading rated."""
        read = self._latest(lambda read: read.rating is not None)
        return read.rating if read else None

    @property
    def review(self) -> str:
        """What the user thought of it: the review of the reading it goes by, else of the latest reading reviewed."""
        read = self._latest(lambda read: bool(read.review.strip()))
        return read.review if read else ""


class Read(Base):
    """
    One time a user read a book of their library (an entry), or means to:
    where they are with it (status), the day it was started and the day it was
    finished, the language it was read in, their rating and what they thought
    of it, where they read it and on what (one of their locations and
    devices), each empty when not known. An entry read twice has two, each
    with its own.
    """

    __tablename__ = "library_reads"
    __table_args__ = (
        CheckConstraint(f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_read_rating_range"),
        ForeignKeyConstraint(
            ["owner_id", "work_id"],
            ["library_entries.owner_id", "library_entries.work_id"],
            ondelete="CASCADE",
            name="fk_library_reads_entry",
        ),
        Index("ix_library_reads_entry", "owner_id", "work_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_id: Mapped[int] = mapped_column(Integer, nullable=False)
    read_on: Mapped[dt.date | None] = mapped_column(nullable=True)
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="done", server_default="done")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_on: Mapped[dt.date | None] = mapped_column(nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL", name="fk_library_reads_device_id"), nullable=True
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("locations.id", ondelete="SET NULL", name="fk_library_reads_location_id"), nullable=True, index=True
    )
    # when it was finished, to the second (read_on is its day), and when its review was written
    read_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    entry: Mapped[UserWork] = relationship(back_populates="reads")


class Cover(Base):
    """
    A cover of a library entry after its first (library_entries.image_id): a
    book read in two editions has the cover of each.
    """

    __tablename__ = "library_covers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_id", "work_id"],
            ["library_entries.owner_id", "library_entries.work_id"],
            ondelete="CASCADE",
            name="fk_library_covers_entry",
        ),
        Index("ix_library_covers_entry", "owner_id", "work_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_id: Mapped[int] = mapped_column(Integer, nullable=False)
    image_id: Mapped[int] = mapped_column(ForeignKey("images.id", ondelete="CASCADE"), nullable=False)


class Owning(Base):
    """
    A language the user owns a book of their library in: one who has it in
    Hebrew and in English has two.
    """

    __tablename__ = "library_ownings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_id", "work_id"],
            ["library_entries.owner_id", "library_entries.work_id"],
            ondelete="CASCADE",
            name="fk_library_ownings_entry",
        ),
        UniqueConstraint("owner_id", "work_id", "language", name="uq_library_owning_language"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_id: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[str] = mapped_column(ForeignKey("languages.code"), nullable=False)


# ─── concerts, museums, people ───────────────────────────────────────────────

# a library entry's authors: the user's people who wrote it, one row each
library_entry_authors = Table(
    "library_entry_authors",
    Base.metadata,
    Column("owner_id", Integer, primary_key=True),
    Column("work_id", Integer, primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
    ForeignKeyConstraint(
        ["owner_id", "work_id"],
        ["library_entries.owner_id", "library_entries.work_id"],
        ondelete="CASCADE",
        name="fk_library_entry_authors_entry",
    ),
)

concert_companions = Table(
    "concert_companions",
    Base.metadata,
    Column("concert_id", ForeignKey("concert_visits.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

# who the user went with, on one visit (of any type: a museum visit, ...)
visit_companions = Table(
    "visit_companions",
    Base.metadata,
    Column("visit_id", ForeignKey("visits.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

# the kinds of a place (a museum, a concert venue, ...): any number of them
# the currencies a country uses (a country may use several, a currency be of several countries)
country_currencies = Table(
    "country_currencies",
    Base.metadata,
    Column("country_id", ForeignKey("countries.id", ondelete="CASCADE"), primary_key=True),
    Column("currency_id", ForeignKey("currencies.id", ondelete="CASCADE"), primary_key=True),
)

# the official languages of a country (languages, by code)
country_languages = Table(
    "country_languages",
    Base.metadata,
    Column("country_id", ForeignKey("countries.id", ondelete="CASCADE"), primary_key=True),
    Column("language_code", ForeignKey("languages.code", ondelete="CASCADE"), primary_key=True),
)

place_kind_links = Table(
    "place_kind_links",
    Base.metadata,
    Column("place_id", ForeignKey("places.id", ondelete="CASCADE"), primary_key=True),
    Column("kind_id", ForeignKey("place_kinds.id", ondelete="CASCADE"), primary_key=True),
)

# who was on stage, as people (with: concert_companions is who the user went with)
concert_performers = Table(
    "concert_performers",
    Base.metadata,
    Column("concert_id", ForeignKey("concert_visits.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

# the groups (bands) that performed at a concert
concert_groups = Table(
    "concert_groups",
    Base.metadata,
    Column("concert_id", ForeignKey("concert_visits.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)

# the people a group is made of
group_members = Table(
    "group_members",
    Base.metadata,
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

# who taught an audio course, as people
audio_course_lecturers = Table(
    "audio_course_lecturers",
    Base.metadata,
    Column("audio_course_id", ForeignKey("audio_courses.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

# who a film was watched with: each one of the user's own people
# who went along on a trip, to a lecture, to a rally; who gave a lecture; the countries a trip was in
trip_companions = Table(
    "trip_companions",
    Base.metadata,
    Column("trip_id", ForeignKey("trips.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

trip_countries = Table(
    "trip_countries",
    Base.metadata,
    Column("trip_id", ForeignKey("trips.id", ondelete="CASCADE"), primary_key=True),
    Column("country_id", ForeignKey("countries.id", ondelete="CASCADE"), primary_key=True),
)

lecture_companions = Table(
    "lecture_companions",
    Base.metadata,
    Column("lecture_id", ForeignKey("lectures.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

lecture_lecturers = Table(
    "lecture_lecturers",
    Base.metadata,
    Column("lecture_id", ForeignKey("lectures.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

course_lecturers = Table(
    "course_lecturers",
    Base.metadata,
    Column("course_id", ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

rally_companions = Table(
    "rally_companions",
    Base.metadata,
    Column("rally_id", ForeignKey("rallies.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
)

film_watch_companions = Table(
    "film_watch_companions",
    Base.metadata,
    Column(
        "film_watch_id",
        ForeignKey("film_watches.id", ondelete="CASCADE", name="fk_film_watch_companions_film_watch_id"),
        primary_key=True,
    ),
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE", name="fk_film_watch_companions_person_id"), primary_key=True),
)

# who watched a YouTube video with the user: their own people (brought from the old database, plan.md stage 8)
youtube_video_companions = Table(
    "youtube_video_companions",
    Base.metadata,
    Column(
        "youtube_video_id",
        ForeignKey("youtube_videos.id", ondelete="CASCADE", name="fk_youtube_video_companions_youtube_video_id"),
        primary_key=True,
    ),
    Column(
        "person_id", ForeignKey("people.id", ondelete="CASCADE", name="fk_youtube_video_companions_person_id"), primary_key=True
    ),
)

# what a person is to the user: any number of their person types (a neighbor and a friend)
person_type_links = Table(
    "person_type_links",
    Base.metadata,
    Column("person_id", ForeignKey("people.id", ondelete="CASCADE"), primary_key=True),
    Column("person_type_id", ForeignKey("person_types.id", ondelete="CASCADE"), primary_key=True),
)


class Image(Base):
    """
    A photo; several rows may point at one. Its bytes are not here but in
    the store (myworld.storage), under its hash and the extension of its
    type: two rows of the same bytes, of one account or of two, are one
    object there.
    """

    __tablename__ = "images"
    __table_args__ = (UniqueConstraint("owner_id", "filename", name="uq_image_filename"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class _Credited:
    """The credit the license of a picture asks for: where it is from, its license and who made it."""

    image_source: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    image_license: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    image_author: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")


class _Pictured(_Credited):
    """A photo (or a flag) and the credit its license asks for."""

    image_id: Mapped[int | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"), nullable=True)


class PersonType(_Pictured, Base):
    """
    A profession: "Programmer", "Book Author", "Performer" (the sidebar's
    Types, Professions). Its photo shows someone at that work
    (scripts/fetch_pictures.py --only professions takes Wikipedia's).
    """

    __tablename__ = "person_types"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_person_type_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    people: Mapped[list[Person]] = relationship(secondary=person_type_links, back_populates="types")


class Person(Base):
    """
    Someone the user knows or saw. Names are not unique: two people may share
    one, and they stay two rows. The honorific ("Dr.", "Sir"), the first name and the surname are one word
    each (a surname of two words is hyphenated, "Di-Meola"); the middle name
    is everything between them and may be several words (see myworld.names).
    Any part may be empty: a person known only by a description ("the guide
    at the Louvre") goes by that description.
    """

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # the account owner themselves: the person other people are friends,
    # co-workers or girlfriends of (one per account, made by the import)
    is_self: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # "Dr.", "Sir": one word, before the first name; usually empty
    honorific: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    first_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    middle_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    surname: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # which of several people of the same name this one is (1, 2: "George Miller, the 2nd"); usually none
    ordinal: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # family, co-worker, ...: any number of the user's own person types
    types: Mapped[list[PersonType]] = relationship(secondary=person_type_links, back_populates="people")

    # how this person is linked to organizations ("Worked at" Schema); organizations is each of those organizations, once
    organization_links: Mapped[list[PersonOrganization]] = relationship(
        back_populates="person",
        cascade="all, delete-orphan",
        order_by=lambda: (PersonOrganization.organization_id, PersonOrganization.relation_type_id),
    )
    organizations: Mapped[list[Organization]] = relationship(
        secondary=lambda: person_organizations, viewonly=True, order_by=lambda: Organization.name
    )
    concerts: Mapped[list[Concert]] = relationship(
        secondary=concert_companions,
        back_populates="people",
    )
    performed: Mapped[list[Concert]] = relationship(
        secondary=concert_performers,
        back_populates="performers",
    )
    groups: Mapped[list[Group]] = relationship(secondary=group_members, back_populates="members")
    # how this person is related to other people ("Mother of" Dana), and how others are related to them
    relations: Mapped[list[PersonRelation]] = relationship(
        foreign_keys=lambda: PersonRelation.person_id,
        back_populates="person",
        cascade="all, delete-orphan",
        order_by=lambda: PersonRelation.id,
    )
    related: Mapped[list[PersonRelation]] = relationship(
        foreign_keys=lambda: PersonRelation.other_id,
        back_populates="other",
        cascade="all, delete-orphan",
        order_by=lambda: PersonRelation.id,
    )
    # their name in other languages than English, one per language. Loaded with the
    # person, for every list of people (selectin: one statement for all of them):
    # the name a person is shown by is read from it (Person.name_in)
    names: Mapped[list[PersonName]] = relationship(
        back_populates="person",
        cascade="all, delete-orphan",
        order_by=lambda: PersonName.language,
        lazy="selectin",
    )
    # what they did in works: the films they directed
    credits: Mapped[list[Credit]] = relationship(back_populates="person", cascade="all, delete-orphan")
    # their ids on other sites (IMDb, Wikipedia, ...), each of a kind
    external_ids: Mapped[list[ExternalId]] = relationship(
        back_populates="person",
        cascade="all, delete-orphan",
        order_by=lambda: (ExternalId.kind_id, ExternalId.id),
        lazy="selectin",
    )
    # their photos, in order: the first is the default, the one their card shows
    photos: Mapped[list[PersonPhoto]] = relationship(
        cascade="all, delete-orphan",
        order_by=lambda: (PersonPhoto.position, PersonPhoto.id),
        lazy="selectin",
    )

    @property
    def name(self) -> str:
        """The whole name, as shown (the English one); the description for someone with no name."""
        return (
            " ".join(part for part in (self.honorific, self.first_name, self.middle_name, self.surname) if part)
            or self.description
        )

    def name_in(self, language: str | None) -> str:
        """The whole name in language, when they have one in it; else their English name."""
        for other in self.names:
            if other.language == language:
                return other.name
        return self.name

    visits: Mapped[list[Visit]] = relationship(
        secondary=visit_companions,
        back_populates="people",
    )
    lectured: Mapped[list[AudioCourse]] = relationship(
        secondary=audio_course_lecturers,
        back_populates="lecturers",
    )
    # the trips, lectures and rallies gone to with them, and the lectures they gave
    trips: Mapped[list[Trip]] = relationship(secondary=trip_companions, back_populates="people")
    lectures: Mapped[list[Lecture]] = relationship(secondary=lecture_companions, back_populates="people")
    lectures_given: Mapped[list[Lecture]] = relationship(secondary=lecture_lecturers, back_populates="lecturers")
    rallies: Mapped[list[Rally]] = relationship(secondary=rally_companions, back_populates="people")
    # what the user lent them
    loans: Mapped[list[Loan]] = relationship(back_populates="person")
    # the courses they taught the user (other than audio courses)
    courses_given: Mapped[list[Course]] = relationship(secondary=course_lecturers, back_populates="lecturers")
    # the films watched with them, and those they recommended
    film_watches: Mapped[list[FilmWatch]] = relationship(
        secondary=film_watch_companions,
        back_populates="people",
    )
    recommended: Mapped[list[FilmWatch]] = relationship(back_populates="recommended_by")
    # the library entries (books) they wrote
    wrote: Mapped[list[UserWork]] = relationship(
        secondary=library_entry_authors,
        back_populates="authors",
    )


class PersonName(Base):
    """
    A person's name in a language other than English: "חיים שפירא" (he) of
    Haim Shapira, in its parts as the English one is (honorific, first name,
    middle name, surname; name is the parts together). One per language; the
    person's own name parts are their English name.
    """

    __tablename__ = "person_names"
    __table_args__ = (UniqueConstraint("person_id", "language", name="uq_person_name_language"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True)
    language: Mapped[str] = mapped_column(ForeignKey("languages.code"), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    honorific: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    first_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    middle_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    surname: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")

    person: Mapped[Person] = relationship(back_populates="names")

    def set_parts(self, honorific: str, first_name: str, middle_name: str, surname: str) -> None:
        """The name in its parts; name is them together."""
        self.honorific, self.first_name, self.middle_name, self.surname = honorific, first_name, middle_name, surname
        self.name = " ".join(part for part in (honorific, first_name, middle_name, surname) if part)

    def set_whole(self, name: str) -> None:
        """The name as one text, split into parts: the first word, the last, and what is between (one word is a first name)."""
        words = name.split()
        self.set_parts("", words[0] if words else "", " ".join(words[1:-1]), words[-1] if len(words) > 1 else "")


class PersonPhoto(_Credited, Base):
    """A photo of a person, with the credit its license asks for; the first (by position) is their default one, which their card shows."""

    __tablename__ = "person_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True)
    image_id: Mapped[int] = mapped_column(ForeignKey("images.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class OrganizationType(Base):
    """
    What an organization is: company, university, ... An enumeration the
    user keeps themselves (the sidebar's Types, Org), so new values need no code.
    """

    __tablename__ = "organization_types"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_organization_type_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    organizations: Mapped[list[Organization]] = relationship(secondary=lambda: organization_type_links, back_populates="types")


# what an organization is: any number of the user's organization types (BBC Radio is a Public body and a Publisher)
organization_type_links = Table(
    "organization_type_links",
    Base.metadata,
    Column("organization_id", ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
    Column("organization_type_id", ForeignKey("organization_types.id", ondelete="CASCADE"), primary_key=True),
)


organization_relation_types = Table(
    "organization_relation_types",
    Base.metadata,
    Column("organization_id", ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
    Column("relation_type_id", ForeignKey("relation_types.id", ondelete="CASCADE"), primary_key=True),
)


class PersonRelationType(Base):
    """
    How one person is related to another: "Mother of", "Brother of", "Wife
    of". An enumeration the user keeps themselves (the Person relations
    page). The inverse is how it reads from the other person's side ("Child
    of"); empty when it reads the same both ways ("Friend of").
    """

    __tablename__ = "person_relation_types"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_person_relation_type_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    inverse: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    @property
    def inverse_name(self) -> str:
        """How the relation reads from the other side."""
        return self.inverse or self.name


class PersonOrganizationType(Base):
    """
    How a person is linked to an organization: "Worked at", "Studied at",
    "Founded". An enumeration the user keeps themselves (the Person-org
    relations page).
    """

    __tablename__ = "person_organization_types"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_person_organization_type_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PersonOrganization(Base):
    """One link of a person to an organization: person is relation_type organization ("Dana" "Worked at" "Schema")."""

    # the same two may be linked by several kinds ("Studied at", then "Worked at")
    __tablename__ = "person_organizations"

    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    relation_type_id: Mapped[int] = mapped_column(
        ForeignKey("person_organization_types.id", ondelete="CASCADE"), primary_key=True
    )
    person: Mapped[Person] = relationship(back_populates="organization_links")
    organization: Mapped[Organization] = relationship(back_populates="person_links")
    relation_type: Mapped[PersonOrganizationType] = relationship()


# the link table itself, for queries and deletes that need no objects
person_organizations = cast("Table", PersonOrganization.__table__)


class PersonRelation(Base):
    """One person's relation to another: person is relation_type of other ("Ruth" is "Mother of" "Dana")."""

    __tablename__ = "person_relations"
    __table_args__ = (UniqueConstraint("person_id", "relation_type_id", "other_id", name="uq_person_relation"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True)
    relation_type_id: Mapped[int] = mapped_column(
        ForeignKey("person_relation_types.id", ondelete="CASCADE"), nullable=False, index=True
    )
    other_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True)

    person: Mapped[Person] = relationship(foreign_keys=[person_id], back_populates="relations")
    relation_type: Mapped[PersonRelationType] = relationship()
    other: Mapped[Person] = relationship(foreign_keys=[other_id], back_populates="related")


class RelationType(Base):
    """
    How an organization is related to the user: taught there, consulted,
    studied there, ... An enumeration the user keeps themselves (the
    Relation types page); an organization has any number of them.
    """

    __tablename__ = "relation_types"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_relation_type_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    organizations: Mapped[list[Organization]] = relationship(secondary=organization_relation_types, back_populates="relations")


class _Located:
    """
    Where it is on a map, in WGS 84 degrees: both or neither. Found from the
    address by scripts/geocode.py, or typed in the dialog.
    """

    latitude: Mapped[float | None] = mapped_column(Double, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Double, nullable=True)


class _Addressed:
    """
    An address in three parts beside the row's city (which carries the
    region and country; see myworld.addresses): the street line in local
    order, the neighbourhood and the postcode; any may be empty.
    """

    street: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    neighbourhood: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    postcode: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")

    @property
    def address(self) -> str:
        """The address in one line: "Ibn Gabirol 30, Sarona, Tel Aviv 6473424, Israel"."""
        city = getattr(self, "city", None)
        return compose(
            self.street,
            self.neighbourhood,
            city.name if city else "",
            self.postcode,
            city.country.name if city and city.country else "",
        )


class Currency(Base):
    """
    A currency, as ISO 4217 names it: its code ("ILS"), name ("Israeli New
    Shekel"), symbol ("₪") and how many digits it has after the point.
    Countries point to the ones they use. Shared, kept by admins (SHARED);
    the Locale importer brings them all.
    """

    __tablename__ = "currencies"
    __table_args__ = (UniqueConstraint("code", name="uq_currency_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(3), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    digits: Mapped[int | None] = mapped_column(Integer, nullable=True)

    countries: Mapped[list[Country]] = relationship(secondary=country_currencies, back_populates="currencies")


class Country(_Pictured, _Located, Base):
    """
    A country; cities point to the one they are in. A name is a country
    once, and so is a code: its ISO 3166 code ("IL"), by which the Language
    importer knows it again whatever it is called here. Shared: the same
    for every account, kept by admins (SHARED).
    """

    __tablename__ = "countries"
    __table_args__ = (UniqueConstraint("name", name="uq_country_name"), UniqueConstraint("code", name="uq_country_code"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # ISO 3166-1 alpha-2 ("IL") and alpha-3 ("ISR"); None and "" for a country no code is known for
    code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    code3: Mapped[str] = mapped_column(String(3), nullable=False, default="", server_default="")

    cities: Mapped[list[City]] = relationship(back_populates="country")
    currencies: Mapped[list[Currency]] = relationship(
        secondary=country_currencies, back_populates="countries", order_by=lambda: Currency.code
    )
    languages: Mapped[list[Language]] = relationship(secondary=country_languages, order_by=lambda: Language.position)


class Region(Base):
    """
    A region of a country: a state, a province, a district ("California",
    "Ontario", "Tel Aviv District"). The cities in it point to it; it is a
    name once in a country, made when a city first says it and gone with
    the last city that does. Shared, as cities are.
    """

    __tablename__ = "regions"
    __table_args__ = (
        UniqueConstraint("name", "country_id", name="uq_region_name"),
        UniqueConstraint("code", name="uq_region_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    country_id: Mapped[int | None] = mapped_column(ForeignKey("countries.id", ondelete="SET NULL"), nullable=True, index=True)
    country: Mapped[Country | None] = relationship()
    # GeoNames' code of it ("IL.05"), by which the Locale importer knows it again; None for one it did not bring
    code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cities: Mapped[list[City]] = relationship(back_populates="region_row")


def region_for(session: Session, name: str, country: Country | None) -> Region | None:
    """The region of that name in that country, made (and added to the session) when there is none yet; None for no name."""
    name = name.strip()
    if not name:
        return None
    for region in session.scalars(select(Region).where(Region.name == name)):
        if region.country is country:
            return region
    region = Region(name=name, country=country)
    session.add(region)
    return region


class City(_Pictured, _Located, Base):
    """
    A city (or a town, a village, a kibbutz): name, region (a state or
    province, where addresses name one: a row of regions) and the country
    it is in (the Countries page). Places and organizations point to the
    city they are in. A name is a city once in each region of a country.
    Shared: the same for every account, kept by admins (SHARED).
    """

    __tablename__ = "cities"
    __table_args__ = (
        UniqueConstraint("name", "region_id", "country_id", name="uq_city_name"),
        UniqueConstraint("geonames_id", name="uq_city_geonames_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    region_id: Mapped[int | None] = mapped_column(ForeignKey("regions.id", ondelete="SET NULL"), nullable=True, index=True)
    # loaded with the city (a place's or an organization's address names it)
    region_row: Mapped[Region | None] = relationship(back_populates="cities", lazy="selectin")
    country_id: Mapped[int | None] = mapped_column(ForeignKey("countries.id", ondelete="SET NULL"), nullable=True, index=True)
    country: Mapped[Country | None] = relationship(back_populates="cities")
    # how many live there, as GeoNames says; None when not known
    population: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # GeoNames' id of it, by which the Locale importer knows it again; None for one it never matched
    geonames_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @property
    def region(self) -> str:
        """The name of its region, "" when it says none."""
        return self.region_row.name if self.region_row is not None else ""

    # its photos after the first (image_id and its credit), in the order they were added
    more_photos: Mapped[list[CityPhoto]] = relationship(cascade="all, delete-orphan", order_by=lambda: CityPhoto.id)

    places: Mapped[list[Place]] = relationship(back_populates="city")
    organizations: Mapped[list[Organization]] = relationship(back_populates="city", foreign_keys=lambda: Organization.city_id)
    # the organizations whose headquarters are here
    headquarters_of: Mapped[list[Organization]] = relationship(
        back_populates="headquarters", foreign_keys=lambda: Organization.headquarters_id
    )


class CityPhoto(_Credited, Base):
    """A photo of a city after its first (cities.image_id), with the credit its license asks for."""

    __tablename__ = "city_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_id: Mapped[int] = mapped_column(ForeignKey("cities.id", ondelete="CASCADE"), nullable=False, index=True)
    image_id: Mapped[int] = mapped_column(ForeignKey("images.id", ondelete="CASCADE"), nullable=False)


class Organization(_Addressed, _Located, Base):
    """
    An organization: one a person works at, or one the user taught at,
    consulted for, studied at, was certified by or bought media from
    (relations, the user's own relation types). Fields that are only kept, never shown or edited one by one
    (old websites, the geo points, where the logo came from, ...), are in
    details, so an import loses nothing.
    """

    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_organization_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # what it is (company, university, publisher, ...): any number of the user's own organization types
    types: Mapped[list[OrganizationType]] = relationship(
        secondary=organization_type_links, back_populates="organizations", order_by=lambda: OrganizationType.name
    )
    # active, acquired, defunct, ...
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    website: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # where its headquarters are, as written ("Santa Clara, California, USA (Nvidia)"), and the city that is
    location: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    headquarters_id: Mapped[int | None] = mapped_column(ForeignKey("cities.id", ondelete="SET NULL"), nullable=True, index=True)
    headquarters: Mapped[City | None] = relationship(back_populates="headquarters_of", foreign_keys=[headquarters_id])
    # the city of its address: the office the user knew
    city_id: Mapped[int | None] = mapped_column(ForeignKey("cities.id", ondelete="SET NULL"), nullable=True, index=True)
    city: Mapped[City | None] = relationship(back_populates="organizations", foreign_keys=[city_id])
    what_happened: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    image_id: Mapped[int | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"), nullable=True)
    image: Mapped[Image | None] = relationship()

    # the people linked to it, each by a kind ("Worked at"); people is each of those people, once
    person_links: Mapped[list[PersonOrganization]] = relationship(back_populates="organization", cascade="all, delete-orphan")
    people: Mapped[list[Person]] = relationship(secondary=lambda: person_organizations, viewonly=True, order_by=lambda: Person.id)
    relations: Mapped[list[RelationType]] = relationship(secondary=organization_relation_types, back_populates="organizations")
    # the certifications it issued the user
    certifications: Mapped[list[Certification]] = relationship(back_populates="organization")


class _Dated:
    """
    When it happened, as precisely as it is known: exactly one of the date_*
    columns is set. date_utcz is a full timestamp in UTC, date_ymd a day,
    date_my a month ("MM-YYYY"), date_y a year. date_timezone is where it was.
    """

    date_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    date_ymd: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    date_my: Mapped[str] = mapped_column(String(7), nullable=False, default="")
    date_y: Mapped[int | None] = mapped_column(Integer, nullable=True)
    date_timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="")


# what a certification says the user is: one who may teach the course, or one who has the skill
CERTIFICATION_KINDS = ("instructor", "professional")


class Certification(_Dated, Base):
    """
    A certification the user holds: its name ("AWS Certified Solutions
    Architect - Associate"), the organization that issued it (one of the
    user's own, whose logo the card shows), what kind it is
    (CERTIFICATION_KINDS), when it was given (_Dated; some are not known)
    and a remark. A certification is in an account once by its name.
    Imported from veltzer.github.io's certifications.yaml
    (scripts/import_world.py --certifications).
    """

    __tablename__ = "certifications"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_certification_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # the issuer: an organization deleted leaves its certifications, issued by no one known
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL", name="fk_certifications_organization_id"),
        nullable=True,
        index=True,
    )
    organization: Mapped[Organization | None] = relationship(back_populates="certifications")
    kind: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Trip(_Dated, Base):
    """
    A trip the user took: where to ("Barcelona, Paris, London", "Nahal
    Kziv"), the countries it was in, when it began (_Dated), how many days it
    lasted, who came along (or that the user went alone) and a remark.
    Imported from veltzer.github.io's trips.yaml (scripts/import_world.py
    --trips).
    """

    __tablename__ = "trips"
    __table_args__ = (CheckConstraint("days IS NULL OR days >= 1", name="ck_trip_days"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # went alone: no one is missing from people, there was no one; never true with people
    alone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    countries: Mapped[list[Country]] = relationship(secondary=trip_countries, order_by=lambda: Country.name)
    people: Mapped[list[Person]] = relationship(secondary=trip_companions, back_populates="trips")


class Lecture(_Dated, Base):
    """
    A lecture the user went to: its name and what it was about, who gave it
    (people), where (free text, and the country), when (_Dated), what the
    user thought of it (a rating and a review), who came along (or alone)
    and a remark. Imported from veltzer.github.io's lectures.yaml
    (scripts/import_world.py --lectures).
    """

    __tablename__ = "lectures"
    __table_args__ = (
        CheckConstraint(f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_lecture_rating_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    location: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    country_id: Mapped[int | None] = mapped_column(
        ForeignKey("countries.id", ondelete="SET NULL", name="fk_lectures_country_id"), nullable=True, index=True
    )
    country: Mapped[Country | None] = relationship()
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    alone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    lecturers: Mapped[list[Person]] = relationship(secondary=lecture_lecturers, back_populates="lectures_given")
    people: Mapped[list[Person]] = relationship(secondary=lecture_companions, back_populates="lectures")


class Rally(_Dated, Base):
    """
    A rally or demonstration the user went to: what it was ("Corruption
    demonstration"), where (free text, and the country), when (_Dated), what
    the user thought of it, who came along (or alone) and a remark. Imported
    from veltzer.github.io's political_rallies.yaml (scripts/import_world.py
    --rallies).
    """

    __tablename__ = "rallies"
    __table_args__ = (
        CheckConstraint(f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_rally_rating_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    location: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    country_id: Mapped[int | None] = mapped_column(
        ForeignKey("countries.id", ondelete="SET NULL", name="fk_rallies_country_id"), nullable=True, index=True
    )
    country: Mapped[Country | None] = relationship()
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    alone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    people: Mapped[list[Person]] = relationship(secondary=rally_companions, back_populates="rallies")


class Course(_Dated, Base):
    """
    A course the user took, other than an audio course: its name ("Jazz
    Improvisation"), the organization it was taken through (provider:
    Coursera, Amazon Web Services), the one that gave it (school: Berklee
    College of Music; often the provider itself, then none), who taught it
    (people), when it was finished (_Dated) and a remark. A course is in an
    account once by its name. Imported from veltzer.github.io's courses.yaml
    (scripts/import_world.py --courses).
    """

    __tablename__ = "courses"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_course_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # an organization deleted leaves its courses, through or from no one known
    provider_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL", name="fk_courses_provider_id"),
        nullable=True,
        index=True,
    )
    provider: Mapped[Organization | None] = relationship(foreign_keys=[provider_id])
    school_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL", name="fk_courses_school_id"),
        nullable=True,
        index=True,
    )
    school: Mapped[Organization | None] = relationship(foreign_keys=[school_id])
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    lecturers: Mapped[list[Person]] = relationship(secondary=course_lecturers, back_populates="courses_given")


class Loan(_Dated, Base):
    """
    Something the user lent (a book, mostly): what it is ("The Hobbit"),
    to whom (one of the user's people; a person deleted leaves it lent to no
    one known), when (_Dated), whether it came back, and a remark.
    Imported from veltzer.github.io's books_loans.yaml
    (scripts/import_world.py --loans).
    """

    __tablename__ = "loans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL", name="fk_loans_person_id"), nullable=True, index=True
    )
    person: Mapped[Person | None] = relationship(back_populates="loans")
    returned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Website(Base):
    """
    A website the user keeps: its name, its address, what it is about
    (topic: "Free study", ...) and a remark. A website is in an account once
    by its address. Imported from veltzer.github.io's study_sites.yaml
    (scripts/import_world.py --websites).
    """

    __tablename__ = "websites"
    __table_args__ = (UniqueConstraint("owner_id", "url", name="uq_website_url"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    topic: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


# how the user was at a job: employed there (or contracting), or giving their time (a free software project, a community)
JOB_KINDS = ("employment", "community")

# how well a language is spoken, the least first
LANGUAGE_LEVELS = ("beginner", "intermediate", "proficient", "native")


def is_point(value: str) -> bool:
    """Whether the text is a point in time as a period keeps it: "YYYY", "YYYY-MM" or "YYYY-MM-DD", of a real month and day."""
    if not re.fullmatch(r"\d{4}(-\d{2}){0,2}", value):
        return False
    try:
        dt.date.fromisoformat(value + "-01-01"[len(value) - 4 :])
    except ValueError:
        return False
    return True


class _Period:
    """
    From when to when, each as precisely as it is known: "YYYY", "YYYY-MM"
    or "YYYY-MM-DD", or "" when it is not known. Something begun and not
    ended is still going.
    """

    started: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    ended: Mapped[str] = mapped_column(String(10), nullable=False, default="")


class Job(_Period, Base):
    """
    A job the user had or has: what they were there (title: "CTO"), the
    organization it was at (one of the user's own, whose logo the card
    shows; none for work done on their own), what kind it was (JOB_KINDS),
    from when to when (_Period), where, what the work was (description) and
    a remark. Imported from a CV (scripts/import_world.py --jobs).
    """

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    # an organization deleted leaves its jobs, at no one known
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL", name="fk_jobs_organization_id"),
        nullable=True,
        index=True,
    )
    organization: Mapped[Organization | None] = relationship()
    kind: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    location: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")

    @property
    def name(self) -> str:
        """What the job is called: "CTO at Hinbit", or the half of it there is."""
        return " at ".join(part for part in (self.title, self.organization.name if self.organization else "") if part)


class Degree(_Period, Base):
    """
    A degree the user studied for: its name ("BSc"), in what (field:
    "Mathematics"), the school (one of the user's organizations, whose logo
    the card shows), from when to when (_Period) and a remark. Imported
    from a CV (scripts/import_world.py --degrees).
    """

    __tablename__ = "degrees"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    field: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    # a school deleted leaves its degrees, from no one known
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL", name="fk_degrees_organization_id"),
        nullable=True,
        index=True,
    )
    organization: Mapped[Organization | None] = relationship()
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SpokenLanguage(Base):
    """
    A language the user speaks: which (one of the shared languages, the
    languages table), how well (LANGUAGE_LEVELS) and a remark. A language is
    in an account once. Imported from a CV
    (scripts/import_world.py --spoken-languages).
    """

    __tablename__ = "spoken_languages"
    __table_args__ = (UniqueConstraint("owner_id", "language", name="uq_spoken_language_language"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    language: Mapped[str] = mapped_column(ForeignKey("languages.code", name="fk_spoken_languages_language"), nullable=False)
    language_row: Mapped[Language] = relationship()
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")

    @property
    def name(self) -> str:
        return self.language_row.name


class Skill(Base):
    """
    Something the user knows how to do: its name ("Kernel modules and device
    drivers"), the area it is of (area: "Linux and systems programming") and
    a remark. A skill is in an account once by its name. Imported from a CV
    (scripts/import_world.py --skills).
    """

    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_skill_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    area: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PlaceKind(Base):
    """
    What a place is: "Museum", "Concert venue", ... A place is of any
    number of them. Shared, kept by admins (SHARED).
    """

    __tablename__ = "place_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)

    places: Mapped[list[Place]] = relationship(secondary=place_kind_links, back_populates="kinds")


# the kinds of place and the types of visit there always are: the Museum visits page lists the visits of
# MUSEUM_VISIT, each to a place of MUSEUM_KIND; a concert's place is of CONCERT_VENUE_KIND
MUSEUM_KIND = "Museum"
CONCERT_VENUE_KIND = "Concert venue"
MUSEUM_VISIT = "Museum visit"
SEED_PLACE_KINDS = (MUSEUM_KIND, CONCERT_VENUE_KIND)
SEED_VISIT_TYPES = (MUSEUM_VISIT,)


@event.listens_for(PlaceKind.__table__, "after_create")
def _fill_place_kinds(target: Table, connection: Connection, **_: Any) -> None:
    connection.execute(insert(target), [{"name": name} for name in SEED_PLACE_KINDS])


class Place(_Pictured, _Addressed, _Located, Base):
    """
    A place: a museum, a hall, a club, a park ("Tmuna Theater", in the city
    Tel Aviv), of its kinds (place_kinds). A concert points to the place it
    was at, and a visit to the place visited. The same name may be a place
    in two cities, but only once in each. It may have a photo, with its
    credit. Shared: the same for every account, kept by admins (SHARED);
    what a user thinks of it is in their visits.
    """

    __tablename__ = "places"
    __table_args__ = (UniqueConstraint("name", "city_id", name="uq_place_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # the city it is in (the Cities page)
    city_id: Mapped[int | None] = mapped_column(ForeignKey("cities.id", ondelete="SET NULL"), nullable=True, index=True)
    city: Mapped[City | None] = relationship(back_populates="places")
    website: Mapped[str] = mapped_column(String(1000), nullable=False, default="")

    kinds: Mapped[list[PlaceKind]] = relationship(
        secondary=place_kind_links, back_populates="places", order_by=lambda: PlaceKind.name
    )
    concerts: Mapped[list[Concert]] = relationship(back_populates="place")
    visits: Mapped[list[Visit]] = relationship(back_populates="place")


class VisitType(Base):
    """
    What a visit was: "Museum visit", ... more with time. Shared, kept by
    admins (SHARED).
    """

    __tablename__ = "visit_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)

    visits: Mapped[list[Visit]] = relationship(back_populates="type")


@event.listens_for(VisitType.__table__, "after_create")
def _fill_visit_types(target: Table, connection: Connection, **_: Any) -> None:
    connection.execute(insert(target), [{"name": name} for name in SEED_VISIT_TYPES])


class Visit(_Dated, Base):
    """
    A user's visit to a place, of a type (a museum visit, ...): when, what
    they thought of it, and who they went with. The user's own, of a place
    that is everyone's.
    """

    __tablename__ = "visits"
    __table_args__ = (
        CheckConstraint(f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_visit_rating_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # the place visited (the Places page); a place an admin deleted leaves its visits with none
    place_id: Mapped[int | None] = mapped_column(ForeignKey("places.id", ondelete="SET NULL"), nullable=True, index=True)
    place: Mapped[Place | None] = relationship(back_populates="visits")
    type_id: Mapped[int] = mapped_column(ForeignKey("visit_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    type: Mapped[VisitType] = relationship(back_populates="visits")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tickets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # went alone: no one is missing from people, there was no one; never true with people
    alone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())

    people: Mapped[list[Person]] = relationship(secondary=visit_companions, back_populates="visits")


class Concert(_Pictured, _Dated, Base):
    __tablename__ = "concert_visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    event: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    genre: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    # where it was (the Places page); none when not known
    place_id: Mapped[int | None] = mapped_column(ForeignKey("places.id", ondelete="SET NULL"), nullable=True, index=True)
    place: Mapped[Place | None] = relationship(back_populates="concerts")
    tickets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # seen on TV rather than in the hall
    broadcast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # went alone: no one is missing from people, there was no one; never true with people
    alone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    image: Mapped[Image | None] = relationship()

    # who the user went with
    people: Mapped[list[Person]] = relationship(secondary=concert_companions, back_populates="concerts")
    # who was on stage
    performers: Mapped[list[Person]] = relationship(secondary=concert_performers, back_populates="performed")
    # the groups that performed, each a collection of people
    groups: Mapped[list[Group]] = relationship(secondary=concert_groups, back_populates="concerts")


class Group(_Pictured, Base):
    """
    A group of people known by its own name: a band ("Pink Floyd"), a trio,
    a choir. Its members are the user's people; a concert points to the
    groups that performed at it.
    """

    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_group_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    website: Mapped[str] = mapped_column(String(1000), nullable=False, default="")

    members: Mapped[list[Person]] = relationship(secondary=group_members, back_populates="groups", order_by=lambda: Person.id)
    concerts: Mapped[list[Concert]] = relationship(secondary=concert_groups, back_populates="groups")


class Device(_Pictured, Base):
    """
    What something was played on: "Samsung S10", "Sansa Clip 2", "Desktop".
    An enumeration the user keeps themselves (the Devices page); an audio
    course, an audio book, a podcast episode or a YouTube video points to one. Its photo is the device's own
    (scripts/fetch_pictures.py --only devices takes Wikipedia's).
    """

    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_device_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # the short name the old MySQL database knew it by ("" for one that was never there), and what it plays
    slug: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    is_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_browser: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())

    audio_courses: Mapped[list[AudioCourse]] = relationship(back_populates="device")
    audio_book_listens: Mapped[list[AudioBookListen]] = relationship(back_populates="device")
    youtube_videos: Mapped[list[YouTubeVideo]] = relationship(back_populates="device")
    episodes_heard: Mapped[list[EpisodeHeard]] = relationship(back_populates="device")
    film_watches: Mapped[list[FilmWatch]] = relationship(back_populates="device")


class Location(Base):
    """
    Where something was watched or heard: "Home", "Night Walks", "Lev
    cinema, Tel Aviv", a flight. A list the user keeps themselves (the
    Locations page), as devices are; an audio course, an audio book
    listen, a podcast episode heard, a YouTube video or a film watch
    points to one. slug is the short name the old MySQL database knew it
    by ("" for one that was never there), and is_video says films are
    watched there.
    """

    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_location_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    slug: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    is_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())

    audio_courses: Mapped[list[AudioCourse]] = relationship(back_populates="location")
    audio_book_listens: Mapped[list[AudioBookListen]] = relationship(back_populates="location")
    youtube_videos: Mapped[list[YouTubeVideo]] = relationship(back_populates="location")
    episodes_heard: Mapped[list[EpisodeHeard]] = relationship(back_populates="location")
    film_watches: Mapped[list[FilmWatch]] = relationship(back_populates="location")


class Honorific(Base):
    """
    A title a person's name may carry ("Prof.", "Ph.D."; people.honorific
    holds it) and what it means ("Professor"). Shared: the same for every
    account. The old MySQL database's list of them (plan.md).
    """

    __tablename__ = "honorifics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")


class TagGroup(Base):
    """
    A group of tags the old MySQL database put works in (its TbTgTagGrp):
    the audio courses, audio books heard and talks that point to it with
    tag_group_id. The one the old database had has no name and no tags.
    """

    __tablename__ = "tag_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class Activity(Base):
    """
    Something the user does again and again and keeps a log of: "drum
    training", "night walk with lectures", "upgrade blog". A list the user
    keeps themselves (the Activities page); each time it was done is an
    ActivityDone. Brought from the old MySQL database (plan.md, stage 12).
    """

    __tablename__ = "activities"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_activity_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    done: Mapped[list[ActivityDone]] = relationship(back_populates="activity")


class ActivityDone(_Dated, Base):
    """
    One time the user did an activity: when (_Dated; the old log kept the
    time it ended, and for some no time), where (one of their locations)
    and a remark ("called my brother"). The Activity log page.
    """

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # an activity that was done is not deleted (RESTRICT)
    activity_id: Mapped[int] = mapped_column(
        ForeignKey("activities.id", ondelete="RESTRICT", name="fk_activity_log_activity_id"), nullable=False, index=True
    )
    activity: Mapped[Activity] = relationship(back_populates="done")
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("locations.id", ondelete="SET NULL", name="fk_activity_log_location_id"), nullable=True, index=True
    )
    location: Mapped[Location | None] = relationship()
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class MusicPlay(_Dated, Base):
    """
    A track of music the user played, and when (_Dated): what its file's
    tags say (title, track, artist, album, year, genre, comment) and the
    file itself (path, where the user keeps it). The Music played page;
    brought from the old MySQL database (plan.md, stage 13).
    """

    __tablename__ = "music_plays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    # as the tags write them: "1", "01/12"; a year "1963"
    track: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    artist: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    album: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    year: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    genre: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    path: Mapped[str] = mapped_column(String(1024), nullable=False, default="", server_default="")

    @property
    def name(self) -> str:
        """The title, or the file's name for a track with none."""
        return self.title or self.path.rsplit("/", 1)[-1]


class TaughtCourse(Base):
    """
    A course the user teaches, in its category: "Java" "Programming",
    "Linux" "Device drivers". The Courses taught page; brought from the old
    MySQL database (plan.md, stage 13).
    """

    __tablename__ = "taught_courses"
    __table_args__ = (UniqueConstraint("owner_id", "category", "name", name="uq_taught_course"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class Graph(Base):
    """
    A series of numbers the user measured over time ("openbook_progress"),
    each a GraphPoint. The Graphs page draws it; brought from the old MySQL
    database (plan.md, stage 13).
    """

    __tablename__ = "graphs"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_graph_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    points: Mapped[list[GraphPoint]] = relationship(
        back_populates="graph", cascade="all, delete-orphan", order_by=lambda: (GraphPoint.at_utcz, GraphPoint.id)
    )


class GraphPoint(Base):
    """One sample of a graph: when (UTC), its value, and the tag it was taken at (the old database's: a commit's hash)."""

    __tablename__ = "graph_points"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    graph_id: Mapped[int] = mapped_column(
        ForeignKey("graphs.id", ondelete="CASCADE", name="fk_graph_points_graph_id"), nullable=False, index=True
    )
    graph: Mapped[Graph] = relationship(back_populates="points")
    at_utcz: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    tag: Mapped[str] = mapped_column(String(256), nullable=False, default="", server_default="")


class Color(Base):
    """
    A named color ("ghost white": 248, 248, 255), and when it was added.
    The Colors page; brought from the old MySQL database (plan.md, stage
    13), which had the X11 color names.
    """

    __tablename__ = "colors"
    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_color_name"),
        CheckConstraint(
            "red BETWEEN 0 AND 255 AND green BETWEEN 0 AND 255 AND blue BETWEEN 0 AND 255", name="ck_color_components"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    red: Mapped[int] = mapped_column(Integer, nullable=False)
    green: Mapped[int] = mapped_column(Integer, nullable=False)
    blue: Mapped[int] = mapped_column(Integer, nullable=False)
    added_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class Calendar(Base):
    """A calendar the user keeps ("Personal", "Tasks"): its name. The Calendars page; from the old MySQL database (plan.md, stage 13)."""

    __tablename__ = "calendars"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_calendar_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)


class Backup(Base):
    """A backup the user made, when (UTC), and a remark. The Backups page; from the old MySQL database (plan.md, stage 13)."""

    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    at_utcz: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    @property
    def name(self) -> str:
        """When it was made, in UTC, to the minute."""
        return f"Backup of {self.at_utcz:%Y-%m-%d %H:%M} UTC"


def location_named(session: Session, owner_id: int, name: str) -> Location | None:
    """
    The owner's location of that name, made (and added to the session) the
    first time it is named; None for no name. Nothing is flushed: the row
    that names it may be half made.
    """
    name = " ".join(name.split())
    if not name:
        return None
    for pending in session.new:
        if isinstance(pending, Location) and (pending.owner_id, pending.name) == (owner_id, name):
            return pending
    with session.no_autoflush:
        location = session.scalars(select(Location).where(Location.owner_id == owner_id, Location.name == name)).first()
    if location is None:
        location = Location(owner_id=owner_id, name=name)
        session.add(location)
    return location


class AudioCourse(_Dated, Base):
    """
    An audio course listened to (The Great Courses, Audible, ...). The date
    (_Dated) is when it was finished; one still in progress has none, only
    started_utcz and progress. Imported from veltzer.github.io's
    audio_courses.yaml, which it keeps field for field.
    """

    __tablename__ = "audio_courses"
    __table_args__ = (
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_audio_course_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # what it was played on: one of the user's own devices
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    device: Mapped[Device | None] = relationship(back_populates="audio_courses")
    # where it was listened to ("Night Walks", "Car")
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True)
    location: Mapped[Location | None] = relationship(back_populates="audio_courses")

    @property
    def listened_at(self) -> str:
        """Where, by its name: the location's, or "" with none."""
        return self.location.name if self.location else ""

    # still in progress: when it was started, and how far it got ("4/24" lectures)
    started_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    ended_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    progress: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # where it is sold: The Great Courses (id and URL slug) or Audible (ASIN)
    great_courses_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    great_courses_slug: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    audible_asin: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # any other page about the course, for one that is no longer sold
    link: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # a video course, watched (The Great Courses sell both): most are audio, heard
    video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    image_id: Mapped[int | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"), nullable=True)
    image: Mapped[Image | None] = relationship()

    lecturers: Mapped[list[Person]] = relationship(secondary=audio_course_lecturers, back_populates="lectured")
    # how long it runs, how many bytes its files are and in how many parts it comes
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    parts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # the language it was heard in, and when the review was written (UTC): not known for most
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code", name="fk_audio_courses_language"), nullable=True)
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # how long it runs in seconds, to the hundredth, where that is known (the old database measured it so; minutes rounds it)
    seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # when its length was last refreshed from its source (the old database's bookkeeping, kept)
    length_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # the tag group of the old database it was in (tag_groups)
    tag_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag_groups.id", ondelete="SET NULL", name="fk_audio_courses_tag_group_id"), nullable=True, index=True
    )
    # its files, in order, and who made it (an organization's credit) and its ids on other sites
    files: Mapped[list[MediaFile]] = relationship(
        cascade="all, delete-orphan", order_by=lambda: (MediaFile.position, MediaFile.id), lazy="selectin"
    )
    credits: Mapped[list[Credit]] = relationship(back_populates="audio_course", cascade="all, delete-orphan", lazy="selectin")
    external_ids: Mapped[list[ExternalId]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class MediaFile(Base):
    """
    A file of an audio course or of a version of an audio book, where the
    user keeps it (a path on their disk), in order: position is the part it
    is, from 1. Brought from the old MySQL database (plan.md, stages 9 and
    10), whose chapters they were.
    """

    __tablename__ = "media_files"
    __table_args__ = (
        UniqueConstraint("audio_course_id", "position", "path", name="uq_media_file"),
        UniqueConstraint("audio_book_version_id", "position", "path", name="uq_media_file_of_version"),
        UniqueConstraint("talk_id", "position", "path", name="uq_media_file_of_talk"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    audio_course_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_courses.id", ondelete="CASCADE"), nullable=True, index=True
    )
    audio_book_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_book_versions.id", ondelete="CASCADE", name="fk_media_files_audio_book_version_id"),
        nullable=True,
        index=True,
    )
    # or of a talk (plan.md, stage 14)
    talk_id: Mapped[int | None] = mapped_column(
        ForeignKey("talks.id", ondelete="CASCADE", name="fk_media_files_talk_id"), nullable=True, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)


# what an audio book version is -> its name: a book in the user's Audible
# library (found again there by its ASIN), or MP3 files
AUDIO_BOOK_KINDS: dict[str, str] = {
    "audible": "Audible",
    "mp3": "MP3",
}


class AudioBook(Base):
    """
    An audio book: its title, subtitle, authors and series. Shared:
    the same for every account, kept by admins (SHARED). It comes in versions
    (AudioBookVersion: an Audible one, MP3 files, ...), each with what is
    its own; what a user thinks of the book is their AudioBookHeard, and each
    version they heard is their AudioBookListen. A book is in My World once
    by its title, subtitle and authors.
    """

    __tablename__ = "audio_books"
    __table_args__ = (UniqueConstraint("name", "subtitle", "authors", name="uq_audio_book_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # the title
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # as the source writes them: "Sam Harris, David Chalmers"
    authors: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    series: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    # its place in the series: "2", "0.5"
    series_sequence: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # the book in catalogs (the Audio book ids importer fills them from Open
    # Library): its Open Library work ("OL27482W"), a Goodreads book of it, its
    # Wikidata item ("Q190192")
    openlibrary_id: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    goodreads_id: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    wikidata_id: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    versions: Mapped[list[AudioBookVersion]] = relationship(
        back_populates="book", cascade="all, delete-orphan", order_by="AudioBookVersion.id"
    )
    heard: Mapped[list[AudioBookHeard]] = relationship(back_populates="book")
    # who wrote, translated or published it, and its ids on other sites: the user's own (plan.md, stage 10)
    credits: Mapped[list[Credit]] = relationship(back_populates="audio_book", cascade="all, delete-orphan")
    external_ids: Mapped[list[ExternalId]] = relationship(cascade="all, delete-orphan")


class AudioBookVersion(Base):
    """
    One version of an audio book (shared, as the book is): the Audible one,
    or MP3 files. Each has its own cover, and says who reads it and how long
    it is; an Audible one
    also what Audible says of it (its ASIN, genres, rating there, when it
    came out, its cover's address), MP3 files how many parts they are. An
    Audible book is in My World once by its ASIN.
    """

    __tablename__ = "audio_book_versions"
    __table_args__ = (
        # NULLs never clash: an MP3 version has no ASIN
        UniqueConstraint("asin", name="uq_audio_book_version_asin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("audio_books.id", ondelete="CASCADE", name="fk_audio_book_versions_book_id"), nullable=False, index=True
    )
    book: Mapped[AudioBook] = relationship(back_populates="versions")
    # one of AUDIO_BOOK_KINDS
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # as the source writes them: "Jordan Bridges"
    narrators: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Audible's: the book's id there, and what it says of it
    asin: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # as Audible lists them: each genre's path from its top genre down, one
    # after another, so a top genre comes again for each path
    genres: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # its rating at Audible (of 5) and by how many
    source_rating: Mapped[float | None] = mapped_column(Double, nullable=True)
    source_ratings: Mapped[int | None] = mapped_column(Integer, nullable=True)
    released: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    # the address of its cover at Audible (the cover itself is image)
    cover_url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # MP3's: how many files (parts, discs) it comes in
    parts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # its cover: an Audible one's is Audible's, MP3 files' a print edition's
    image_id: Mapped[int | None] = mapped_column(
        ForeignKey("images.id", ondelete="SET NULL", name="fk_audio_book_versions_image_id"), nullable=True
    )
    image: Mapped[Image | None] = relationship()
    listens: Mapped[list[AudioBookListen]] = relationship(back_populates="version")
    # how many bytes its files are, and the language it is in
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    language: Mapped[str | None] = mapped_column(
        ForeignKey("languages.code", name="fk_audio_book_versions_language"), nullable=True
    )
    # how long it runs in seconds, to the hundredth, where that is known (the old database measured it so; minutes rounds it)
    seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # when its length was last refreshed from its source (the old database's bookkeeping, kept)
    length_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # the title of this version, where it is not the book's (what the old database called the copy the user heard)
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    # who read or produced it (the user's own), and its files, in order, where the user keeps them
    credits: Mapped[list[Credit]] = relationship(back_populates="audio_book_version", cascade="all, delete-orphan")
    files: Mapped[list[MediaFile]] = relationship(
        cascade="all, delete-orphan", order_by=lambda: (MediaFile.position, MediaFile.id)
    )


class AudioBookHeard(Base):
    """
    An audio book (a shared one) the user heard, and what they think of it:
    their rating and review. The user's own; the versions of it they heard
    are their AudioBookListen rows. A book is in a user's once.
    """

    __tablename__ = "audio_books_heard"
    __table_args__ = (
        UniqueConstraint("owner_id", "book_id", name="uq_audio_book_heard"),
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_audio_book_heard_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # a book someone heard is not deleted (RESTRICT)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("audio_books.id", ondelete="RESTRICT", name="fk_audio_books_heard_book_id"), nullable=False, index=True
    )
    book: Mapped[AudioBook] = relationship(back_populates="heard")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # when the review was written (UTC): not known for most
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class AudioBookListen(_Dated, Base):
    """
    A version of an audio book (a shared one) the user heard: whether they
    finished it and when (the date, _Dated), how much of it they heard
    (Audible says), when they started and how far they got ("did part03"),
    where they heard it and on what device; of an Audible one, when it came
    into their library there and when they bought it. A version is in a
    user's once.
    """

    __tablename__ = "audio_book_listens"
    __table_args__ = (UniqueConstraint("owner_id", "version_id", name="uq_audio_book_listen"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # a version someone heard is not deleted (RESTRICT)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("audio_book_versions.id", ondelete="RESTRICT", name="fk_audio_book_listens_version_id"),
        nullable=False,
        index=True,
    )
    version: Mapped[AudioBookVersion] = relationship(back_populates="listens")
    finished: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # how much of it was heard, 0 to 100, as Audible says
    percent_heard: Mapped[float | None] = mapped_column(Double, nullable=True)
    # not finished: when it was started, and how far it got ("did part03")
    started_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    progress: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # where it was heard ("Night Walks"), and on what: one of the user's own devices
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True)
    location: Mapped[Location | None] = relationship(back_populates="audio_book_listens")

    @property
    def listened_at(self) -> str:
        """Where, by its name: the location's, or "" with none."""
        return self.location.name if self.location else ""

    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL", name="fk_audio_book_listens_device_id"), nullable=True
    )
    device: Mapped[Device | None] = relationship(back_populates="audio_book_listens")
    # Audible's: when it came into the user's library there, and when they bought it
    added_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    purchased_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # the language it was heard in, and a remark: not known for most
    language: Mapped[str | None] = mapped_column(
        ForeignKey("languages.code", name="fk_audio_book_listens_language"), nullable=True
    )
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # the tag group of the old database it was in (tag_groups)
    tag_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag_groups.id", ondelete="SET NULL", name="fk_audio_book_listens_tag_group_id"), nullable=True, index=True
    )


class Podcast(Base):
    """
    A podcast: its name, its page, its RSS feed and its cover. Shared: the
    same for every account, kept by admins (SHARED), its episodes brought
    from its feed by the Podcast feeds importer (an admin's). What a user
    thinks of it is their PodcastHeard; a podcast someone heard is not
    deleted.
    """

    __tablename__ = "podcasts"
    __table_args__ = (UniqueConstraint("name", name="uq_podcast_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    # its page ("https://therestishistory.com/club"), and its feed, which says its episodes
    url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    rss_feed: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    image_id: Mapped[int | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"), nullable=True)
    image: Mapped[Image | None] = relationship()
    episodes: Mapped[list[PodcastEpisode]] = relationship(
        back_populates="podcast", cascade="all, delete-orphan", passive_deletes=True
    )
    heard: Mapped[list[PodcastHeard]] = relationship(back_populates="podcast", passive_deletes=True)


class PodcastEpisode(Base):
    """
    An episode of a podcast, every field as its feed gives it (title,
    description, when published, its number, length, type, explicit, the
    audio's and the image's addresses, author, guid). Shared, kept by admins
    (SHARED): who heard it, when, where and what they thought is their
    EpisodeHeard. An episode is in a podcast once, by its feed's guid.
    """

    __tablename__ = "podcast_episodes"
    __table_args__ = (
        # an episode typed in by hand may have no guid (NULLs never clash)
        UniqueConstraint("podcast_id", "guid", name="uq_podcast_episode_guid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    podcast_id: Mapped[int] = mapped_column(
        ForeignKey("podcasts.id", ondelete="CASCADE", name="fk_podcast_episodes_podcast_id"), nullable=False, index=True
    )
    podcast: Mapped[Podcast] = relationship(back_populates="episodes")
    # the feed's: title, description, pubDate (in UTC), episode (its number), duration
    # (in seconds), episodeType ("full", "trailer"), explicit ("yes", "no", "false": as
    # the feed says it), the audio (enclosure_url) and the episode's image, author, guid
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    episode_type: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    explicit: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    enclosure_url: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    image_url: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    author: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    guid: Mapped[str | None] = mapped_column(String(500), nullable=True)
    heard: Mapped[list[EpisodeHeard]] = relationship(back_populates="episode", passive_deletes=True)


class PodcastHeard(Base):
    """
    A podcast (a shared one) the user listens to, and what they think of it:
    their rating and review. The user's own; the episodes of it they heard
    are their EpisodeHeard rows. A podcast is in a user's once.
    """

    __tablename__ = "podcasts_heard"
    __table_args__ = (
        UniqueConstraint("owner_id", "podcast_id", name="uq_podcast_heard"),
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_podcast_heard_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # a podcast someone heard is not deleted (RESTRICT)
    podcast_id: Mapped[int] = mapped_column(
        ForeignKey("podcasts.id", ondelete="RESTRICT", name="fk_podcasts_heard_podcast_id"), nullable=False, index=True
    )
    podcast: Mapped[Podcast] = relationship(back_populates="heard")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")


class EpisodeHeard(_Dated, Base):
    """
    An episode (a shared one) the user heard; the date (_Dated) is when.
    Where it was heard and on what device, as an audio course has them, and
    the user's own rating and review. An episode is in a user's once.
    """

    __tablename__ = "episodes_heard"
    __table_args__ = (
        UniqueConstraint("owner_id", "episode_id", name="uq_episode_heard"),
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_episode_heard_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # an episode someone heard is not deleted (RESTRICT)
    episode_id: Mapped[int] = mapped_column(
        ForeignKey("podcast_episodes.id", ondelete="RESTRICT", name="fk_episodes_heard_episode_id"), nullable=False, index=True
    )
    episode: Mapped[PodcastEpisode] = relationship(back_populates="heard")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # where it was heard ("Night Walks"), and on what: one of the user's own devices
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True)
    location: Mapped[Location | None] = relationship(back_populates="episodes_heard")

    @property
    def listened_at(self) -> str:
        """Where, by its name: the location's, or "" with none."""
        return self.location.name if self.location else ""

    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL", name="fk_episodes_heard_device_id"), nullable=True
    )
    device: Mapped[Device | None] = relationship(back_populates="episodes_heard")


# a YouTube video id: 11 characters of the URL-safe base64 alphabet
YOUTUBE_ID_LENGTH = 11


class YouTubeVideo(_Dated, Base):
    """
    A YouTube video watched; the date (_Dated) is when. Imported from
    veltzer.github.io's video_youtube.yaml (and its watch history), which it
    keeps field for field; My World keeps them now.
    The page and the thumbnail are YouTube's own, found by youtube_id.
    A video watched again is another row, with its own date: one watching
    is one row, as an audio course heard twice is two.
    """

    __tablename__ = "youtube_videos"
    __table_args__ = (
        Index("ix_youtube_videos_owner_youtube_id", "owner_id", "youtube_id"),
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_youtube_video_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    youtube_id: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # what it was watched on: one of the user's own devices
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    device: Mapped[Device | None] = relationship(back_populates="youtube_videos")
    # where it was watched ("Home")
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True)
    location: Mapped[Location | None] = relationship(back_populates="youtube_videos")

    @property
    def watched_at(self) -> str:
        """Where, by its name: the location's, or "" with none."""
        return self.location.name if self.location else ""

    # what YouTube says about it (from the watch history): channel, category,
    # length in seconds, the day it was uploaded and how many views it had
    channel: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    views: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # YouTube no longer has it (deleted or private): only its id is known
    unavailable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # when the review was written, in UTC, the language it was watched in, and a remark: not known for most
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code", name="fk_youtube_videos_language"), nullable=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # how long it runs in seconds, to the hundredth, where that is known (the old database measured it so; minutes rounds it)
    seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # how many bytes its file is, where the user kept one
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # when its length was last refreshed from its source (the old database's bookkeeping, kept)
    length_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # when its size was last refreshed from its source (the old database's bookkeeping, kept)
    size_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # who watched it with the user
    people: Mapped[list[Person]] = relationship(secondary=youtube_video_companions)


# what a talk is -> its name: one watched, or one heard (a lecture, a radio show, an essay read aloud)
TALK_KINDS: dict[str, str] = {
    "video": "Video talk",
    "lecture": "Audio lecture",
    "show": "Audio show",
    "essay": "Audio essay",
}


class Talk(_Dated, Base):
    """
    A talk watched or heard, that is no YouTube video and no course: a TED
    talk, a conference talk, a lecture, a radio show, an essay read aloud.
    The date (_Dated) is when; one watched again is another row, as a
    YouTube video is. Its ids on other sites (the TED talk, the address it
    was at), who gave and produced it (credits) and its files are rows of
    their own. Brought from the old MySQL database (plan.md, stage 14).
    """

    __tablename__ = "talks"
    __table_args__ = (
        CheckConstraint(f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_talk_rating_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="video", server_default="video")
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # what it was watched on and where: one of the user's own devices and locations
    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL", name="fk_talks_device_id"), nullable=True, index=True
    )
    device: Mapped[Device | None] = relationship()
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("locations.id", ondelete="SET NULL", name="fk_talks_location_id"), nullable=True, index=True
    )
    location: Mapped[Location | None] = relationship()
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code", name="fk_talks_language"), nullable=True)
    # how long it runs, how many bytes its files are and in how many parts it comes
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    parts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # how long it runs in seconds, to the hundredth, where that is known (the old database measured it so; minutes rounds it)
    seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # when its length was last refreshed from its source (the old database's bookkeeping, kept)
    length_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # when its size was last refreshed from its source (the old database's bookkeeping, kept)
    size_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # the tag group of the old database it was in (tag_groups)
    tag_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag_groups.id", ondelete="SET NULL", name="fk_talks_tag_group_id"), nullable=True, index=True
    )
    credits: Mapped[list[Credit]] = relationship(back_populates="talk", cascade="all, delete-orphan", lazy="selectin")
    external_ids: Mapped[list[ExternalId]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    files: Mapped[list[MediaFile]] = relationship(
        cascade="all, delete-orphan", order_by=lambda: (MediaFile.position, MediaFile.id), lazy="selectin"
    )


# what a film is -> its name: a film, or a series (of seasons)
FILM_KINDS: dict[str, str] = {
    "film": "Film",
    "series": "Series",
}

# where the user is with a film watch -> its name: watched, or one they mean to see
FILM_WATCH_STATUSES: dict[str, str] = {
    "done": "Watched",
    "wishlist": "Want to see",
}


class Film(Base):
    """
    A film, or a series (kind, FILM_KINDS): its title, the year it came out
    (a series, the year it started), who directed it, its genres,
    its poster and its ids on IMDb ("tt0816692"), The Movie Database,
    Wikidata ("Q13417189") and Rotten Tomatoes ("m/interstellar_2014").
    Shared: the same for every account, kept by admins (SHARED); each time a
    user watched it, or means to, is their FilmWatch. A film is in My World
    once by its IMDb id.
    """

    __tablename__ = "films"
    __table_args__ = (
        # NULLs never clash: a film typed in without its IMDb id
        UniqueConstraint("imdb_id", name="uq_film_imdb_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # one of FILM_KINDS: the Films page lists the films, the Series page the series
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="film", server_default="film")
    # the title
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # as the source writes them: "Joel Coen, Ethan Coen"
    directors: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    genres: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    imdb_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wikidata_id: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    rotten_tomatoes_id: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # its poster
    image_id: Mapped[int | None] = mapped_column(
        ForeignKey("images.id", ondelete="SET NULL", name="fk_films_image_id"), nullable=True
    )
    image: Mapped[Image | None] = relationship()
    # how long it runs, in minutes
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # how long it runs in seconds, to the hundredth, where that is known (the old database measured it so; minutes rounds it)
    seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # how many parts it is in (a series of episodes the old database kept as one work)
    parts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # when its name (from IMDb) was last refreshed from its source (the old database's bookkeeping, kept)
    name_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # when its other titles (from IMDb) was last refreshed from its source (the old database's bookkeeping, kept)
    titles_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # when its length was last refreshed from its source (the old database's bookkeeping, kept)
    length_checked_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    watches: Mapped[list[FilmWatch]] = relationship(back_populates="film")
    # the other titles it goes by, by title
    titles: Mapped[list[FilmTitle]] = relationship(
        back_populates="film", cascade="all, delete-orphan", order_by=lambda: FilmTitle.title
    )


class FilmTitle(Base):
    """
    Another title a film goes by: its title in another country or language
    ("Léon", "The Professional"). Shared, as the film is. Brought from the
    old MySQL database (plan.md, stage 7), which did not say the language.
    """

    __tablename__ = "film_titles"
    __table_args__ = (UniqueConstraint("film_id", "title", name="uq_film_title"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    film_id: Mapped[int] = mapped_column(ForeignKey("films.id", ondelete="CASCADE"), nullable=False, index=True)
    film: Mapped[Film] = relationship(back_populates="titles")
    title: Mapped[str] = mapped_column(String(500), nullable=False)


class Credit(Base):
    """
    What one of the user's people, or one of their organizations, did in a
    work: directed a film, produced an audio course. role is one of
    credit_roles ("Movie Director", "Producer"), and checked_at when the
    credit was last checked against its source. It is of one work: a film
    (film_id), an audio course (audio_course_id), an audio book (its author,
    translator, publisher: audio_book_id) or a version of one (its narrator,
    producer: audio_book_version_id); the later stages of plan.md add the
    others. The user's own, as their people are, though a
    film is shared.
    """

    __tablename__ = "credits"
    __table_args__ = (
        UniqueConstraint("owner_id", "film_id", "person_id", "role_id", name="uq_credit"),
        CheckConstraint("person_id IS NOT NULL OR organization_id IS NOT NULL", name="ck_credit_someone"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("credit_roles.id", ondelete="RESTRICT"), nullable=False, index=True)
    role: Mapped[CreditRole] = relationship()
    # who: a person, or else an organization
    person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=True, index=True)
    person: Mapped[Person | None] = relationship(back_populates="credits")
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE", name="fk_credits_organization_id"), nullable=True, index=True
    )
    organization: Mapped[Organization | None] = relationship(lazy="selectin")
    film_id: Mapped[int | None] = mapped_column(ForeignKey("films.id", ondelete="CASCADE"), nullable=True, index=True)
    film: Mapped[Film | None] = relationship()
    audio_course_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_courses.id", ondelete="CASCADE", name="fk_credits_audio_course_id"), nullable=True, index=True
    )
    audio_course: Mapped[AudioCourse | None] = relationship(back_populates="credits")
    audio_book_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_books.id", ondelete="CASCADE", name="fk_credits_audio_book_id"), nullable=True, index=True
    )
    audio_book: Mapped[AudioBook | None] = relationship(back_populates="credits")
    audio_book_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_book_versions.id", ondelete="CASCADE", name="fk_credits_audio_book_version_id"),
        nullable=True,
        index=True,
    )
    audio_book_version: Mapped[AudioBookVersion | None] = relationship(back_populates="credits")
    # or a talk (who gave it, who produced it: plan.md, stage 14)
    talk_id: Mapped[int | None] = mapped_column(
        ForeignKey("talks.id", ondelete="CASCADE", name="fk_credits_talk_id"), nullable=True, index=True
    )
    talk: Mapped[Talk | None] = relationship(back_populates="credits")
    checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    @property
    def name(self) -> str:
        """The work the credit is in, by its name."""
        if self.film:
            return self.film.name
        if self.audio_course:
            return self.audio_course.name
        if self.audio_book:
            return self.audio_book.name
        if self.talk:
            return self.talk.name
        return self.audio_book_version.book.name if self.audio_book_version else ""


class Evidence(Base):
    """
    How the user knows they saw a work: they remember the cinema, IMDb's
    list of their ratings says so, the tape is on the shelf. kind is one of
    evidence_kinds ("view_cinema"), and it is of one work: a film
    (film_id). The user's own, though the film is shared.
    """

    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("owner_id", "film_id", "kind_id", name="uq_evidence"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind_id: Mapped[int] = mapped_column(ForeignKey("evidence_kinds.id", ondelete="RESTRICT"), nullable=False, index=True)
    kind: Mapped[EvidenceKind] = relationship()
    film_id: Mapped[int | None] = mapped_column(ForeignKey("films.id", ondelete="CASCADE"), nullable=True, index=True)
    film: Mapped[Film | None] = relationship()


class FilmWatch(_Dated, Base):
    """
    A time the user watched a film (a shared one), or one they mean to see
    (status): when (the date, _Dated), where, on what (a device or a service:
    "Netflix") and with whom, their rating and what they thought of it, and
    who recommended it to them; of a series, the seasons they saw and those
    they know they did not. A film watched twice has two, each with its own
    rating and review.
    """

    __tablename__ = "film_watches"
    __table_args__ = (
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})", name="ck_film_watch_rating_range"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_film_watches_owner_id"), nullable=False, index=True
    )
    # a film someone watched is not deleted (RESTRICT)
    film_id: Mapped[int] = mapped_column(
        ForeignKey("films.id", ondelete="RESTRICT", name="fk_film_watches_film_id"), nullable=False, index=True
    )
    film: Mapped[Film] = relationship(back_populates="watches")
    # one of FILM_WATCH_STATUSES
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="done", server_default="done")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # where it was watched ("Home", "Cinemateque, Holon"), and on what: one of the user's own devices
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"), nullable=True, index=True)
    location: Mapped[Location | None] = relationship(back_populates="film_watches")

    @property
    def watched_at(self) -> str:
        """Where, by its name: the location's, or "" with none."""
        return self.location.name if self.location else ""

    device_id: Mapped[int | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL", name="fk_film_watches_device_id"), nullable=True
    )
    device: Mapped[Device | None] = relationship(back_populates="film_watches")
    # who told the user to see it: one of their own people
    recommended_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL", name="fk_film_watches_recommended_by_id"), nullable=True
    )
    recommended_by: Mapped[Person | None] = relationship(back_populates="recommended")
    # anything else said of that time ("with Adel, in Russian")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # the language it was watched in, when said: dubbed, or subtitled
    language: Mapped[str | None] = mapped_column(ForeignKey("languages.code"), nullable=True)
    # how many cinema tickets were bought for it
    tickets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # when the review was written, in UTC, when that is known
    reviewed_utcz: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # a series: the seasons seen ([1, 2, 3]), and those there are that were not ([4, 5])
    seasons_seen: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    seasons_not_seen: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list, server_default="[]")
    # who the user watched it with
    people: Mapped[list[Person]] = relationship(secondary=film_watch_companions, back_populates="film_watches")


class ChessGame(_Dated, Base):
    """
    A game of chess the user played; the date (_Dated) is when. Imported by
    scripts/import_chess.py from PGN files, or added by pasting one game's
    PGN. pgn is the game as it was written, tags and moves, so nothing a
    file said is lost; the other columns are what is listed, sorted and
    searched by, read out of it (myworld.pgn). A game is told from every
    other by source_key (its address at the site it was played on, else a
    hash of its players, day and moves), so one imported twice is one.

    A game may be recorded without its moves: only whom the user played and
    how it ended (scripts/import_chess_xml.py, the games played over the
    board). Such a game has no pgn, no plies and no final position, and the
    side the user played may not be known (color ""): then white and black
    are empty, and opponent and outcome are what it says.
    """

    __tablename__ = "chess_games"
    __table_args__ = (
        UniqueConstraint("owner_id", "source_key", name="uq_chess_game_source"),
        CheckConstraint("color IN ('white', 'black', '')", name="ck_chess_game_color"),
        CheckConstraint("result IN ('1-0', '0-1', '1/2-1/2', '*')", name="ck_chess_game_result"),
        CheckConstraint("outcome IN ('won', 'lost', 'drawn', '')", name="ck_chess_game_outcome"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source_key: Mapped[str] = mapped_column(String(100), nullable=False)
    # the side the user played; "" where it is not known
    color: Mapped[str] = mapped_column(String(5), nullable=False)
    # whom the user played, and how it ended for them ("won", "lost", "drawn"; "" where not known):
    # for a game with both sides, read out of them (myworld.pgn); for one without, as it was recorded
    opponent: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    outcome: Mapped[str] = mapped_column(String(5), nullable=False, default="", server_default="")
    # the players, by the names they went by where it was played, and their ratings then
    white: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    black: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    white_elo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    black_elo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # "1-0" (White won), "0-1", "1/2-1/2", or "*" for a game with no result
    result: Mapped[str] = mapped_column(String(7), nullable=False, default="*")
    # how it ended, in the words of where it was played ("veltzer resigns", "nfloz84 won on time")
    termination: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    time_control: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    eco: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    opening: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    event: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    site: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    # its page at the site it was played on, when it has one
    link: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # how many moves were made, counting each side's
    plies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # where the pieces stood when it ended (the first field of a FEN): the picture of its card
    final_position: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # read only when one game is opened: the list never needs it
    pgn: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)


class YouTubeConnection(Base):
    """
    The user's YouTube account, connected from the Imports page so its
    importers can read it (myworld.youtube): Google's refresh token for the
    youtube.readonly scope, encrypted with a key derived from SECRET_KEY (a
    new SECRET_KEY makes it unreadable, and the user connects again), and
    the name of the channel it is, to show which account is connected.
    """

    __tablename__ = "youtube_connections"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    refresh_token: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    connected_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class CalendarConnection(Base):
    """
    The user's Google Calendar, connected from the Imports page so its
    importers can read it (myworld.gcalendar): Google's refresh token for
    the calendar.readonly scope, encrypted with a key derived from
    SECRET_KEY (a new SECRET_KEY makes it unreadable, and the user connects
    again), and the account's name (its primary calendar's, the email), to
    show which account is connected.
    """

    __tablename__ = "calendar_connections"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    refresh_token: Mapped[str] = mapped_column(Text, nullable=False)
    account: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    connected_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class AudibleConnection(Base):
    """
    The user's Audible account, connected from the Imports page so its
    importer can read the library (myworld.audible): My World is a device of
    the account, and this is what it signs with (the ADP token and the
    device's private key) and the refresh token kept to deregister it, each
    encrypted with a key derived from SECRET_KEY (a new SECRET_KEY makes
    them unreadable, and the user connects again); the Audible store, and
    the account's name, to show which account is connected.
    """

    __tablename__ = "audible_connections"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(10), nullable=False, default="us")
    adp_token: Mapped[str] = mapped_column(Text, nullable=False)
    private_key: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    connected_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


# queued: waiting for its job to start (on Cloud Run, a Cloud Run Jobs execution);
# running: its job is at it; done, failed: it ended
IMPORT_STATUSES = ("queued", "running", "done", "failed")
IMPORT_ENDED = ("done", "failed")


class ImportRun(Base):
    """
    One run of an importer (myworld.importers) by a user: which one, with
    what parameters, whether it was a dry run (done and rolled back), where
    it is (queued, running) or how it ended, what it counted ({"YouTube
    videos added": 3, ...}) and what it said, written as it goes. A run is
    done by a job of its own (myworld.importers.worker), which says it is
    alive (heartbeat_at) while it runs. The Imports page lists a user's runs.
    """

    __tablename__ = "import_runs"
    __table_args__ = (CheckConstraint(f"status IN ({', '.join(repr(s) for s in IMPORT_STATUSES)})", name="ck_import_run_status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    importer: Mapped[str] = mapped_column(String(100), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    counts: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    log: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # when it was asked for (queued), when its job last said it is alive, when it ended
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    heartbeat_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # the Cloud Run Jobs execution doing it ("projects/.../executions/..."), "" when run in the app itself
    execution: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")


class ImportUsage(Base):
    """
    How many import runs a user started in a calendar month (UTC), whatever
    became of them: what the month's limit is counted against. Kept apart
    from the runs, so deleting runs (the Imports page's Clear) gives back
    none of the month's runs.
    """

    __tablename__ = "import_usage"

    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # the first day of the month
    month: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


# a view's name, the last part of its address (/view/<username>/<name>)
VIEW_NAME_MAX = 60
VIEW_NAME_PATTERN = rf"[a-z0-9][a-z0-9._-]{{0,{VIEW_NAME_MAX - 1}}}"
VIEW_ACCESS_PUBLIC = "public"
VIEW_ACCESSES = (VIEW_ACCESS_PUBLIC,)


class SharedView(Base):
    """
    A view: a named selection of a user's own data sets that anyone may open
    at /view/<username>/<name>, read only (doc/views.md).
    """

    __tablename__ = "shared_views"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_shared_view_owner_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(VIEW_NAME_MAX), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # the data sets it shows: library kinds ("book") and views ("concerts"), as the page names them
    datasets: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # who may open it: "public" (anyone with the address); private views are still to come
    access: Mapped[str] = mapped_column(String(20), nullable=False, default=VIEW_ACCESS_PUBLIC, server_default=VIEW_ACCESS_PUBLIC)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    owner: Mapped[User] = relationship()


class ExternalKind(Base):
    """
    A kind of id on another site: "imdb_title_id", "linkedin_id". name is
    what it is known by and never changes; label says it in words; template
    is the address of the page such an id has there, with $external_id where
    the id goes ("http://www.imdb.com/title/tt$external_id/"). Shared, kept
    by admins; brought from the old MySQL database (plan.md, stage 3).
    """

    __tablename__ = "external_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    template: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class ExternalId(Base):
    """
    An id something of the user's has on another site: a person's IMDb id,
    their Wikipedia page. kind says which site and how the id reads there
    (external_kinds), code is the id itself, and checked_at when it was
    last seen to lead to the right page (not known for most). It is of one
    row of the user's: a person (person_id); the later stages of plan.md
    add the works. Brought from the old MySQL database (plan.md, stage 5).
    """

    __tablename__ = "external_ids"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind_id: Mapped[int] = mapped_column(ForeignKey("external_kinds.id", ondelete="RESTRICT"), nullable=False, index=True)
    # a handful of kinds, each loaded once for all the ids that are of it
    kind: Mapped[ExternalKind] = relationship(lazy="selectin")
    code: Mapped[str] = mapped_column(String(300), nullable=False)
    checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), nullable=True, index=True)
    person: Mapped[Person | None] = relationship(back_populates="external_ids")
    # or of an audio course (plan.md, stage 9)
    audio_course_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_courses.id", ondelete="CASCADE", name="fk_external_ids_audio_course_id"), nullable=True, index=True
    )
    # or of a work of the library (plan.md, stage 11)
    library_work_id: Mapped[int | None] = mapped_column(
        ForeignKey("library_works.id", ondelete="CASCADE", name="fk_external_ids_library_work_id"), nullable=True, index=True
    )
    # or of an audio book (plan.md, stage 10)
    audio_book_id: Mapped[int | None] = mapped_column(
        ForeignKey("audio_books.id", ondelete="CASCADE", name="fk_external_ids_audio_book_id"), nullable=True, index=True
    )
    # or of a talk (plan.md, stage 14)
    talk_id: Mapped[int | None] = mapped_column(
        ForeignKey("talks.id", ondelete="CASCADE", name="fk_external_ids_talk_id"), nullable=True, index=True
    )

    @property
    def url(self) -> str:
        """The page the id has on its site: the kind's address, with the id where it goes; "" for a kind with no address."""
        return self.kind.template.replace(EXTERNAL_ID_PLACE, self.code) if self.kind.template else ""


# where the id goes in the address of a kind of id on another site (external_kinds.template)
EXTERNAL_ID_PLACE = "$external_id"


class CreditRole(Base):
    """
    What someone did in a work: "Movie Director", "Narrator", "Publisher".
    slug is what it is known by and never changes ("movie_director"). Shared,
    kept by admins; brought from the old MySQL database (plan.md, stage 3).
    """

    __tablename__ = "credit_roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class EvidenceKind(Base):
    """
    A way a work is known to have been seen, or to be had: "view_cinema"
    (saw it in a movie theater), "have_dvd", "imdb". name is what it is
    known by and never changes. Shared, kept by admins; brought from the
    old MySQL database (plan.md, stage 3).
    """

    __tablename__ = "evidence_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class Genre(Base):
    """
    What kind of story a work tells: "Comedy", "Crime". slug is what it is
    known by and never changes. Shared, kept by admins; brought from the
    old MySQL database (plan.md, stage 3).
    """

    __tablename__ = "genres"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class MediaKind(Base):
    """
    What a copy of a work is on: "DVD", "VHS", "hd file". Shared, kept by
    admins; brought from the old MySQL database (plan.md, stage 3).
    """

    __tablename__ = "media_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class WorkKind(Base):
    """
    A kind of work, as the old MySQL database told them apart: "video
    movie", "audio course", "text book", each with what it is (seen,
    heard, live, read, studied). Shared, kept by admins; brought from the
    old MySQL database (plan.md, stage 3). The works of a kind are in the
    table of ours that kind goes to.
    """

    __tablename__ = "work_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    is_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_live: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    is_study: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


# what the images row of a blob of the old database is called starts with this (mysql-<table>-<id>-<column>): no row of
# ours shows such an image, and it is kept all the same
LEGACY_IMAGE_PREFIX = "mysql-"

# what became of a row of the old database: landed (here as it was, and no more yet), imported (it became
# a row of a table of ours), merged (it was folded into a row that was there), kept (it stays as landed, for good)
LEGACY_LANDED = "landed"
LEGACY_IMPORTED = "imported"
LEGACY_MERGED = "merged"
LEGACY_KEPT = "kept"
LEGACY_STATES = (LEGACY_LANDED, LEGACY_IMPORTED, LEGACY_MERGED, LEGACY_KEPT)
# the states that say a row is accounted for: one that is only landed still waits
LEGACY_SETTLED = (LEGACY_IMPORTED, LEGACY_MERGED, LEGACY_KEPT)


class LegacyRow(Base):
    """
    A row of the old MySQL database (plan.md), as it was: the table it was
    in (source_table), its id there (source_id) and all its columns (data),
    values unchanged, but for a blob, whose bytes are an image of the store
    (myworld.storage) and which is here as what names them: its hash, its
    size and its type. Landed by scripts/import_mysql.py before anything is
    read out of it, so nothing of the old database is lost whatever becomes
    of the rest of the import. A row is here once, by its table and id, so
    landing again adds nothing.

    state says what became of it, and target_table and target_id which row
    it became (imported) or was folded into (merged). target_key says it
    where a number cannot: the key of a row whose key is a text (a
    language's code), or what in the table it was folded into (the rating a
    row of ratings is). All three are empty while it is only landed, and
    for one kept as landed. The import is whole when no row is left landed
    (scripts/check_mysql_import.py).
    """

    __tablename__ = "legacy_rows"
    __table_args__ = (
        UniqueConstraint("owner_id", "source_table", "source_id", name="uq_legacy_row_source"),
        CheckConstraint(f"state IN ({', '.join(repr(s) for s in LEGACY_STATES)})", name="ck_legacy_row_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source_table: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(10), nullable=False, default=LEGACY_LANDED)
    target_table: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_key: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")


class LegacyTable(Base):
    """
    A table of the old MySQL database (plan.md): its name, how it was
    defined there (definition: what SHOW CREATE TABLE said, every column
    with its type) and how many rows it had when it was landed (rows). A
    table that had no rows is here too, so it is known to have been empty
    and not forgotten. Its rows are in legacy_rows (LegacyRow).
    """

    __tablename__ = "legacy_tables"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_legacy_table_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    rows: Mapped[int] = mapped_column(Integer, nullable=False)


def database_url() -> str:
    """
    Where the data lives.

    On Cloud Run the deploy script sets INSTANCE_CONNECTION_NAME and the
    Cloud SQL proxy exposes the instance as a unix socket under /cloudsql.
    Anywhere else DATABASE_URL wins, defaulting to a local sqlite file in the
    git-ignored db.gi/ directory.
    """
    instance = os.environ.get("INSTANCE_CONNECTION_NAME")
    if instance:
        user = os.environ["DB_USER"]
        password = os.environ["DB_PASS"]
        name = os.environ["DB_NAME"]
        socket = f"/cloudsql/{instance}/.s.PGSQL.5432"
        return f"postgresql+pg8000://{user}:{password}@/{name}?unix_sock={socket}"
    return os.environ.get("DATABASE_URL", "sqlite:///db.gi/myworld.sqlite")


def make_engine(url: str | None = None) -> Engine:
    url = url or database_url()
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        os.makedirs(os.path.dirname(url.removeprefix("sqlite:///")) or ".", exist_ok=True)
    engine = create_engine(url, pool_pre_ping=True)
    prepare_schema(engine)
    seed_languages(engine)
    return engine


# The migration (scripts/migrations/versions/) these models are at: a database made
# from them is marked as being there, so scripts/migrate.sh has nothing to do to it.
# A change to the tables is a new migration, and its number goes here.
SCHEMA_REVISION = "0060"


def prepare_schema(engine: Engine) -> None:
    """
    An empty database gets every table, and is marked as being at
    SCHEMA_REVISION. One the migrations keep (it has alembic_version) is
    left alone: only scripts/migrate.sh changes it. One from before the
    migrations kept count gets the tables it lacks, as it always did.
    """
    tables = set(inspect(engine).get_table_names())
    if "alembic_version" in tables:
        return
    Base.metadata.create_all(engine)
    if not tables:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
                )
            )
            connection.execute(
                text("INSERT INTO alembic_version (version_num) VALUES (:revision)"), {"revision": SCHEMA_REVISION}
            )


def seed_languages(engine: Engine) -> None:
    """A languages table that was there already gets the languages of SEED_LANGUAGES it lacks; the others are left as they are."""
    with Session(engine) as session:
        have = set(session.scalars(select(Language.code)))
        session.add_all(
            Language(code=code, name=name, script=script, position=position, native=LANGUAGE_NATIVE.get(code, ""))
            for position, (code, name, script) in enumerate(SEED_LANGUAGES)
            if code not in have
        )
        session.commit()
