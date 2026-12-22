"""Runs of the agent over the queue, with their to-do lists."""

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import Connection, insert, select, update

from backend.claims import Db, fail
from backend.db import claims, now, run_claims, runs

router = APIRouter(prefix="/api/runs")


class NewRun(BaseModel):
    cap: int


class Todo(BaseModel):
    claim_id: str
    title: str
    status: Literal["todo", "in_progress", "done", "handler"]


class Todos(BaseModel):
    items: list[Todo]


class Finish(BaseModel):
    summary: str


def show(db: Connection, run_id: int) -> dict[str, Any]:
    """Return a run with its to-do list and the claims it has started."""
    row = db.execute(select(runs).where(runs.c.run_id == run_id)).mappings().first()
    if row is None:
        raise HTTPException(404, f"No run {run_id}")
    started = list(
        db.execute(
            select(run_claims.c.claim_id).where(run_claims.c.run_id == run_id)
        ).scalars()
    )
    return dict(row) | {"todos": json.loads(row["todos"]), "claims_started": started}


def set_run(db: Connection, run_id: int, **values: Any) -> None:
    """Update a run's columns."""
    db.execute(update(runs).where(runs.c.run_id == run_id).values(**values))


@router.post("", operation_id="start_run")
def start_run(body: NewRun, db: Db) -> dict[str, Any]:
    """Start a run capped at a number of claims, or 0 for the whole queue."""
    stuck = db.execute(
        select(claims).where(
            claims.c.status == "in_progress", claims.c.decision.is_(None)
        )
    )
    for row in stuck.mappings().all():
        fail(db, row, "Left in progress by an earlier run")
    db.execute(update(runs).where(runs.c.status == "running").values(status="stopped"))
    run_id = db.execute(
        insert(runs).values(cap=body.cap).returning(runs.c.run_id)
    ).scalar_one()
    return show(db, run_id)


@router.get("/current", operation_id="get_current_run")
def get_current_run(db: Db) -> dict[str, Any] | None:
    """Get the latest run with its to-do list, or null before the first run."""
    run_id = db.execute(select(runs.c.run_id).order_by(runs.c.run_id.desc())).scalar()
    return show(db, run_id) if run_id else None


@router.put("/{run_id}/todos", operation_id="set_todos")
def set_todos(run_id: int, body: Todos, db: Db) -> dict[str, Any]:
    """Replace a run's to-do list."""
    show(db, run_id)
    set_run(db, run_id, todos=json.dumps([item.model_dump() for item in body.items]))
    return show(db, run_id)


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: Finish, db: Db) -> dict[str, Any]:
    """Finish a run with a summary, once no waiting claim within its cap is missed."""
    run = show(db, run_id)
    started = run["claims_started"]
    under_cap = not run["cap"] or len(started) < run["cap"]
    waiting = db.execute(
        select(claims.c.claim_id)
        .where(claims.c.status == "waiting")
        .order_by(claims.c.position)
    ).scalars()
    missed = [claim_id for claim_id in waiting if under_cap or claim_id in started]
    if missed:
        raise HTTPException(409, f"Waiting claims not yet worked: {', '.join(missed)}")
    set_run(db, run_id, status="finished", summary=body.summary, finished_at=now())
    return show(db, run_id)
