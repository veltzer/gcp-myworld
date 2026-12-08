"""
Checks of the reference lists the old MySQL database brought: the kinds of
id on other sites (Site kinds), what someone did in a work (Credit roles)
and the ways a work is known to have been seen or to be had (Ways of
knowing).
"""

from typing import TYPE_CHECKING

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
    twice,
)
from myworld.models import CreditRole, EvidenceKind, ExternalKind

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
