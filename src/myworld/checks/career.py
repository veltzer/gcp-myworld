"""
Checks of what a CV says of each account: its jobs, degrees, spoken
languages and skills.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
)
from myworld.models import JOB_KINDS, LANGUAGE_LEVELS, Degree, Job, Skill, SpokenLanguage

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _jobs(session: Session) -> list[Job]:
    """Every job, of every account: by account, then as added (a job is named by its title and organization, not by a column)."""
    return list(session.scalars(select(Job).order_by(Job.owner_id, Job.id)))


@check("job-periods", "Every job says when it began", "jobs", "jobs")
def check_job_periods(session: Session) -> Result:
    """Every job, of every account, says when it began, which its page sorts by: a job with no beginning is listed after all the others."""
    found = _jobs(session)
    return Result(checked=len(found), problems=[problem(job, "does not say when it began") for job in found if not job.started])


@check("job-kinds", "Every job says what kind it is", "jobs", "jobs")
def check_job_kinds(session: Session) -> Result:
    """Every job, of every account, is of one of the kinds there are (employment or community), which its page filters by."""
    found = _jobs(session)
    kinds = " or ".join(JOB_KINDS)
    return Result(
        checked=len(found), problems=[problem(job, f"has no kind ({kinds})") for job in found if job.kind not in JOB_KINDS]
    )


@check("degree-schools", "Every degree names its school", "degrees", "degrees")
def check_degree_schools(session: Session) -> Result:
    """Every degree, of every account, names the school it is from (one of the account's organizations), whose logo its card shows."""
    found = rows(session, Degree)
    return Result(
        checked=len(found), problems=[problem(degree, "has no school") for degree in found if degree.organization_id is None]
    )


@check("spoken-language-levels", "Every spoken language says how well it is spoken", "spoken languages", "spoken-languages")
def check_spoken_language_levels(session: Session) -> Result:
    """Every spoken language, of every account, has one of the levels there are (beginner, intermediate, proficient or native), which its page sorts by."""
    found = list(session.scalars(select(SpokenLanguage).order_by(SpokenLanguage.owner_id, SpokenLanguage.id)))
    levels = ", ".join(LANGUAGE_LEVELS)
    return Result(
        checked=len(found),
        problems=[problem(spoken, f"has no level ({levels})") for spoken in found if spoken.level not in LANGUAGE_LEVELS],
    )


@check("skill-areas", "Every skill says what area it is of", "skills", "skills")
def check_skill_areas(session: Session) -> Result:
    """Every skill, of every account, has an area ("Cloud architecture", ...), which its page filters by."""
    found = rows(session, Skill)
    return Result(checked=len(found), problems=[problem(skill, "has no area") for skill in found if not skill.area])
