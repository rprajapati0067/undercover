"""Runs of the agent over the queue, with their to-do lists."""

import json
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.claims import fail
from backend.db import get_db

router = APIRouter(prefix="/api/runs")
Db = Annotated[sqlite3.Connection, Depends(get_db)]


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


def show(db: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    """Return a run with its to-do list and the claims it has started."""
    row = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"No run {run_id}")
    started = [
        r["claim_id"]
        for r in db.execute(
            "SELECT claim_id FROM run_claims WHERE run_id = ?", (run_id,)
        )
    ]
    return dict(row) | {"todos": json.loads(row["todos"]), "claims_started": started}


@router.post("", operation_id="start_run")
def start_run(body: NewRun, db: Db) -> dict[str, Any]:
    """Start a run capped at a number of claims, or 0 for the whole queue."""
    stuck = db.execute("SELECT * FROM claims WHERE status = 'in_progress'").fetchall()
    for row in stuck:
        fail(db, row, "Left in progress by an earlier run")
    db.execute("UPDATE runs SET status = 'stopped' WHERE status = 'running'")
    run_id = db.execute("INSERT INTO runs (cap) VALUES (?)", (body.cap,)).lastrowid
    return show(db, run_id or 0)


@router.get("/current", operation_id="get_current_run")
def get_current_run(db: Db) -> dict[str, Any] | None:
    """Get the latest run with its to-do list, or null before the first run."""
    row = db.execute("SELECT run_id FROM runs ORDER BY run_id DESC").fetchone()
    return show(db, row["run_id"]) if row else None


@router.put("/{run_id}/todos", operation_id="set_todos")
def set_todos(run_id: int, body: Todos, db: Db) -> dict[str, Any]:
    """Replace a run's to-do list."""
    show(db, run_id)
    items = json.dumps([item.model_dump() for item in body.items])
    db.execute("UPDATE runs SET todos = ? WHERE run_id = ?", (items, run_id))
    return show(db, run_id)


@router.post("/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: Finish, db: Db) -> dict[str, Any]:
    """Finish a run with a summary, once no waiting claim within its cap is missed."""
    run = show(db, run_id)
    started = run["claims_started"]
    under_cap = not run["cap"] or len(started) < run["cap"]
    missed = [
        row["claim_id"]
        for row in db.execute(
            "SELECT claim_id FROM claims WHERE status = 'waiting' ORDER BY position"
        )
        if under_cap or row["claim_id"] in started
    ]
    if missed:
        raise HTTPException(409, f"Waiting claims not yet worked: {', '.join(missed)}")
    db.execute(
        "UPDATE runs SET status = 'finished', summary = ?,"
        " finished_at = CURRENT_TIMESTAMP WHERE run_id = ?",
        (body.summary, run_id),
    )
    return show(db, run_id)
