"""The scoreboard: each evaluation scored from its own records."""

from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import Connection, and_, func, select

from backend.auth import HandlerOnly
from backend.db import Db, answers, claims, grades, runs, usage
from backend.runs import elapsed, find_run
from backend.scores import measures, score

router = APIRouter(prefix="/api/evaluations")


def scored_claims(db: Connection, run: dict[str, Any]) -> list[dict[str, Any]]:
    """An evaluation's copies, the handler's decision beside the agent's, scored."""
    spent = (
        select(
            usage.c.claim_id,
            func.sum(usage.c.cost).label("cost"),
            func.sum(usage.c.seconds).label("seconds"),
        )
        .where(usage.c.run_id == run["run_id"])
        .group_by(usage.c.claim_id)
        .subquery()
    )
    rows = db.execute(
        select(
            claims.c.claim_id,
            claims.c.copy_of,
            claims.c.status,
            claims.c.decision,
            claims.c.payout,
            claims.c.reason,
            answers.c.decision.label("handler_decision"),
            answers.c.payout.label("handler_payout"),
            func.coalesce(spent.c.cost, 0.0).label("cost"),
            func.coalesce(spent.c.seconds, 0.0).label("seconds"),
            grades.c.grade,
            grades.c.letter,
            grades.c.same_grounds,
            grades.c.same_section,
            func.coalesce(grades.c.cost, 0.0).label("judge_cost"),
        )
        .join(
            answers,
            and_(
                answers.c.claim_id == claims.c.copy_of,
                answers.c.set_name == run["set_name"],
            ),
        )
        .outerjoin(spent, spent.c.claim_id == claims.c.claim_id)
        .outerjoin(grades, grades.c.claim_id == claims.c.claim_id)
        .where(claims.c.evaluation_id == run["run_id"])
        .order_by(claims.c.position)
    ).mappings()
    return [score(dict(row)) for row in rows]


def scoreboard_row(db: Connection, run: dict[str, Any]) -> dict[str, Any]:
    """An evaluation with its measures and its scored claims."""
    rows = scored_claims(db, run)
    return run | {
        "tiny": bool(run["tiny"]),
        "claims": rows,
        "measures": measures(rows, elapsed(run)),
    }


@router.get("", operation_id="list_evaluations", dependencies=[HandlerOnly])
def list_evaluations(db: Db) -> list[dict[str, Any]]:
    """List the evaluations, newest first, each with its measures."""
    found = db.execute(
        select(runs).where(runs.c.kind == "evaluation").order_by(runs.c.run_id.desc())
    ).mappings()
    rows = [scoreboard_row(db, dict(run)) for run in found]
    return [row | {"claims": len(row["claims"])} for row in rows]


@router.get("/{run_id}", operation_id="get_evaluation", dependencies=[HandlerOnly])
def get_evaluation(run_id: int, db: Db) -> dict[str, Any]:
    """Get an evaluation's claims, the handler's decision beside the agent's."""
    run = find_run(db, run_id)
    if run["kind"] != "evaluation":
        raise HTTPException(404, f"No evaluation {run_id}")
    return scoreboard_row(db, run)
