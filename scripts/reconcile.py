"""
Whether what the old MySQL database became here is here, and says what it
said there (plan.md, stage 15). Three parts, each from the old rows (the
MySQL database, or the rows as they landed here, which are the same) and
from what each of them became (legacy_rows):

- found: every row that became or was merged into a row of ours points at
  a row that is here (by its id, a key of a link table, a language's code,
  a person's honorific);
- totals: what the plan asks to agree, each counted there and here: works
  and viewings per type, the sum of the ratings and the reviews, credits
  per role, ids per site, viewings per viewer, activity entries per
  activity;
- spot checks: works picked at random, field by field.

It only reads.
"""

import collections
import dataclasses
import random
from typing import TYPE_CHECKING, Any

from sqlalchemy import Table, func, select, tuple_

import legacy
from myworld.models import LEGACY_KEPT, LEGACY_LANDED, Base, LegacyRow

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from sqlalchemy.orm import Session

# at most this many values in one IN (...)
CHUNK = 1000
# the spot checks: how many works of each kind, by the table they became
SPOTS = (("films", 10, "films"), ("audio_courses", 5, "courses"), ("library_works", 5, "books"))


@dataclasses.dataclass(frozen=True)
class Became:
    """What became of one old row: its state, and the row of ours it is (table, id, key)."""

    state: str
    table: str
    id: int | None
    key: str


@dataclasses.dataclass
class Line:
    """One thing counted there and here, and whether they agree; note says more."""

    what: str
    old: int
    here: int
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.old == self.here


@dataclasses.dataclass
class Spot:
    """One field of a work picked at random, there and here, and whether here says what there said."""

    work: str
    field: str
    old: str
    here: str
    ok: bool


