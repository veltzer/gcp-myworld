"""
Checks of what each account keeps lists of: the courses it teaches, named
colors, calendars, backups and the tag groups of the old database.
"""

import collections
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from myworld import names
from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
)
from myworld.models import Backup, Calendar, Color, TagGroup, TaughtCourse

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session


def _twice(found: list[Any], key: Callable[[Any], object], message: str) -> list[Any]:
    """Each row whose key another row of its account has too: the second and later of them."""
    seen: collections.Counter[tuple[int, object]] = collections.Counter()
    problems = []
    for row in found:
        seen[row.owner_id, key(row)] += 1
        if seen[row.owner_id, key(row)] > 1:
            problems.append(problem(row, message))
    return problems


@check("taught-course-categories", "Every course taught says its category", "taught courses", "taught-courses")
def check_taught_course_categories(session: Session) -> Result:
    """Every course taught, of every account, is in a category (Java, Linux, ...), which its page filters by."""
    found = rows(session, TaughtCourse)
    return Result(checked=len(found), problems=[problem(c, "is in no category") for c in found if not c.category])


@check("color-names", "Every color is named once", "colors", "colors")
def check_color_names(session: Session) -> Result:
    """
    No two colors of an account are one color under one name written two
    ways ("ghost white" and "GhostWhite": the same red, green and blue, and
    the same name but for case and spaces).
    """
    found = sorted(rows(session, Color), key=lambda c: (c.owner_id, c.id))
    return Result(
        checked=len(found),
        problems=_twice(
            found,
            lambda c: (c.name.casefold().replace(" ", ""), c.red, c.green, c.blue),
            "is another color of the same name and value",
        ),
    )


@check("calendar-names", "Every calendar is named once", "calendars", "calendars")
def check_calendar_names(session: Session) -> Result:
    """No two calendars of an account have one name but for case and spaces ("Personal" and "personal")."""
    found = sorted(rows(session, Calendar), key=lambda c: (c.owner_id, c.id))
    return Result(checked=len(found), problems=_twice(found, lambda c: names.key(c.name), "is another calendar of the same name"))


@check("tag-group-names", "Every tag group is named", "tag groups", "tag-groups")
def check_tag_group_names(session: Session) -> Result:
    """Every tag group, of every account, has a name: the one the old database brought has none, and says nothing of its works."""
    found = rows(session, TagGroup)
    return Result(checked=len(found), problems=[problem(g, "has no name") for g in found if not g.name.strip()])


@check("backup-times", "Every backup is recorded once", "backups", "backups")
def check_backup_times(session: Session) -> Result:
    """No two backups of an account were made in the same minute: one backup recorded twice."""
    found = list(session.scalars(select(Backup).order_by(Backup.owner_id, Backup.at_utcz, Backup.id)))
    return Result(
        checked=len(found),
        problems=_twice(found, lambda b: b.at_utcz.replace(second=0, microsecond=0), "was made in the same minute as another"),
    )
