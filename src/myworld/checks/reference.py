"""
Checks of the reference lists the old MySQL database brought: the kinds of
id on other sites (Site kinds), what someone did in a work (Credit roles)
the ways a work is known to have been seen or to be had (Ways of
knowing), what kind of story a work tells (Genres), what a copy of a work
is on (Media) and the kinds of work.
"""

from typing import TYPE_CHECKING

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
    twice,
)
from myworld.models import CreditRole, EvidenceKind, ExternalKind, Genre, Honorific, MediaKind, WorkKind

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

# where the id goes in the address of a kind of id on another site
ID_PLACE = "$external_id"


@check("external-kind-addresses", "Every site kind says where its ids lead", "site kinds", "external-kinds")
def check_external_kind_addresses(session: Session) -> Result:
    """Every kind of id on another site has the address its ids have there, with $external_id where the id goes."""
    kinds = rows(session, ExternalKind)
    problems = [
        problem(kind, "has no address" if not kind.template else f"its address has no {ID_PLACE}")
        for kind in kinds
        if ID_PLACE not in kind.template
    ]
    return Result(checked=len(kinds), problems=problems)


@check("external-kind-labels", "Every site kind is said in words", "site kinds", "external-kinds")
def check_external_kind_labels(session: Session) -> Result:
    """Every kind of id on another site has a label: what it is, in words."""
    kinds = rows(session, ExternalKind)
    return Result(checked=len(kinds), problems=[problem(kind, "has no label") for kind in kinds if not kind.label.strip()])


@check("external-kind-duplicates", "No site kind is listed twice", "site kinds", "external-kinds")
def check_external_kind_duplicates(session: Session) -> Result:
    """No two kinds of id on another site have the same name (ignoring case and spaces at the ends)."""
    kinds = rows(session, ExternalKind)
    return Result(checked=len(kinds), problems=twice(kinds, lambda kind: kind.name.strip().lower(), "name", "site kind"))


@check("credit-role-descriptions", "Every credit role is described", "credit roles", "credit-roles")
def check_credit_role_descriptions(session: Session) -> Result:
    """Every credit role says in a sentence what someone of it did in a work."""
    roles = rows(session, CreditRole)
    return Result(
        checked=len(roles), problems=[problem(role, "has no description") for role in roles if not role.description.strip()]
    )


@check("credit-role-duplicates", "No credit role is listed twice", "credit roles", "credit-roles")
def check_credit_role_duplicates(session: Session) -> Result:
    """No two credit roles have the same name (ignoring case and spaces at the ends)."""
    roles = rows(session, CreditRole)
    return Result(checked=len(roles), problems=twice(roles, lambda role: role.name.strip().lower(), "name", "credit role"))


@check("evidence-kind-descriptions", "Every way of knowing is described", "ways of knowing", "evidence-kinds")
def check_evidence_kind_descriptions(session: Session) -> Result:
    """Every way a work is known to have been seen, or to be had, says in a sentence what it is."""
    kinds = rows(session, EvidenceKind)
    return Result(
        checked=len(kinds), problems=[problem(kind, "has no description") for kind in kinds if not kind.description.strip()]
    )


@check("evidence-kind-duplicates", "No way of knowing is listed twice", "ways of knowing", "evidence-kinds")
def check_evidence_kind_duplicates(session: Session) -> Result:
    """No two ways of knowing have the same name (ignoring case and spaces at the ends)."""
    kinds = rows(session, EvidenceKind)
    return Result(checked=len(kinds), problems=twice(kinds, lambda kind: kind.name.strip().lower(), "name", "way of knowing"))


@check("genre-duplicates", "No genre is listed twice", "genres", "genres")
def check_genre_duplicates(session: Session) -> Result:
    """No two genres have the same name (ignoring case and spaces at the ends)."""
    genres = rows(session, Genre)
    return Result(checked=len(genres), problems=twice(genres, lambda genre: genre.name.strip().lower(), "name", "genre"))


@check("media-kind-descriptions", "Every medium is described", "media", "media-kinds")
def check_media_kind_descriptions(session: Session) -> Result:
    """Every medium a copy of a work can be on says in a few words what it is."""
    kinds = rows(session, MediaKind)
    return Result(
        checked=len(kinds), problems=[problem(kind, "has no description") for kind in kinds if not kind.description.strip()]
    )


@check("media-kind-duplicates", "No medium is listed twice", "media", "media-kinds")
def check_media_kind_duplicates(session: Session) -> Result:
    """No two media have the same name (ignoring case and spaces at the ends)."""
    kinds = rows(session, MediaKind)
    return Result(checked=len(kinds), problems=twice(kinds, lambda kind: kind.name.strip().lower(), "name", "medium"))


@check("honorific-descriptions", "Every honorific says what it means", "honorifics", "honorifics")
def check_honorific_descriptions(session: Session) -> Result:
    """Every title a person's name may carry ("Prof.") says what it means ("Professor")."""
    found = rows(session, Honorific)
    return Result(
        checked=len(found), problems=[problem(h, "says nothing of what it means") for h in found if not h.description.strip()]
    )


@check("work-kind-says-what-it-is", "Every kind of work says what it is", "kinds of work", "work-kinds")
def check_work_kind_says_what_it_is(session: Session) -> Result:
    """Every kind of work is at least one of seen, heard, live or read: one that is none of them says nothing of its works."""
    kinds = rows(session, WorkKind)
    problems = [
        problem(kind, "is neither seen, heard, live nor read")
        for kind in kinds
        if not (kind.is_video or kind.is_audio or kind.is_live or kind.is_text)
    ]
    return Result(checked=len(kinds), problems=problems)


@check("work-kind-duplicates", "No kind of work is listed twice", "kinds of work", "work-kinds")
def check_work_kind_duplicates(session: Session) -> Result:
    """No two kinds of work have the same name (ignoring case and spaces at the ends)."""
    kinds = rows(session, WorkKind)
    return Result(checked=len(kinds), problems=twice(kinds, lambda kind: kind.name.strip().lower(), "name", "kind of work"))
