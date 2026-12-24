"""Runs of the agent: dispatches over the queue and evaluations on labelled claims."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, func, insert, select, update

from backend.agent_service import MAX_AGENTS
from backend.claims import Db
from backend.db import claims, instant, run_claims, runs, usage

router = APIRouter(prefix="/api/runs")


class NewRun(BaseModel):
    kind: Literal["dispatch", "evaluation"]
    concurrency: int = Field(ge=1, le=MAX_AGENTS)
    set_name: Literal["evaluation", "held_out"] | None
    tiny: bool
    model: str
    reasoning_effort: str


def find_run(db: Connection, run_id: int) -> dict[str, Any]:
    """Return a run's row, or raise 404."""
    row = db.execute(select(runs).where(runs.c.run_id == run_id)).mappings().first()
    if row is None:
        raise HTTPException(404, f"No run {run_id}")
    return dict(row)


def elapsed(run: dict[str, Any]) -> float:
    """Seconds from the run's start to its finish, or to now while it runs."""
    end = run["finished_at"] or instant()
    gap = datetime.fromisoformat(end) - datetime.fromisoformat(run["started_at"])
    return gap.total_seconds()


def run_claim_rows(db: Connection, run_id: int) -> list[dict[str, Any]]:
    """The run's claims in the order it took them, each with its cost and time."""
    spent = (
        select(
            usage.c.claim_id,
            func.sum(usage.c.cost).label("cost"),
            func.sum(usage.c.seconds).label("seconds"),
        )
        .where(usage.c.run_id == run_id)
        .group_by(usage.c.claim_id)
        .subquery()
    )
    rows = db.execute(
        select(
            claims.c.claim_id,
            claims.c.status,
            claims.c.decision,
            claims.c.payout,
            claims.c.paid,
            claims.c.attempts,
            func.coalesce(spent.c.cost, 0.0).label("cost"),
            func.coalesce(spent.c.seconds, 0.0).label("seconds"),
        )
        .join(run_claims, run_claims.c.claim_id == claims.c.claim_id)
        .outerjoin(spent, spent.c.claim_id == claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.position)
    ).mappings()
    return [dict(row) | {"paid": bool(row["paid"])} for row in rows]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What a run's claims came to, from the records."""
    decided = [r["decision"] for r in rows]
    return {
        "approved": decided.count("approve"),
        "declined": decided.count("decline"),
        "referred": decided.count("refer"),
        "awaiting_signoff": [
            {"claim_id": r["claim_id"], "payout": r["payout"]}
            for r in rows
            if r["status"] == "awaiting_signoff"
        ],
        "handler": [r["claim_id"] for r in rows if r["status"] == "handler"],
        "in_progress": [
            r["claim_id"] for r in rows if r["status"] in ("in_progress", "waiting")
        ],
    }


def show(db: Connection, run_id: int) -> dict[str, Any]:
    """Return a run with its claims, its summary, its model cost and its time."""
    run = find_run(db, run_id)
    rows = run_claim_rows(db, run_id)
    cost = db.execute(
        select(func.coalesce(func.sum(usage.c.cost), 0.0)).where(
            usage.c.run_id == run_id
        )
    ).scalar_one()
    return run | {
        "tiny": bool(run["tiny"]),
        "claims": rows,
        "summary": summarize(rows),
        "cost": cost,
        "seconds": elapsed(run),
        "work_seconds": sum(r["seconds"] for r in rows),
    }


def queue_to_work(db: Connection) -> list[str]:
    """The queue's claims in progress, then its waiting ones, oldest submitted first."""
    rows = db.execute(
        select(claims.c.claim_id, claims.c.status)
        .where(claims.c.status.in_(("in_progress", "waiting")))
        .order_by(claims.c.position)
    ).all()
    return [c for c, s in rows if s == "in_progress"] + [
        c for c, s in rows if s == "waiting"
    ]


def take(db: Connection, run_id: int, claim_id: str) -> None:
    """Record that a run is working a claim, once."""
    taken = db.execute(
        select(run_claims.c.claim_id).where(
            run_claims.c.run_id == run_id, run_claims.c.claim_id == claim_id
        )
    ).first()
    if taken is None:
        position = db.execute(
            select(func.count()).where(run_claims.c.run_id == run_id)
        ).scalar_one()
        db.execute(
            insert(run_claims).values(
                run_id=run_id, claim_id=claim_id, position=position
            )
        )


@router.post("", operation_id="create_run")
def create_run(body: NewRun, db: Db) -> dict[str, Any]:
    """Create a dispatch or an evaluation, unless one is already running."""
    running = db.execute(select(runs.c.run_id).where(runs.c.status == "running"))
    if running.first():
        raise HTTPException(409, "A dispatch or evaluation is already running")
    run_id = db.execute(
        insert(runs).values(**body.model_dump()).returning(runs.c.run_id)
    ).scalar_one()
    return show(db, run_id)


@router.post("/stop", operation_id="stop_runs")
def stop_runs(db: Db) -> dict[str, str]:
    """Mark every run still running as stopped."""
    db.execute(update(runs).where(runs.c.status == "running").values(status="stopped"))
    return {"status": "stopped"}


@router.get("/current", operation_id="get_current_run")
def get_current_run(db: Db) -> dict[str, Any] | None:
    """Get the latest dispatch with its claims and summary, or null before the first."""
    run_id = db.execute(
        select(runs.c.run_id)
        .where(runs.c.kind == "dispatch")
        .order_by(runs.c.run_id.desc())
    ).scalar()
    return show(db, run_id) if run_id else None


@router.post("/{run_id}/work", operation_id="take_run_claims")
def take_run_claims(run_id: int, db: Db) -> list[str]:
    """Take the claims a running run is to work, and record them on the run."""
    run = find_run(db, run_id)
    if run["status"] != "running":
        raise HTTPException(409, f"Run {run_id} is not running")
    claim_ids = queue_to_work(db)
    for claim_id in claim_ids:
        take(db, run_id, claim_id)
    return claim_ids


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, db: Db) -> dict[str, Any]:
    """Mark a run finished."""
    find_run(db, run_id)
    db.execute(
        update(runs)
        .where(runs.c.run_id == run_id)
        .values(status="finished", finished_at=instant())
    )
    return show(db, run_id)
