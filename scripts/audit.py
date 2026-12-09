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

    def __init__(self, session: Session, owner_id: int, source: legacy.Source) -> None:
        super().__init__(session, owner_id, source)
        self.columns: dict[tuple[str, str], Column] = {}
        self._all: dict[str, dict[Any, dict[str, Any]]] = {}

    # ─── rows of ours ────────────────────────────────────────────────────────

    def all(self, table: str) -> dict[Any, dict[str, Any]]:
        """Every row of a table of ours, by its id (a language by its code)."""
        if table not in self._all:
            model: Table = Base.metadata.tables[table]
            key = "code" if table == "languages" else "id"
            self._all[table] = {row[key]: dict(row) for row in self.session.execute(select(model)).mappings()}
        return self._all[table]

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
            elif len(result.differing) < EXAMPLES:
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
        self.compare("TbLanguage", "name", "name", lambda old: (old["name"], language(old).get("name")))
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
        self.compare(
            "TbIdHonorific",
            "name",
            "the honorific of the people who have it",
            lambda old: (old["name"], self.became["TbIdHonorific"][old["id"]].key.removeprefix("honorific").strip()),
        )
        self.not_carried(
            "TbIdHonorific", "description", 'what each title means ("doctor", "Jesuit priest"): people keep the title alone'
        )
        for column, ours in (("firstname", "first_name"), ("surname", "surname"), ("othername", "middle_name")):
            self.field("TbIdPerson", column, ours, _name)
        self.field("TbIdPerson", "remark", "description")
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
        relations = collections.defaultdict(set)
        kinds = self.all("relation_types")
        for organization_id, kind_id in self.links("organization_relation_types"):
            relations[organization_id].add(kinds[kind_id]["name"])

        def organization(old: dict[str, Any]) -> dict[str, Any] | None:
            found = self.row("TbOrganization", old["id"])
            if found is None:
                return None
            if found[0] == "certifications":
                return self.all("organizations").get(found[1]["organization_id"])
            return found[1]

        def certification(old: dict[str, Any]) -> bool:
            found = self.row("TbOrganization", old["id"])
            return found is not None and found[0] == "certifications"

        def by(column: str, ours: Callable[[dict[str, Any]], Any], convert: Callable[[Any], Any] = _text) -> Callable[..., Any]:
            def check(old: dict[str, Any]) -> tuple[Any, Any]:
                found = organization(old)
                return convert(old[column]), (convert(ours(found)) if found else "not here")

            return check

        self.compare(
            "TbOrganization",
            "name",
            "name (a certification: its organization's)",
            by("name", lambda o: o["name"]),
            same=lambda a, b: a == b or _name(a) == _name(b),
        )
        self.compare("TbOrganization", "slug", "details.slug", by("slug", lambda o: o["details"].get("slug")))
        self.compare(
            "TbOrganization",
            "url",
            "website or details.old_url",
            by("url", lambda o: o["details"].get("old_url") or o["website"]),
        )
        self.compare(
            "TbOrganization", "remark", "remark (contains it)", by("remark", lambda o: o["remark"]), same=lambda a, b: a in b
        )
        self.compare(
            "TbOrganization", "fromDate", "details.from_date", by("fromDate", lambda o: o["details"].get("from_date"), str)
        )
        for column, name in legacy.ORGANIZATION_FLAGS:
            self.compare(
                "TbOrganization",
                column,
                f"the relation {name}",
                lambda old, column=column, name=name: (
                    bool(old[column]),
                    name in relations.get((organization(old) or {}).get("id"), set()) if organization(old) else "not here",
                ),
            )

        def logo(old: dict[str, Any]) -> tuple[Any, Any]:
            found = organization(old)
            image = self.became["TbImage"].get(old["imageId"])
            # an old logo merged into the logo its organization has here (an SVG) is that logo
            merged = image is not None and image.state == "merged" and found is not None and found.get("image_id") == image.id
            return "a logo", "a logo" if merged else ("a logo here, not merged" if found and found.get("image_id") else "no logo")

        self.compare("TbOrganization", "imageId", "the organization has a logo", logo)
        del certification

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
        organizations = {o["imageId"]: o for o in self.old("TbOrganization").values()}
        self.compare(
            "TbImage",
            "name",
            "the name of the organization it is the logo of",
            lambda old: (old["name"], (organizations.get(old["id"]) or {}).get("name")),
            same=lambda a, b: _name(a) == _name(b),
        )
        self.compare(
            "TbImage",
            "slug",
            "the short name of the organization it is the logo of",
            lambda old: (old["slug"], (organizations.get(old["id"]) or {}).get("slug")),
        )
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
            self.field(table, "remark" if table == "TbLocation" else "description", "description")
            for ours, theirs in flags.items():
                self.field(table, theirs, ours, bool)

    # ─── works ───────────────────────────────────────────────────────────────

    def _work(self, old: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        return self.row("TbWkWork", old["id"])

    def _works(self) -> None:
        """A work: what it became is a film, a clip, a course, a version of an audio book, a work of the library or a talk."""
        versions, books = self.all("audio_book_versions"), self.all("audio_books")

        def name(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            if found is None:
                return old["name"], "not here"
            table, row = found
            if table == "audio_book_versions":
                book = books[row["book_id"]]
                return old["name"], f"{book['name']}: {book['subtitle']}" if book["subtitle"] else book["name"]
            return old["name"], row.get("title" if table == "library_works" else "name")

        self.compare(
            "TbWkWork",
            "name",
            "name (a book: title; an audio book: name: subtitle)",
            name,
            same=lambda a, b: _name(a) == _name(b),
        )

        def length(old: dict[str, Any]) -> tuple[Any, Any]:
            found = self._work(old)
            if found is None:
                return old["length"], "not here"
            table, row = found
            if table == "youtube_videos":
                return float(old["length"]), row["duration"]
            if table == "library_works":
                return float(old["length"]), "no length"
            # in seconds, as the old database kept it: whole minutes here lose the seconds
            return float(old["length"]), (row["minutes"] * 60 if row["minutes"] is not None else None)

        self.compare("TbWkWork", "length", "minutes (a clip: duration, seconds)", length)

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
        self.not_carried("TbWkWork", "tagGrpId", "the empty tag group it was in (TbTgTagGrp, no tags, no name)")
        for column in ("nameCheckedDate", "updatedLengthDate", "updatedSizeDate", "updatedAliasesDate"):
            self.not_carried("TbWkWork", column, "when the old database last refreshed the work from IMDb or its files")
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
                return legacy.israel_day(moment), row["read_on"]
            if table == "audio_book_listens":
                return moment, row["date_utcz"]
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