class Reconciler:
    """The old rows and what they became, for one account, and the rows of ours they point at."""

    def __init__(self, session: Session, owner_id: int, source: legacy.Source) -> None:
        self.session, self.owner_id, self.source = session, owner_id, source
        self.became: dict[str, dict[int, Became]] = collections.defaultdict(dict)
        for row in session.execute(
            select(
                LegacyRow.source_table,
                LegacyRow.source_id,
                LegacyRow.state,
                LegacyRow.target_table,
                LegacyRow.target_id,
                LegacyRow.target_key,
            ).where(LegacyRow.owner_id == owner_id)
        ):
            self.became[row[0]][row[1]] = Became(row[2], row[3], row[4], row[5])
        self._old: dict[str, dict[int, dict[str, Any]]] = {}
        self._rows: dict[str, dict[Any, dict[str, Any]]] = {}

    # ─── the two sides ───────────────────────────────────────────────────────

    def old(self, table: str) -> dict[int, dict[str, Any]]:
        """The rows of an old table, by their id."""
        if table not in self._old:
            self._old[table] = {row["id"]: row for row in self.source.rows(table)} if table in self.source.tables() else {}
        return self._old[table]

    def ours(self, table: str, ids: Iterable[Any]) -> dict[Any, dict[str, Any]]:
        """Rows of a table of ours, by their id (or a language by its code), as many of ids as are there."""
        found = self._rows.setdefault(table, {})
        wanted = [i for i in set(ids) if i not in found]
        model: Table = Base.metadata.tables[table]
        key = model.c.code if table == "languages" else model.c.id
        for start in range(0, len(wanted), CHUNK):
            for row in self.session.execute(select(model).where(key.in_(wanted[start : start + CHUNK]))).mappings():
                found[row[key.name]] = dict(row)
        return {i: found[i] for i in set(ids) if i in found}

    def target(self, table: str, source_id: int) -> dict[str, Any] | None:
        """The row of ours an old row became or was merged into, when it has an id and is here."""
        became = self.became[table].get(source_id)
        if became is None or became.id is None or not became.table:
            return None
        return self.ours(became.table, [became.id]).get(became.id)

    # ─── found ───────────────────────────────────────────────────────────────

    def found(self) -> list[Line]:
        """For each old table: how many of its rows point at a row of ours, and how many of those are here."""
        lines = []
        for table in sorted(self.became):
            rows = self.became[table]
            pointing = {i: b for i, b in rows.items() if b.state not in (LEGACY_LANDED, LEGACY_KEPT) and b.table}
            here = self._here(pointing)
            lost = sorted(set(pointing) - here)
            note = f"not here: {', '.join(map(str, lost[:5]))}" if lost else ""
            lines.append(Line(table, len(pointing), len(here), note))
        return lines

    def _here(self, pointing: dict[int, Became]) -> set[int]:
        """Which of the old rows that point at a row of ours point at one that is here."""
        here: set[int] = set()
        by_table: dict[str, dict[int, Became]] = collections.defaultdict(dict)
        for source_id, became in pointing.items():
            by_table[became.table][source_id] = became
        for table, rows in by_table.items():
            model: Table = Base.metadata.tables[table]
            if table == "languages":
                codes = set(self.ours(table, [b.key for b in rows.values()]))
                here |= {i for i, b in rows.items() if b.key in codes}
            elif table == "people" and all(b.key.startswith("honorific") for b in rows.values()):
                # a title is kept on the people who have it ("Dr."); the one that is none, and one no old person had, on none
                titles = set(self.session.scalars(select(model.c.honorific).distinct()))
                used = {person["honorificId"] for person in self.old("TbIdPerson").values()}
                here |= {i for i, b in rows.items() if b.key.removeprefix("honorific").strip() in titles | {""} or i not in used}
            elif "id" in model.c:
                ids = set(self.ours(table, [b.id for b in rows.values() if b.id is not None]))
                here |= {i for i, b in rows.items() if b.id in ids}
            else:
                # a link table: the row it links (its first column) and the person, "person 12"
                pairs = {(b.id, int(b.key.split()[1])) for b in rows.values() if b.key.startswith("person ")}
                first = next(column for column in model.c if column.name != "owner_id")
                there: set[tuple[int, int]] = set()
                listed = list(pairs)
                for start in range(0, len(listed), CHUNK):
                    there |= {
                        (int(a), int(p))
                        for a, p in self.session.execute(
                            select(first, model.c.person_id).where(
                                tuple_(first, model.c.person_id).in_(listed[start : start + CHUNK])
                            )
                        )
                    }
                here |= {i for i, b in rows.items() if b.key.startswith("person ") and (b.id, int(b.key.split()[1])) in there}
        return here

    # ─── totals ──────────────────────────────────────────────────────────────

    def type_of_work(self, work: int) -> str:
        """The name of the kind of an old work ("video movie")."""
        kinds = {i: str(row["name"]) for i, row in self.old("TbWkWorkType").items()}
        return kinds.get(self.old("TbWkWork")[work]["typeId"], "no kind")

    def _counted(self, what: str, table: str, kind: Callable[[dict[str, Any]], str], *, distinct: bool = False) -> list[Line]:
        """Old rows counted by kind there, and here those whose row of ours is here (distinct: and how many rows they are)."""
        old: collections.Counter[str] = collections.Counter()
        here: collections.Counter[str] = collections.Counter()
        rows: dict[str, set[tuple[str, int | None]]] = collections.defaultdict(set)
        tables: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
        found = self._here(self.became[table])
        for source_id, row in self.old(table).items():
            name = kind(row)
            old[name] += 1
            if source_id in found:
                here[name] += 1
                became = self.became[table][source_id]
                rows[name].add((became.table, became.id if not became.key.startswith("person ") else hash(became.key)))
                tables[name][became.table] += 1
        lines = []
        for name in sorted(old):
            into = ", ".join(f"{table} {n:,}" for table, n in tables[name].most_common())
            note = f"as {len(rows[name]):,} rows: {into}" if distinct else into
            lines.append(Line(f"{what}: {name}", old[name], here[name], note))
        return lines

    def works(self) -> list[Line]:
        return self._counted("works", "TbWkWork", lambda w: self.type_of_work(w["id"]))

    def viewings(self) -> list[Line]:
        return self._counted("viewings", "TbWkWorkView", lambda v: self.type_of_work(v["workId"]), distinct=True)

    def credits(self) -> list[Line]:
        roles = {i: str(row["name"]) for i, row in self.old("TbWkWorkContribType").items()}
        lines = self._counted("credits", "TbWkWorkContrib", lambda c: roles.get(c["typeId"], "no role"))
        # a credit here is in the role its old one was in
        role_of = {i: b.id for i, b in self.became["TbWkWorkContribType"].items()}
        wrong = 0
        for source_id, old in self.old("TbWkWorkContrib").items():
            became = self.became["TbWkWorkContrib"].get(source_id)
            if became is not None and became.table == "credits":
                row = self.target("TbWkWorkContrib", source_id)
                wrong += row is None or row["role_id"] != role_of.get(old["typeId"])
        credited = sum(1 for b in self.became["TbWkWorkContrib"].values() if b.table == "credits")
        lines.append(Line("credits in the role they had", credited, credited - wrong))
        return lines

    def viewers(self) -> list[Line]:
        people = self.old("TbIdPerson")

        def who(row: dict[str, Any]) -> str:
            person = people.get(row["viewerId"], {})
            return (
                " ".join(part for part in (person.get("firstname"), person.get("surname")) if part) or f"person {row['viewerId']}"
            )

        return self._counted("viewings by", "TbWkWorkViewPerson", who)

    def reviews(self) -> list[Line]:
        """Per kind of work: the sum of the ratings and the reviews written, there and on the rows they are here."""
        sums: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0, 0, 0])
        for source_id, old in self.old("TbWkWorkReview").items():
            name = self.type_of_work(old["workId"])
            row = self.target("TbWkWorkReview", source_id) or {}
            sums[name][0] += old["ratingId"] or 0
            sums[name][1] += row.get("rating") or 0
            written = (old["review"] or "").strip()
            sums[name][2] += bool(written)
            sums[name][3] += bool(written) and (row.get("review") or "").strip() == written
        lines = []
        for name in sorted(sums):
            old_sum, here_sum, written, same = sums[name]
            lines.append(Line(f"sum of ratings: {name}", old_sum, here_sum))
            lines.append(Line(f"reviews written: {name}", written, same, "here word for word"))
        return lines

    def ids(self) -> list[Line]:
        """Per site: the old ids of works and people, and those here as they were (a row of external_ids, or the column of the row they were merged into)."""
        kinds = {i: row["name"] for i, row in self.old("TbExternalType").items()}
        kind_of = {i: b.id for i, b in self.became["TbExternalType"].items()}
        old: collections.Counter[str] = collections.Counter()
        here: collections.Counter[str] = collections.Counter()
        for table, kind_column in (("TbWkWorkExternal", "externalId"), ("TbIdPersonExternal", "externalId")):
            for source_id, row in self.old(table).items():
                name = kinds.get(row[kind_column], "no kind")
                old[name] += 1
                code = str(row["externalCode"]).strip()
                became = self.became[table].get(source_id)
                ours = self.target(table, source_id)
                if became is None or ours is None:
                    continue
                if became.table == "external_ids":
                    here[name] += ours["kind_id"] == kind_of.get(row[kind_column]) and ours["code"] == code
                else:
                    here[name] += _same_id(ours.get(became.key), code)
        return [Line(f"ids: {name}", old[name], here[name]) for name in sorted(old)]

    def activities(self) -> list[Line]:
        names = {i: row["name"] for i, row in self.old("TbTdActivity").items()}
        old = collections.Counter(names.get(row["activityId"], "no activity") for row in self.old("TbTdDone").values())
        log = Base.metadata.tables["activity_log"]
        activity = Base.metadata.tables["activities"]
        here = collections.Counter(
            dict(
                self.session.execute(
                    select(activity.c.name, func.count())
                    .select_from(log.join(activity, log.c.activity_id == activity.c.id))
                    .where(log.c.owner_id == self.owner_id)
                    .group_by(activity.c.name)
                ).all()
            )
        )
        return [Line(f"activity entries: {name}", old[name], here[" ".join(name.split())]) for name in sorted(old)]

    def totals(self) -> list[Line]:
        return [
            *self.works(),
            *self.viewings(),
            *self.reviews(),
            *self.credits(),
            *self.ids(),
            *self.viewers(),
            *self.activities(),
        ]

    # ─── spot checks ─────────────────────────────────────────────────────────

    def spots(self, seed: int) -> list[Spot]:
        """The works picked at random (seed), of each kind of SPOTS, field by field."""
        picker = random.Random(seed)
        found: list[Spot] = []
        for table, many, _what in SPOTS:
            works = sorted(i for i, b in self.became["TbWkWork"].items() if b.table == table)
            for work in sorted(picker.sample(works, min(many, len(works)))):
                found += self.spot(work)
        return found

    def spot(self, work: int) -> list[Spot]:
        """One old work, field by field: its name, and of each viewing, review, id and credit what it says here."""
        old = self.old("TbWkWork")[work]
        ours = self.target("TbWkWork", work) or {}
        label = f"{old['name']} ({self.type_of_work(work)} {work})"
        name = _name_of(ours)
        spots = [Spot(label, "name", old["name"], name, _same_name(name, old["name"]))]
        if old["languageId"] is not None and "language" in ours:
            language = self.became["TbLanguage"].get(old["languageId"])
            code = language.key if language else "?"
            spots.append(Spot(label, "language", code, str(ours["language"]), code == ours["language"]))
        devices, places = self.became["TbDevice"], self.became["TbLocation"]
        for view_id, view in sorted(self.old("TbWkWorkView").items()):
            if view["workId"] != work:
                continue
            row = self.target("TbWkWorkView", view_id) or {}
            when = legacy.old_time(view["endViewDate"])
            if "read_on" in row:
                # a reading says the day it was finished, in Israel
                spots.append(_spot(label, f"viewing {view_id}: day", legacy.israel_day(when), row.get("read_on")))
            else:
                spots.append(_spot(label, f"viewing {view_id}: when (UTC)", when, row.get("date_utcz")))
            device, place = devices.get(view["deviceId"]), places.get(view["locationId"])
            spots.append(_spot(label, f"viewing {view_id}: device", device and device.id, row.get("device_id")))
            spots.append(_spot(label, f"viewing {view_id}: where", place and place.id, row.get("location_id")))
        for review_id, review in sorted(self.old("TbWkWorkReview").items()):
            if review["workId"] != work:
                continue
            row = self.target("TbWkWorkReview", review_id) or {}
            spots.append(_spot(label, f"review {review_id}: rating", review["ratingId"], row.get("rating")))
            spots.append(
                _spot(label, f"review {review_id}: review", (review["review"] or "").strip(), (row.get("review") or "").strip())
            )
        kinds = {i: row["name"] for i, row in self.old("TbExternalType").items()}
        for external_id, external in sorted(self.old("TbWkWorkExternal").items()):
            if external["workId"] != work:
                continue
            became = self.became["TbWkWorkExternal"].get(external_id)
            row = self.target("TbWkWorkExternal", external_id) or {}
            code = external["externalCode"].strip()
            here = row.get("code") if became and became.table == "external_ids" else row.get(became.key if became else "")
            name = kinds.get(external["externalId"], "id")
            spots.append(Spot(label, f"id {name}", code, str(here), _same_id(here, code)))
        found = self._here(self.became["TbWkWorkContrib"])
        for contrib_id, contrib in sorted(self.old("TbWkWorkContrib").items()):
            if contrib["workId"] == work:
                spots.append(_spot(label, f"credit {contrib_id}", "here", "here" if contrib_id in found else "not here"))
        return spots


def _spot(work: str, field: str, old: object, here: object) -> Spot:
    """A field that is right here when it is the same value."""
    return Spot(work, field, str(old), str(here), old == here)


def _name_of(row: dict[str, Any]) -> str:
    return str(row.get("name") or row.get("title") or "")


def _same_name(here: str, old: str) -> bool:
    """A name here is the old one when they read the same but for case, spaces and punctuation, or one begins the other (a subtitle)."""
    a, b = legacy.book_key(here), legacy.book_key(old)
    return bool(a) and (a == b or a.startswith(b) or b.startswith(a))


def _same_id(here: object, code: str) -> bool:
    """
    An id merged into a column is the old one: the same, but for case, a
    "tt" before an IMDb id, zeros before a number, the dashes of an ISBN,
    or the page it was the address of (a Simania book's number).
    """
    if here is None or str(here).strip() == "":
        return False
    a, b = str(here).strip().casefold(), code.strip().casefold()
    if a == b or a.removeprefix("tt").lstrip("0") == b.removeprefix("tt").lstrip("0"):
        return True
    if a.replace("-", "").replace(" ", "") == b.replace("-", "").replace(" ", ""):
        return True
    return b.startswith(("http://", "https://")) and b.endswith(f"={a}")
