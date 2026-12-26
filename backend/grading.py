"""Grading an evaluation's claims with the judge, as part of finishing it."""

from typing import Any

from sqlalchemy import Connection, and_, delete, insert, select

from backend.db import answers, claims, grades
from backend.judge import judge_all


def to_grade(db: Connection, run: dict[str, Any]) -> list[dict[str, Any]]:
    """An evaluation's copies, each beside the handler's decision and reason."""
    rows = db.execute(
        select(
            claims.c.claim_id,
            claims.c.decision,
            claims.c.reason,
            claims.c.section,
            answers.c.decision.label("handler_decision"),
            answers.c.reason.label("handler_reason"),
            answers.c.reference.label("handler_reference"),
        )
        .join(
            answers,
            and_(
                answers.c.claim_id == claims.c.copy_of,
                answers.c.set_name == run["set_name"],
            ),
        )
        .where(claims.c.evaluation_id == run["run_id"])
    ).mappings()
    return [dict(row) for row in rows]


def grade_evaluation(db: Connection, run: dict[str, Any]) -> None:
    """Grade every claim of an evaluation in parallel and record the grades."""
    found = to_grade(db, run)
    graded = judge_all(found)
    db.execute(delete(grades).where(grades.c.run_id == run["run_id"]))
    if found:
        db.execute(
            insert(grades),
            [
                {"claim_id": claim["claim_id"], "run_id": run["run_id"]} | grade
                for claim, grade in zip(found, graded, strict=True)
            ],
        )
