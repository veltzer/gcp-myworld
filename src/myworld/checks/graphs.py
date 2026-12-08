"""
Checks of the graphs each account keeps.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select

from myworld.checks.core import (
    Result,
    check,
    problem,
    rows,
)
from myworld.models import Graph, GraphPoint

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@check("graph-points", "Every graph has points", "graphs", "graphs")
def check_graph_points(session: Session) -> Result:
    """Every graph, of every account, has at least one point to draw."""
    found = rows(session, Graph)
    drawn = set(session.scalars(select(GraphPoint.graph_id).distinct()))
    return Result(checked=len(found), problems=[problem(g, "has no points") for g in found if g.id not in drawn])
