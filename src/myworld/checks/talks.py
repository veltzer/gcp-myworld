"""
Checks of the talks each account watched or heard.
"""

from typing import TYPE_CHECKING

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
)
from myworld.models import Talk

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@check("talk-speakers", "Every talk says who gave it", "talks", "talks")
def check_talk_speakers(session: Session) -> Result:
    """Every talk, of every account, credits at least one person (who gave it, read it or took part); many old ones say it only in their name."""
    found = rows(session, Talk)
    return Result(
        checked=len(found),
        problems=[problem(t, "credits no one") for t in found if not any(c.person_id for c in t.credits)],
    )


@check("talk-dates", "Every talk says when it was watched or heard", "talks", "talks")
def check_talk_dates(session: Session) -> Result:
    """Every talk, of every account, says when it was watched or heard."""
    found = rows(session, Talk)
    return Result(
        checked=len(found),
        problems=[
            problem(t, "says no time")
            for t in found
            if t.date_utcz is None and t.date_ymd is None and not t.date_my and t.date_y is None
        ],
    )


@check("talk-pages", "Every talk says where it can be watched or heard", "talks", "talks")
def check_talk_pages(session: Session) -> Result:
    """Every talk, of every account, has an id on another site that leads to a page: its TED talk, the address it was at."""
    found = rows(session, Talk)
    return Result(
        checked=len(found),
        problems=[
            problem(t, "leads nowhere")
            for t in found
            if not any(e.kind.template and e.url.startswith(("https://", "http://")) for e in t.external_ids)
        ],
    )
