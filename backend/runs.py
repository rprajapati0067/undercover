"""Runs of the agent: dispatches over the queue and evaluations on labelled claims."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, func, insert, select, update

from backend.agent_service import MAX_AGENTS
from backend.auth import AgentKey, HandlerOnly
from backend.configuration import configuration, current_version, effective
from backend.db import (
    Db,
    answers,
    claims,
    held_out_claims,
    instant,
    now,
    rounds,
    run_claims,
    runs,
    usage,
)
from backend.grading import grade_evaluation

WAITING = ("change_waiting", "recipe_waiting")  # rounds a restart leaves open
router = APIRouter(prefix="/api/runs")
QUIET = timedelta(
    minutes=5
)  # work the app hasn't heard about for this long has stopped


class NewRun(BaseModel):
    kind: Literal["dispatch", "evaluation"]
    concurrency: int = Field(ge=1, le=MAX_AGENTS)
    set_name: Literal["evaluation", "held_out"] | None
    tiny: bool
    version: int | None  # None for the current version
    round_id: int | None  # an improvement round's evaluation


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


def held_by_a_resume(heard_at: str | None) -> bool:
    """Whether an agent resuming a claim has told the app it's working in the last
    five minutes."""
    if heard_at is None:
        return False
    return datetime.fromisoformat(heard_at) > datetime.now(UTC) - QUIET


def to_work(db: Connection, run: dict[str, Any]) -> list[str]:
    """A dispatch's queue claims, or an evaluation's copies: those in progress, then
    the waiting ones and those sent back, oldest submitted first. A claim a resume
    is working is left to it."""
    evaluation_id = run["run_id"] if run["kind"] == "evaluation" else None
    rows = db.execute(
        select(claims.c.claim_id, claims.c.status, claims.c.resume_heard_at)
        .where(
            claims.c.status.in_(("in_progress", "waiting", "sent_back")),
            claims.c.evaluation_id.is_(None)
            if evaluation_id is None
            else claims.c.evaluation_id == evaluation_id,
        )
        .order_by(claims.c.position)
    ).all()
    return [
        c for c, s, heard in rows if s == "in_progress" and not held_by_a_resume(heard)
    ] + [c for c, s, _ in rows if s != "in_progress"]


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


def originals(db: Connection, set_name: str, tiny: bool) -> list[dict[str, Any]]:
    """The claims of a labelled set, oldest submitted first, or its five tiny ones:
    those our handlers decided, so a claim in the queue without a decision, such as
    CLM-1901, is in neither set."""
    source = claims if set_name == "evaluation" else held_out_claims
    labelled = select(answers.c.claim_id).where(answers.c.set_name == set_name)
    if tiny:
        labelled = labelled.where(answers.c.tiny)
    query = (
        select(source.c.claim_id, source.c.data)
        .where(source.c.claim_id.in_(labelled))
        .order_by(source.c.position)
    )
    return [json.loads(data) for _, data in db.execute(query)]


def copy_claims(db: Connection, run_id: int, set_name: str, tiny: bool) -> None:
    """Copy a set's claims for an evaluation, each with a new id in its record too."""
    for position, claim in enumerate(originals(db, set_name, tiny)):
        copy_id = f"{claim['claim_id']}-E{run_id}"
        db.execute(
            insert(claims).values(
                claim_id=copy_id,
                position=position,
                data=json.dumps(claim | {"claim_id": copy_id}),
                copy_of=claim["claim_id"],
                evaluation_id=run_id,
            )
        )


@router.post("", operation_id="create_run", dependencies=[AgentKey])
def create_run(body: NewRun, db: Db) -> dict[str, Any]:
    """Create a dispatch, or an evaluation with its copies, unless one is running."""
    if (body.kind == "evaluation") != (body.set_name is not None):
        raise HTTPException(422, "An evaluation, and only an evaluation, has a set")
    running = db.execute(select(runs.c.run_id).where(runs.c.status == "running"))
    if running.first():
        raise HTTPException(409, "A dispatch or evaluation is already running")
    config = effective(configuration(db, body.version or current_version(db)))
    values = body.model_dump() | {
        k: config[k] for k in ("version", "model", "reasoning_effort")
    }
    run_id = db.execute(
        insert(runs).values(**values).returning(runs.c.run_id)
    ).scalar_one()
    if body.set_name:
        copy_claims(db, run_id, body.set_name, body.tiny)
    return show(db, run_id)


@router.post("/stop", operation_id="stop_runs", dependencies=[AgentKey])
def stop_runs(db: Db) -> dict[str, str]:
    """Mark every run still running as stopped, and every round still working."""
    db.execute(update(runs).where(runs.c.status == "running").values(status="stopped"))
    db.execute(
        update(rounds)
        .where(rounds.c.status == "open", rounds.c.stage.not_in(WAITING))
        .values(status="stopped", stage="stopped", progress=None, finished_at=now())
    )
    return {"status": "stopped"}


@router.get("/current", operation_id="get_current_run", dependencies=[HandlerOnly])
def get_current_run(db: Db) -> dict[str, Any] | None:
    """Get the latest dispatch with its claims and summary, or null before the first."""
    run_id = db.execute(
        select(runs.c.run_id)
        .where(runs.c.kind == "dispatch")
        .order_by(runs.c.run_id.desc())
    ).scalar()
    return show(db, run_id) if run_id else None


@router.post("/{run_id}/work", operation_id="take_run_claims", dependencies=[AgentKey])
def take_run_claims(run_id: int, db: Db) -> list[str]:
    """Take the claims a running run is to work, and record them on the run."""
    run = find_run(db, run_id)
    if run["status"] != "running":
        raise HTTPException(409, f"Run {run_id} is not running")
    claim_ids = to_work(db, run)
    for claim_id in claim_ids:
        take(db, run_id, claim_id)
    return claim_ids


@router.post("/{run_id}/finish", operation_id="finish_run", dependencies=[AgentKey])
def finish_run(run_id: int, db: Db) -> dict[str, Any]:
    """Mark a run finished, or stopped if cut short, grading an evaluation first."""
    run = find_run(db, run_id)
    if run["kind"] == "evaluation":
        grade_evaluation(db, run)
    status = "stopped" if run["status"] == "stopped" else "finished"
    db.execute(
        update(runs)
        .where(runs.c.run_id == run_id)
        .values(status=status, finished_at=instant())
    )
    return show(db, run_id)
