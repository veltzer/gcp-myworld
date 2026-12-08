"""
The checks of the reference lists the old MySQL database brought: Site
kinds, Credit roles and Ways of knowing.
"""

from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from myworld import checks
from myworld.models import CreditRole, EvidenceKind, ExternalKind

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def said(session: Session, name: str) -> tuple[int, list[tuple[str, str, str]]]:
    """What a check found: how many rows it looked at, and of each problem its subject, what is wrong and where it is."""
    result = checks.CHECKS[name].run(session)
    return result.checked, [(p.subject, p.message, p.link) for p in result.problems]


def test_lists_that_are_as_they_should_be_have_no_problem(engine: Engine) -> None:
    with Session(engine) as session:
        session.add(
            ExternalKind(name="imdb_title_id", label="imdb title id", template="http://www.imdb.com/title/tt$external_id/")
        )
        session.add(CreditRole(slug="narrator", name="Narrator", description="Audio work narrator"))
        session.add(EvidenceKind(name="view_cinema", description="Saw it in a movie theater"))
        session.commit()
        for name, check in checks.CHECKS.items():
            if check.dataset in ("external-kinds", "credit-roles", "evidence-kinds"):
                assert said(session, name) == (1, []), name


def test_a_site_kind_says_where_its_ids_lead_and_what_it_is(engine: Engine) -> None:
    with Session(engine) as session:
        session.add_all(
            [
                ExternalKind(name="imdb_title_id", label="imdb title id", template="http://www.imdb.com/title/tt$external_id/"),
                ExternalKind(name="blog_url", label="blog url", template=""),
                ExternalKind(name="ted_id", label=" ", template="http://www.ted.com/talks/"),
            ]
        )
        session.commit()
        checked, problems = said(session, "external-kind-addresses")
        assert checked == 3
        assert sorted((subject.split(" (")[0], message) for subject, message, _ in problems) == [
            ("blog_url", "has no address"),
            ("ted_id", "its address has no $external_id"),
        ]
        assert all(link.startswith("external-kinds/") for _, _, link in problems)
        checked, problems = said(session, "external-kind-labels")
        assert (checked, [(subject.split(" (")[0], message) for subject, message, _ in problems]) == (
            3,
            [("ted_id", "has no label")],
        )


def test_a_role_and_a_way_of_knowing_are_described(engine: Engine) -> None:
    with Session(engine) as session:
        session.add_all(
            [
                CreditRole(slug="narrator", name="Narrator", description="Audio work narrator"),
                CreditRole(slug="author", name="Author", description=""),
                EvidenceKind(name="imdb", description=""),
            ]
        )
        session.commit()
        checked, problems = said(session, "credit-role-descriptions")
        assert (checked, [(subject.split(" (")[0], message, link.split("/")[0]) for subject, message, link in problems]) == (
            2,
            [("Author", "has no description", "credit-roles")],
        )
        checked, problems = said(session, "evidence-kind-descriptions")
        assert (checked, [(subject.split(" (")[0], message, link.split("/")[0]) for subject, message, link in problems]) == (
            1,
            [("imdb", "has no description", "evidence-kinds")],
        )


def test_a_name_is_in_a_list_once_whatever_its_case(engine: Engine) -> None:
    with Session(engine) as session:
        session.add_all(
            [
                ExternalKind(name="imdb_title_id"),
                ExternalKind(name="IMDB_title_id "),
                ExternalKind(name="ted_id"),
                CreditRole(slug="narrator", name="Narrator"),
                CreditRole(slug="narrator2", name="narrator"),
                EvidenceKind(name="imdb"),
                EvidenceKind(name="IMDB"),
            ]
        )
        session.commit()
        for name, noun in (
            ("external-kind-duplicates", "site kind"),
            ("credit-role-duplicates", "credit role"),
            ("evidence-kind-duplicates", "way of knowing"),
        ):
            _, problems = said(session, name)
            assert [message for _, message, _ in problems] == [f"has the same name as 1 other {noun} of the account"] * 2, name
