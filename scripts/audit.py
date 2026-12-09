"""
Whether every value of the old MySQL database is in a table of ours: each
column of each table that holds anything, row by row, compared with the row
of ours the old row became (legacy_rows says which). Where the reconciliation
(scripts/reconcile.py) counts, this compares every value.

A column of an old table is one of:

- compared: every row's value is set beside what the row of ours says, and
  counted as the same or as differing (with examples);
- not carried: a column no table of ours holds (its values are in the
  landed rows only), said with why;

and a column of the old database that holds anything and has no rule here
is an error: nothing is passed over unseen. An id is the row itself: that
the row is here is what the reconciliation's "found" checks; here the
columns that point at other rows (workId, personId, ...) are compared by
what those rows became.

It only reads.
"""

import collections
import dataclasses
import datetime as dt
import hashlib
from typing import TYPE_CHECKING, Any

from sqlalchemy import Table, select

import legacy
import reconcile
from myworld import names
from myworld.models import Base

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

# how many differing rows of a column are shown
EXAMPLES = 5


@dataclasses.dataclass
class Column:
    """What one column of an old table came to: how many rows were compared, how many agree, and some that do not."""

    table: str
    column: str
    filled: int = 0
    same: int = 0
    rule: str = ""
    carried: bool = True
    differing: list[str] = dataclasses.field(default_factory=list)

    @property
    def differ(self) -> int:
        return self.filled - self.same if self.carried else self.filled


def _text(value: Any) -> str:
    """A text as it is compared: its words, single spaced; nothing is ""."""
    return " ".join(str(value).split()) if value is not None else ""


def _name(value: Any) -> str:
    """A name as it is compared: however it is cased, spaced or hyphenated (names.key)."""
    return names.key(_text(value))


def _same_work(row: dict[str, Any]) -> tuple[Any, ...]:
    """A course or a talk as it is told apart from another: its name, and a course its number."""
    return (_name(row.get("name")), row.get("great_courses_id"), row.get("kind"))


def _holds(text: Any, value: Any) -> bool:
    """Whether a text says a value: its words, however cased, spaced or hyphenated."""
    return bool(_name(value)) and _name(value) in _name(text)


def _filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _when(value: Any) -> Any:
    """An old time (Israel), in UTC as ours are; the old "unknown" is None."""
    return legacy.old_time(value) if value else None


def _checked(value: Any) -> Any:
    """A checked date, kept as the old database wrote it (legacy: datetime.fromisoformat)."""
    return dt.datetime.fromisoformat(str(value)) if value else None


