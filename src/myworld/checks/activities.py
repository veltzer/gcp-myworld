"""
Checks of the activities each account keeps a log of, and of the log.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
)
from myworld.models import Activity, ActivityDone

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _log(session: Session) -> list[ActivityDone]:
    """Every time an activity was done, of every account: by account, then as logged."""
    query = select(ActivityDone).options(selectinload(ActivityDone.activity)).order_by(ActivityDone.owner_id, ActivityDone.id)
    return list(session.scalars(query))


@check("activity-log-dates", "Every logged activity says when it was done", "logged activities", "activity-log")
def check_activity_log_dates(session: Session) -> Result:
    """Every time an activity was done, of every account, says when (the old log had no time for some)."""
    found = _log(session)
    return Result(
        checked=len(found),
        problems=[
            problem(done, "says no time")
            for done in found
            if done.date_utcz is None and done.date_ymd is None and not done.date_my and done.date_y is None
        ],
    )


@check("activity-log-places", "Every logged activity says where it was done", "logged activities", "activity-log")
def check_activity_log_places(session: Session) -> Result:
    """Every time an activity was done, of every account, says where: one of the account's locations."""
    found = _log(session)
    return Result(checked=len(found), problems=[problem(done, "says no place") for done in found if done.location_id is None])


@check("activities-done", "Every activity was done at least once", "activities", "activities")
def check_activities_done(session: Session) -> Result:
    """Every activity, of every account, has at least one time it was done in the Activity log: one never done is no activity of theirs."""
    found = rows(session, Activity)
    done = set(session.scalars(select(ActivityDone.activity_id).distinct()))
    return Result(checked=len(found), problems=[problem(a, "was never done") for a in found if a.id not in done])