class Audit(reconcile.Reconciler):
    """Every old column, compared with what its rows became."""

    def __init__(self, session: Session, owner_id: int, source: legacy.Source, *, examples: int = EXAMPLES) -> None:
        super().__init__(session, owner_id, source)
        self.examples = examples
        self.columns: dict[tuple[str, str], Column] = {}
        self._all: dict[str, dict[Any, dict[str, Any]]] = {}
        self._logos: Callable[[dict[str, Any]], Any] = lambda _old: None

    # ─── rows of ours ────────────────────────────────────────────────────────

    def all(self, table: str) -> dict[Any, dict[str, Any]]:
        """Every row of a table of ours, by its id (a language by its code)."""
        if table not in self._all:
            model: Table = Base.metadata.tables[table]
            key = "code" if table == "languages" else "id"
            self._all[table] = {row[key]: dict(row) for row in self.session.execute(select(model)).mappings()}
        return self._all[table]

    def all_entries(self) -> list[dict[str, Any]]:
        """The account's entries of the library (owner and work are their key)."""
        model: Table = Base.metadata.tables["library_entries"]
        return [dict(row) for row in self.session.execute(select(model).where(model.c.owner_id == self.owner_id)).mappings()]

    def links(self, table: str) -> set[tuple[Any, ...]]:
        """The rows of a link table, as tuples of its columns but the owner."""
        model: Table = Base.metadata.tables[table]
        columns = [c for c in model.c if c.name != "owner_id"]
        return {tuple(row) for row in self.session.execute(select(*columns))}

    def to(self, table: str, source_id: Any) -> int | None:
        """The id of the row of ours an old row became, or None."""
        became = self.became[table].get(source_id) if source_id is not None else None
        return became.id if became is not None else None

    def row(self, table: str, source_id: int) -> tuple[str, dict[str, Any]] | None:
        """(table, row) of ours an old row became, when it became a row with an id that is here."""
        became = self.became[table].get(source_id)
        if became is None or became.id is None or not became.table:
            return None
        found = self.all(became.table).get(became.id)
        return (became.table, found) if found is not None else None

    # ─── comparing ───────────────────────────────────────────────────────────

    def compare(
        self,
        table: str,
        column: str,
        rule: str,
        check: Callable[[dict[str, Any]], tuple[Any, Any] | None],
        *,
        same: Callable[[Any, Any], bool] | None = None,
    ) -> None:
        """
        Compare a column row by row: check gives (what there, what here) for
        a row whose column holds anything, or None for a row it does not
        apply to (counted as the same: another rule says where it went).
        """
        result = self.columns.setdefault((table, column), Column(table, column, rule=rule))
        for source_id, old in sorted(self.old(table).items()):
            if not _filled(old.get(column)):
                continue
            result.filled += 1
            pair = check(old)
            if pair is None:
                result.same += 1
                continue
            there, here = pair
            if (same or (lambda a, b: a == b))(there, here):
                result.same += 1
            elif len(result.differing) < self.examples:
                result.differing.append(f"{source_id}: there {there!r}, here {here!r}")

    def not_carried(self, table: str, column: str, why: str) -> None:
        """A column no table of ours holds."""
        filled = sum(1 for old in self.old(table).values() if _filled(old.get(column)))
        self.columns[table, column] = Column(table, column, filled=filled, rule=why, carried=False)

    def field(self, table: str, column: str, ours: str, convert: Callable[[Any], Any] = _text, **kw: Any) -> None:
        """A column that is a column of the row of ours, the same in every table it went to."""

        # a time or a date here is already what the old one is converted to
        here_as = convert if convert not in (_when, _checked) else (lambda value: value)

        def check(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self.row(table, old["id"])
            return convert(old[column]), (here_as(found[1].get(ours)) if found else "not here")

        self.compare(table, column, f"{ours} of the row it became", check, **kw)

    def points(self, table: str, column: str, ours: str, to_table: str) -> None:
        """A column that points at another old row: ours points at what that row became."""

        def check(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self.row(table, old["id"])
            return self.to(to_table, old[column]), (found[1].get(ours) if found else "not here")

        self.compare(table, column, f"{ours}: the row of ours {to_table} {column} became", check)

    # ─── the whole database ──────────────────────────────────────────────────

    def run(self) -> list[Column]:
        """Every column of every old table, compared or said not carried; then those no rule covered."""
        self._lists()
        self._people()
        self._organizations()
        self._images()
        self._places()
        self._works()
        self._work_rows()
        self._views()
        self._smaller()
        covered = {table for table, _column in self.columns}
        for table in self.source.tables():
            for source_id, old in self.old(table).items():
                del source_id
                for column, value in old.items():
                    if column == "id":
                        continue
                    if _filled(value) and (table, column) not in self.columns:
                        filled = sum(1 for o in self.old(table).values() if _filled(o.get(column)))
                        self.columns[table, column] = Column(table, column, filled=filled, rule="NO RULE", carried=False)
        del covered
        return [self.columns[key] for key in sorted(self.columns)]

    def _lists(self) -> None:
        """The reference lists: each row a row of a shared list of ours, column for column."""
        for table, pairs in (
            ("TbAuthorization", (("name", "name"), ("description", "description"))),
            ("TbMedia", (("name", "name"), ("description", "description"))),
            ("TbGenre", (("slug", "slug"), ("name", "name"), ("remark", "remark"))),
            ("TbExternalType", (("name", "name"), ("idname", "label"), ("template", "template"), ("remark", "remark"))),
            ("TbWkWorkContribType", (("slug", "slug"), ("name", "name"), ("description", "description"))),
            ("TbWkWorkType", (("name", "name"), ("remark", "remark"))),
        ):
            for column, ours in pairs:
                self.field(table, column, ours)
        for column, ours in legacy.WORK_KIND_FLAGS:
            self.field("TbWkWorkType", column, ours, bool)
        # a language: its code is the two-letter one where it has one (else the three-letter one), with both three-letter codes
        languages = self.all("languages")

        def language(old: dict[str, Any]) -> dict[str, Any]:
            return languages.get(self.became["TbLanguage"][old["id"]].key, {})

        self.compare(
            "TbLanguage",
            "iso_639_1_code",
            "the code of the language it became",
            lambda old: (old["iso_639_1_code"], language(old).get("code")),
        )
        self.compare(
            "TbLanguage", "iso_639_2B_code", "iso_639_2b", lambda old: (old["iso_639_2B_code"], language(old).get("iso_639_2b"))
        )
        self.compare(
            "TbLanguage", "iso_639_2T_code", "iso_639_2t", lambda old: (old["iso_639_2T_code"], language(old).get("iso_639_2t"))
        )
        self.compare(
            "TbLanguage",
            "name",
            "name, or its ISO name",
            lambda old: (
                old["name"],
                old["name"]
                if old["name"] in (language(old).get("name"), language(old).get("iso_name"))
                else language(old).get("name"),
            ),
        )
        self.compare(
            "TbRating",
            "value",
            "the rating it is (rating N)",
            lambda old: (f"rating {old['value']}", self.became["TbRating"][old["id"]].key),
        )
        self.compare(
            "TbRating", "name", "the rating it is (its name is its value)", lambda old: (str(old["name"]), str(old["value"]))
        )

    def _people(self) -> None:
        honorifics = {i: row["name"] or "" for i, row in self.old("TbIdHonorific").items()}
        self.field("TbIdHonorific", "name", "name")
        self.field("TbIdHonorific", "description", "description")
        for column, ours in (("firstname", "first_name"), ("surname", "surname")):
            self.field("TbIdPerson", column, ours, _name)

        def middle(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self.row("TbIdPerson", old["id"])
            if found is None:
                return old["othername"], "not here"
            person = found[1]
            whole = " ".join(part for part in (old["firstname"], old["othername"], old["surname"]) if part)
            said = _name(old["othername"]) == _name(person["middle_name"]) or _holds(person["description"], whole)
            return old["othername"], old["othername"] if said else person["middle_name"]

        self.compare("TbIdPerson", "othername", "middle_name (or the old name in the description)", middle)

        def remark(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self.row("TbIdPerson", old["id"])
            here = found[1]["description"] if found else "not here"
            return old["remark"], old["remark"] if _holds(here, old["remark"]) else here

        self.compare("TbIdPerson", "remark", "description (says it)", remark)
        self.field("TbIdPerson", "ordinal", "ordinal", lambda v: v)

        def honorific(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self.row("TbIdPerson", old["id"])
            return honorifics.get(old["honorificId"], ""), (found[1]["honorific"] if found else "not here")

        self.compare("TbIdPerson", "honorificId", "honorific", honorific)
        # ids on other sites
        self.field("TbIdPersonExternal", "externalCode", "code")
        self.points("TbIdPersonExternal", "externalId", "kind_id", "TbExternalType")
        self.points("TbIdPersonExternal", "personId", "person_id", "TbIdPerson")
        self.field("TbIdPersonExternal", "checkedDate", "checked_at", _checked)
        # the group of friends: the relation "Friend of", and each member a friend of the account's person
        self.compare(
            "TbIdGrp",
            "name",
            "the relation it became (friends: Friend of)",
            lambda old: (
                "Friend of" if old["name"] == "friends" else old["name"],
                (self.row("TbIdGrp", old["id"]) or ("", {}))[1].get("name"),
            ),
        )
        me = next(i for i, p in self.all("people").items() if p["is_self"] and p["owner_id"] == self.owner_id)

        def member(old: dict[str, Any]) -> tuple[Any, Any]:
            person = self.to("TbIdPerson", old["personId"])
            found = self.row("TbIdGrpPerson", old["id"])
            if found is None:
                return person, "not here"
            table, row = found
            return person, (
                row["id"] if table == "people" else row["person_id"] if row["other_id"] == me else "not a friend of me"
            )

        self.compare("TbIdGrpPerson", "personId", "a friend of the account's person", member)

        def group(old: dict[str, Any]) -> tuple[Any, Any] | None:
            found = self.row("TbIdGrpPerson", old["id"])
            if found is not None and found[0] == "people":
                return None
            return self.to("TbIdGrp", old["groupId"]), (found[1]["relation_type_id"] if found else "not here")

        self.compare("TbIdGrpPerson", "groupId", "relation_type_id", group)

    def _organizations(self) -> None:
        """
        An old organization: in the organization of ours it became, its
        values where ours says them, or (where ours says otherwise) in its
        details; one that became a certification, in the certification's remark.
        """

        def held(old: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str] | None:
            """(ours, its details, the text that may say an old value) of the row an old organization became."""
            found = self.row("TbOrganization", old["id"])
            if found is None:
                return None
            if found[0] == "certifications":
                return {}, {}, found[1]["remark"]
            # what this old organization said, by its id, beside what ours has
            details = found[1]["details"]
            return found[1], {**details, **details.get(legacy.OLD_ROWS, {}).get(str(old["id"]), {})}, ""

        def check(column: str, mine: Callable[[dict[str, Any], dict[str, Any]], Any]) -> Callable[..., Any]:
            def compare(old: dict[str, Any]) -> tuple[Any, Any]:
                found = held(old)
                there = str(old[column])
                if found is None:
                    return there, "not here"
                ours, details, remark = found
                if remark:
                    return there, there if _holds(remark, there) else remark
                said = [str(value) for value in mine(ours, details) if value is not None]
                return there, there if any(_name(value) == _name(there) for value in said) else said

            return compare

        self.compare(
            "TbOrganization", "name", "name, or details.old_name", check("name", lambda o, d: (o["name"], d.get("old_name")))
        )
        self.compare(
            "TbOrganization", "slug", "details.slug or old_slug", check("slug", lambda _o, d: (d.get("slug"), d.get("old_slug")))
        )
        self.compare(
            "TbOrganization", "url", "website or details.old_url", check("url", lambda o, d: (d.get("old_url"), o["website"]))
        )
        self.compare(
            "TbOrganization",
            "fromDate",
            "details.from_date or old_from_date",
            check("fromDate", lambda _o, d: (d.get("from_date"), d.get("old_from_date"))),
        )

        def remark(old: dict[str, Any]) -> tuple[Any, Any]:
            found = held(old)
            here = (found[0].get("remark") or found[2]) if found else "not here"
            return old["remark"], old["remark"] if _holds(here, old["remark"]) else here

        self.compare("TbOrganization", "remark", "remark (says it)", remark)
        for column, name in legacy.ORGANIZATION_FLAGS:

            def flag(old: dict[str, Any], column: str = column, name: str = name) -> tuple[Any, Any]:
                found = held(old)
                if found is None:
                    return bool(old[column]), "not here"
                _ours, details, said = found
                functions = details.get("functions") if not said else [n for _f, n in legacy.ORGANIZATION_FLAGS if n in said]
                return bool(old[column]), (name in functions) if functions is not None else "no functions"

            self.compare("TbOrganization", column, f"details.functions says {name}", flag)

        def logo(old: dict[str, Any]) -> tuple[Any, Any]:
            found = held(old)
            if found is None:
                return old["imageId"], "not here"
            _ours, details, said = found
            if said:
                return old["imageId"], old["imageId"] if f"image {old['imageId']}" in said else said
            return old["imageId"], (details.get("old_logo") or {}).get("id")

        self.compare("TbOrganization", "imageId", "details.old_logo.id", logo)
        self._logos = held

    def _images(self) -> None:
        """An old image: each of its three copies an image of ours of the same bytes; its name and short name are its organization's."""
        images = {
            row["filename"].rsplit(".", 1)[0]: row for row in self.all("images").values() if row["filename"].startswith("mysql-")
        }
        for column in ("smallData", "largeData", "origData"):

            def check(old: dict[str, Any], column: str = column) -> tuple[Any, Any]:
                value = old[column]
                there = hashlib.sha256(value).hexdigest() if isinstance(value, bytes) else (value or {}).get("sha256")
                here = images.get(f"mysql-TbImage-{old['id']}-{column}")
                return there, (here["sha256"] if here else "no image")

            self.compare("TbImage", column, "the image of these bytes (sha256)", check)
            mime = column.replace("Data", "Mime")

            def kind(old: dict[str, Any], column: str = column, mime: str = mime) -> tuple[Any, Any]:
                here = images.get(f"mysql-TbImage-{old['id']}-{column}")
                return old[mime], (here["content_type"] if here else "no image")

            self.compare("TbImage", mime, f"content_type of the image of {column}", kind)
        using: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
        for organization in self.old("TbOrganization").values():
            using[organization["imageId"]].append(organization)
        for column in ("name", "slug"):

            def said(old: dict[str, Any], column: str = column) -> tuple[Any, Any]:
                # the old organizations whose logo it was keep it in details.old_logo (a certification: its remark)
                held = [self._logos(organization) for organization in using.get(old["id"], [])]
                values = [h[2] or (h[1].get("old_logo") or {}).get(column) for h in held if h is not None]
                ok = any(v is not None and (_name(v) == _name(old[column]) or _holds(v, old[column])) for v in values)
                return old[column], old[column] if ok else values

            self.compare("TbImage", column, f"details.old_logo.{column} of the organizations it was the logo of", said)
        self.field("TbImage", "origUrl", "filename")

    def _places(self) -> None:
        for table, flags in (("TbLocation", legacy.LOCATION_FLAGS), ("TbDevice", legacy.DEVICE_FLAGS)):
            by_hand = legacy.LOCATIONS_BY_HAND if table == "TbLocation" else {}
            self.compare(
                table,
                "name",
                "name (or the one the hand says it is)",
                lambda old, table=table, by_hand=by_hand: (
                    _name(by_hand.get(old["id"], old["name"])),
                    _name((self.row(table, old["id"]) or ("", {"name": "not here"}))[1]["name"]),
                ),
            )
            self.field(table, "slug", "slug")
            column = "remark" if table == "TbLocation" else "description"
            self.compare(
                table,
                column,
                "description (says it)",
                lambda old, table=table, column=column: (
                    old[column],
                    old[column]
                    if _holds((self.row(table, old["id"]) or ("", {"description": ""}))[1]["description"], old[column])
                    else (self.row(table, old["id"]) or ("", {"description": "not here"}))[1]["description"],
                ),
            )
            for ours, theirs in flags.items():
                self.field(table, theirs, ours, bool)

    # ─── works ───────────────────────────────────────────────────────────────

    def _work(self, old: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        return self.row("TbWkWork", old["id"])

    def _works(self) -> None:
        """A work: what it became is a film, a clip, a course, a version of an audio book, a work of the library or a talk."""
        versions, books = self.all("audio_book_versions"), self.all("audio_books")

        titles: dict[int, list[str]] = collections.defaultdict(list)
        for title in self.all("film_titles").values():
            titles[title["film_id"]].append(title["title"])
        notes = {row["work_id"]: row["notes"] for row in self.all_entries()}

        def name(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            if found is None:
                return old["name"], "not here"
            table, row = found
            if table == "audio_book_versions":
                book = books[row["book_id"]]
                said = [f"{book['name']}: {book['subtitle']}" if book["subtitle"] else book["name"], row["title"]]
            elif table == "library_works":
                said = [row["title"]]
                if _holds(notes.get(row["id"], ""), old["name"]):
                    return old["name"], old["name"]
            elif table == "films":
                said = [row["name"], *titles.get(row["id"], [])]
            else:
                said = [row["name"]]
                if _holds(row.get("remark") or "", old["name"]):
                    return old["name"], old["name"]
            return old["name"], old["name"] if any(_name(v) == _name(old["name"]) for v in said) else said

        self.compare("TbWkWork", "name", "name, other titles, the version's title, or the remark or notes", name)

        def length(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            if found is None:
                return old["length"], "not here"
            table, row = found
            # in seconds, to the hundredth, as the old database kept it
            return float(old["length"]), row.get("seconds", f"no seconds in {table}")

        self.compare("TbWkWork", "length", "seconds", length)

        def of(column: str, ours: str) -> Callable[[dict[str, Any]], tuple[Any, Any]]:
            def check(old: dict[str, Any]) -> tuple[Any, Any]:
                found = self._work(old)
                return old[column], (found[1].get(ours, f"no {ours} in {found[0]}") if found else "not here")

            return check

        self.compare("TbWkWork", "size", "size", of("size", "size"))
        self.compare("TbWkWork", "chapters", "parts", of("chapters", "parts"))
        languages = {i: self.became["TbLanguage"][i].key for i in self.old("TbLanguage")}

        def language(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            if found is None:
                return languages.get(old["languageId"]), "not here"
            ours = "original_language" if found[0] == "library_works" else "language"
            return languages.get(old["languageId"]), found[1].get(ours, f"no language in {found[0]}")

        self.compare("TbWkWork", "languageId", "language (a book: original_language)", language)
        tables = {
            "video movie": {"films"},
            "video clip": {"youtube_videos", "talks"},
            "audio course": {"audio_courses"},
            "video course": {"audio_courses"},
            "audio book": {"audio_book_versions"},
            "text book": {"library_works"},
            "text article": {"library_works"},
            "audio lecture": {"talks"},
            "audio show": {"talks"},
            "audio essay": {"talks"},
        }

        def kind(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            name = self.type_of_work(old["id"])
            return name, (name if found and found[0] in tables.get(name, set()) else found[0] if found else "not here")

        self.compare("TbWkWork", "typeId", "the table of its kind", kind)
        tickets: collections.Counter[int] = collections.Counter()
        for watch in self.all("film_watches").values():
            if watch["owner_id"] == self.owner_id and watch["tickets"]:
                tickets[watch["film_id"]] += watch["tickets"]

        def ticket(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            return old["tickets"], (tickets.get(found[1]["id"]) if found and found[0] == "films" else "not a film")

        self.compare("TbWkWork", "tickets", "tickets of the film's watches", ticket)
        listens: dict[int, list[int]] = collections.defaultdict(list)
        for source_id, old in self.old("TbWkWorkView").items():
            found = self.row("TbWkWorkView", source_id)
            if found is not None and found[0] == "audio_book_listens":
                listens[old["workId"]].append(found[1]["tag_group_id"])

        def tagged(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            want = self.to("TbTgTagGrp", old["tagGrpId"])
            if found is None:
                return want, "not here"
            if found[0] == "audio_book_versions":
                # an audio book's listens are in it
                groups = set(listens.get(old["id"], []))
                return want, groups.pop() if len(groups) == 1 else sorted(groups, key=str)
            return want, found[1].get("tag_group_id", f"no tag group in {found[0]}")

        self.compare("TbWkWork", "tagGrpId", "tag_group_id (an audio book: of its listens)", tagged)
        for column, ours in (
            ("nameCheckedDate", "name_checked_utcz"),
            ("updatedAliasesDate", "titles_checked_utcz"),
            ("updatedLengthDate", "length_checked_utcz"),
            ("updatedSizeDate", "size_checked_utcz"),
        ):

            def refreshed(old: dict[str, Any], column: str = column, ours: str = ours) -> tuple[Any, Any]:
                found = self._work(old)
                return _when(old[column]), (found[1].get(ours, f"no {ours} in {found[0]}") if found else "not here")

            self.compare("TbWkWork", column, ours, refreshed)
        del versions

    def _work_rows(self) -> None:
        """The rows that belong to a work: other titles, how it is known, files, credits, ids."""
        self.field("TbWkWorkAlias", "name", "title")
        self.points("TbWkWorkAlias", "workId", "film_id", "TbWkWork")
        self.points("TbWkWorkAuthorization", "authorizationId", "kind_id", "TbAuthorization")
        self.points("TbWkWorkAuthorization", "workId", "film_id", "TbWkWork")
        self.field("TbWkWorkChapter", "ordinal", "position", lambda v: v)
        self.field("TbWkWorkChapter", "name", "path")
        owner_column = {"audio_courses": "audio_course_id", "audio_book_versions": "audio_book_version_id", "talks": "talk_id"}

        def chapter_of(old: dict[str, Any]) -> tuple[Any, Any]:
            work = self.row("TbWkWork", old["workId"])
            found = self.row("TbWkWorkChapter", old["id"])
            if work is None or found is None:
                return old["workId"], "not here"
            return work[1]["id"], found[1].get(owner_column.get(work[0], "?"))

        self.compare("TbWkWorkChapter", "workId", "the course, version or talk of the work", chapter_of)
        self._credits()
        self._work_ids()

    def _credits(self) -> None:
        lecturers = self.links("audio_course_lecturers")
        authors = {(work, person) for work, person in self.links("library_entry_authors")}
        credit_of = {
            "films": "film_id",
            "audio_courses": "audio_course_id",
            "audio_book_versions": "audio_book_version_id",
            "talks": "talk_id",
            "library_works": "library_work_id",
        }

        def target(old: dict[str, Any]) -> tuple[str, Any]:
            became = self.became["TbWkWorkContrib"].get(old["id"])
            return (became.table, became) if became else ("", None)

        def work(old: dict[str, Any]) -> tuple[Any, Any]:
            table, became = target(old)
            ours = self.row("TbWkWork", old["workId"])
            if ours is None or became is None:
                return old["workId"], "not here"
            if table == "credits":
                credit = self.all("credits")[became.id]
                if ours[0] == "audio_book_versions":
                    book = self.all("audio_book_versions")[ours[1]["id"]]["book_id"]
                    return ours[1]["id"], credit["audio_book_version_id"] or (
                        ours[1]["id"] if credit["audio_book_id"] == book else credit["audio_book_id"]
                    )
                return ours[1]["id"], credit.get(credit_of.get(ours[0], "?"))
            return ours[1]["id"], became.id

        self.compare("TbWkWorkContrib", "workId", "the work of the credit (or of the lecturer, author)", work)

        def person(old: dict[str, Any]) -> tuple[Any, Any]:
            table, became = target(old)
            want = self.to("TbIdPerson", old["personId"])
            if became is None:
                return want, "not here"
            if table == "credits":
                return want, self.all("credits")[became.id]["person_id"]
            pair = (became.id, int(became.key.split()[1]))
            there = lecturers if table == "audio_course_lecturers" else authors
            return want, pair[1] if pair in there else "not linked"

        self.compare("TbWkWorkContrib", "personId", "person_id", person)

        def organization(old: dict[str, Any]) -> tuple[Any, Any]:
            table, became = target(old)
            want = self.to("TbOrganization", old["organizationId"])
            if table == "credits" and became is not None:
                return want, self.all("credits")[became.id]["organization_id"]
            return want, f"in {table or 'nothing'}"

        self.compare("TbWkWorkContrib", "organizationId", "organization_id", organization)

        def role(old: dict[str, Any]) -> tuple[Any, Any]:
            table, became = target(old)
            want = self.to("TbWkWorkContribType", old["typeId"])
            if became is None:
                return want, "not here"
            if table == "credits":
                return want, self.all("credits")[became.id]["role_id"]
            # a lecturer of a course and an author of a book are in their own tables, which are that role
            name = self.old("TbWkWorkContribType")[old["typeId"]]["name"]
            return name, {"audio_course_lecturers": "Lecturer", "library_entry_authors": "Author"}[table]

        self.compare("TbWkWorkContrib", "typeId", "role_id (a lecturer, an author: their table)", role)

        def checked(old: dict[str, Any]) -> tuple[Any, Any]:
            table, became = target(old)
            if table == "credits" and became is not None:
                return _checked(old["checkedDate"]), self.all("credits")[became.id]["checked_at"]
            return _checked(old["checkedDate"]), f"no checked date in {table or 'nothing'}"

        self.compare("TbWkWorkContrib", "checkedDate", "checked_at", checked)

    def _work_ids(self) -> None:
        def imdb(code: str) -> str:
            return f"tt{code}"

        columns: dict[str, Callable[[str], Any]] = {
            "imdb_id": imdb,
            "youtube_id": str,
            "great_courses_id": int,
            "goodreads_id": str,
            "asin": str,
            "url": str,
            "simania_id": str,
            "isbn": str,
        }

        def code(old: dict[str, Any]) -> tuple[Any, Any]:
            became = self.became["TbWkWorkExternal"].get(old["id"])
            value = old["externalCode"].strip()
            if became is None or became.id is None:
                return value, "not here"
            if became.table == "external_ids":
                return value, self.all("external_ids")[became.id]["code"]
            here = self.all(became.table).get(became.id, {}).get(became.key)
            if here is None:
                return value, "not here"
            if became.key == "simania_id" and SIMANIA in value:
                return value, value if value.endswith(f"={here}") else here
            if became.key == "url" and SIMANIA in value:
                return value, value if str(here) and value.endswith(f"={here}") else here
            return columns.get(became.key, str)(value) if became.key != "isbn" else value.replace(
                "-", ""
            ), here if became.key != "isbn" else str(here).replace("-", "")

        self.compare(
            "TbWkWorkExternal",
            "externalCode",
            "code (or the column of the work it is)",
            code,
            same=lambda a, b: str(a).casefold() == str(b).casefold(),
        )

        def kind(old: dict[str, Any]) -> tuple[Any, Any]:
            became = self.became["TbWkWorkExternal"].get(old["id"])
            want = self.to("TbExternalType", old["externalId"])
            if became is not None and became.table == "external_ids" and became.id is not None:
                return want, self.all("external_ids")[became.id]["kind_id"]
            name = self.old("TbExternalType")[old["externalId"]]["name"]
            return name, f"{name} ({became.key})" if became and became.key in KIND_COLUMNS.get(name, ()) else (
                became.key if became else "not here"
            )

        self.compare(
            "TbWkWorkExternal",
            "externalId",
            "kind_id (or the column of its kind)",
            kind,
            same=lambda a, b: a == b or str(b).startswith(f"{a} ("),
        )

        def work(old: dict[str, Any]) -> tuple[Any, Any]:
            became = self.became["TbWkWorkExternal"].get(old["id"])
            ours = self.row("TbWkWork", old["workId"])
            if became is None or became.id is None or ours is None:
                return old["workId"], "not here"
            if became.table == "external_ids":
                row = self.all("external_ids")[became.id]
                column = {
                    "audio_courses": "audio_course_id",
                    "library_works": "library_work_id",
                    "talks": "talk_id",
                    "audio_book_versions": "audio_book_id",
                }.get(ours[0], "?")
                want = ours[1]["book_id"] if ours[0] == "audio_book_versions" else ours[1]["id"]
                return want, row.get(column)
            if ours[0] == "audio_book_versions" and became.table == "audio_books":
                return ours[1]["book_id"], became.id
            if ours[0] == "audio_book_versions" and became.table == "audio_book_versions":
                # an Audible id is on the Audible version of the book, which may be another version of it
                return ours[1]["book_id"], self.all("audio_book_versions")[became.id]["book_id"]
            if ours[0] == "youtube_videos":
                return ours[1]["youtube_id"], self.all(became.table)[became.id]["youtube_id"]
            return ours[1]["id"], became.id

        self.compare("TbWkWorkExternal", "workId", "the work the id is of", work)

    # ─── viewings, viewers, reviews ──────────────────────────────────────────

    def _views(self) -> None:
        languages = {i: self.became["TbLanguage"][i].key for i in self.old("TbLanguage")}

        def view(old: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
            return self.row("TbWkWorkView", old["id"])

        def when(old: dict[str, Any]) -> tuple[Any, Any]:
            found = view(old)
            moment = _when(old["endViewDate"])
            if found is None:
                return moment, "not here"
            table, row = found
            if table == "library_reads":
                # the day it says, and the moment in read_utcz
                return moment, row["read_utcz"] if legacy.israel_day(moment) == row["read_on"] else row["read_on"]
            return moment, row["date_utcz"]

        self.compare("TbWkWorkView", "endViewDate", "date_utcz (a reading: read_on, its day)", when)

        def started(old: dict[str, Any]) -> tuple[Any, Any]:
            found = view(old)
            moment = _when(old["startViewDate"])
            if found is None:
                return moment, "not here"
            table, row = found
            if table == "library_reads":
                return legacy.israel_day(moment), row["started_on"]
            if table == "audio_book_listens":
                return moment, row["started_utcz"]
            return str(moment), "in the remark" if str(old["startViewDate"]) in (row.get("remark") or "") else row.get("remark")

        self.compare("TbWkWorkView", "startViewDate", "started (a film: in its remark)", started)
        for column, ours, to in (("deviceId", "device_id", "TbDevice"), ("locationId", "location_id", "TbLocation")):

            def pointed(old: dict[str, Any], column: str = column, ours: str = ours, to: str = to) -> tuple[Any, Any]:
                found = view(old)
                return self.to(to, old[column]), (found[1].get(ours, f"no {ours}") if found else "not here")

            self.compare("TbWkWorkView", column, ours, pointed)

        def language(old: dict[str, Any]) -> tuple[Any, Any]:
            found = view(old)
            return languages.get(old["langId"]), (found[1].get("language", "no language") if found else "not here")

        self.compare("TbWkWorkView", "langId", "language", language)

        def remark(old: dict[str, Any]) -> tuple[Any, Any]:
            found = view(old)
            here = (found[1].get("remark") or found[1].get("review") or "") if found else "not here"
            return _text(old["remark"]), _text(old["remark"]) if _text(old["remark"]) in _text(here) else here

        self.compare("TbWkWorkView", "remark", "remark (contains it)", remark)

        def work(old: dict[str, Any]) -> tuple[Any, Any]:
            found, ours = view(old), self.row("TbWkWork", old["workId"])
            if found is None or ours is None:
                return old["workId"], "not here"
            table, row = found
            column = {
                "film_watches": "film_id",
                "library_reads": "work_id",
                "audio_book_listens": "version_id",
            }.get(table)
            if column is not None:
                return ours[1]["id"], row[column]
            if table == "youtube_videos":
                return ours[1].get("youtube_id"), row["youtube_id"]
            # a course or a talk heard again is another row of it: the same name (and course number)
            return _same_work(ours[1]), _same_work(row)

        self.compare("TbWkWorkView", "workId", "the work it is a viewing of", work)
        self._viewers()
        self._reviews()

    def _viewers(self) -> None:
        companions = {
            "film_watches": self.links("film_watch_companions"),
            "youtube_videos": self.links("youtube_video_companions"),
        }
        me = self.to("TbIdPerson", 1)

        def viewer(old: dict[str, Any]) -> tuple[Any, Any]:
            person = self.to("TbIdPerson", old["viewerId"])
            view = self.row("TbWkWorkView", old["viewId"])
            if view is None:
                return person, "not here"
            table, row = view
            if person == me or (table == "film_watches" and old["viewId"] == 2955):
                return person, person if row["owner_id"] == self.owner_id else "another's"
            return person, person if (row["id"], person) in companions.get(table, set()) else "not a companion"

        self.compare("TbWkWorkViewPerson", "viewerId", "the user's own row, or a companion of it", viewer)
        self.compare(
            "TbWkWorkViewPerson",
            "viewId",
            "the viewing it is of",
            lambda old: (
                self.to("TbWkWorkView", old["viewId"]),
                self.to("TbWkWorkView", old["viewId"]) if self.became["TbWkWorkViewPerson"].get(old["id"]) else "not here",
            ),
        )

    def _reviews(self) -> None:
        def review(old: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
            return self.row("TbWkWorkReview", old["id"])

        self.compare(
            "TbWkWorkReview",
            "ratingId",
            "rating",
            lambda old: (old["ratingId"], (review(old) or ("", {"rating": "not here"}))[1].get("rating")),
        )
        self.compare(
            "TbWkWorkReview",
            "review",
            "review",
            lambda old: (_text(old["review"]), _text((review(old) or ("", {"review": "not here"}))[1].get("review"))),
        )

        def written(old: dict[str, Any]) -> tuple[Any, Any]:
            found = review(old)
            moment = _when(old["reviewDate"])
            if found is None:
                return moment, "not here"
            return moment, found[1].get("reviewed_utcz", f"no review date in {found[0]}")

        self.compare("TbWkWorkReview", "reviewDate", "reviewed_utcz", written)
        me = self.to("TbIdPerson", 1)
        self.compare(
            "TbWkWorkReview",
            "reviewerId",
            "the account's own (its person)",
            lambda old: (self.to("TbIdPerson", old["reviewerId"]), me if review(old) else "not here"),
        )

        def work(old: dict[str, Any]) -> tuple[Any, Any]:
            found, ours = review(old), self.row("TbWkWork", old["workId"])
            if found is None or ours is None:
                return old["workId"], "not here"
            table, row = found
            if table == "film_watches":
                return ours[1]["id"], row["film_id"]
            if table == "library_reads":
                return ours[1]["id"], row["work_id"]
            if table == "audio_books_heard":
                return ours[1]["book_id"], row["book_id"]
            if table == "youtube_videos":
                return ours[1]["youtube_id"], row["youtube_id"]
            # a course or a talk heard again is another row of it: the same name (and course number)
            return _same_work(ours[1]), _same_work(row)

        self.compare("TbWkWorkReview", "workId", "the work it is a review of", work)

    # ─── the activity log and the smaller sets ───────────────────────────────

    def _smaller(self) -> None:
        self.field("TbTdActivity", "name", "name")
        self.field("TbTdActivity", "remark", "remark")
        self.field("TbTdDone", "end", "date_utcz", _when)
        self.points("TbTdDone", "locationId", "location_id", "TbLocation")
        self.points("TbTdDone", "activityId", "activity_id", "TbTdActivity")
        me = self.to("TbIdPerson", 1)
        self.compare(
            "TbTdDone",
            "personId",
            "the account's own log",
            lambda old: (self.to("TbIdPerson", old["personId"]), me if self.row("TbTdDone", old["id"]) else "not here"),
        )
        self.compare(
            "TbTdDone",
            "remark",
            "remark",
            lambda old: (
                _text(old["remark"]),
                _text(old["remark"])
                if _text(old["remark"]) in _text((self.row("TbTdDone", old["id"]) or ("", {"remark": "not here"}))[1]["remark"])
                else "not in the remark",
            ),
        )
        for column, ours in (
            ("title", "title"),
            ("track", "track"),
            ("artist", "artist"),
            ("album", "album"),
            ("comment", "comment"),
            ("year", "year"),
            ("genre", "genre"),
            ("filename", "path"),
        ):
            self.field("TbMsHearing", column, ours)
        self.field("TbMsHearing", "date", "date_utcz", _when)
        self.field("TbBsCourses", "category", "category")
        self.field("TbBsCourses", "name", "name")
        self.field("TbClCalendar", "name", "name")
        self.field("TbBackup", "backupDate", "at_utcz", _when)
        self.field("TbGraph", "name", "name")
        self.field("TbGraph", "description", "description")
        self.field("TbGraph", "remark", "remark")
        self.field("TbGraphData", "dt", "at_utcz", _when)
        self.field("TbGraphData", "value", "value", lambda v: v)
        self.field("TbGraphData", "tag", "tag")
        self.points("TbGraphData", "graphId", "graph_id", "TbGraph")
        self.field("TbRsColor", "name", "name")
        self.field("TbRsColor", "added", "added_utcz", _when)
        for column in ("red", "green", "blue"):
            self.field("TbRsColor", column, column, lambda v: v)


SIMANIA = "simania.co.il"
# the kinds of id whose codes are a column of the work they are of
KIND_COLUMNS = {
    "imdb_title_id": ("imdb_id",),
    "youtube_video_id": ("youtube_id",),
    "ttc_course_id": ("great_courses_id",),
    "goodreads_book_id": ("goodreads_id",),
    "audible_product_id": ("asin",),
    "amazon_product_id": ("asin",),
    "url": ("url", "simania_id"),
    "ISBN_id": ("isbn",),
}
