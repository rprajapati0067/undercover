"""One dispatch, evaluation or working round at a time, kept by the app: on AgentCore
Runtime each session is a process of its own, so only the app sees all the work.

Starting work takes the one row of work_lock first, so in Postgres a second start at
the same moment waits until the first commits, then sees its work. Work the app
hasn't heard about for five minutes has stopped: the agent stopped answering.
"""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import Connection, insert, select, update

from backend.db import instant, now, rounds, runs, work_lock

QUIET = timedelta(minutes=5)
STOPPED_ANSWERING = "The agent stopped answering"
BUSY = "A dispatch, evaluation or round is already running: {what}"
WAITING = ("change_waiting", "recipe_waiting")  # rounds waiting for a handler


def heard_lately(started_at: str, heard_at: str | None) -> bool:
    """Whether the app started the work, or heard from the agent about it, in the
    last five minutes."""
    last = max(datetime.fromisoformat(t) for t in (started_at, heard_at) if t)
    return last > datetime.now(UTC) - QUIET


def stop_run(db: Connection, run_id: int, reason: str) -> None:
    """Stop a run that's running, with the reason."""
    db.execute(
        update(runs)
        .where(runs.c.run_id == run_id, runs.c.status == "running")
        .values(status="stopped", stop_reason=reason, finished_at=instant())
    )


def stop_round(db: Connection, round_id: int, reason: str) -> None:
    """Stop an open round with the reason, and the evaluation it's running."""
    db.execute(
        update(rounds)
        .where(rounds.c.round_id == round_id, rounds.c.status == "open")
        .values(
            status="stopped",
            stage="stopped",
            progress=None,
            proposal=None,
            stop_reason=reason,
            finished_at=now(),
        )
    )
    running = select(runs.c.run_id).where(
        runs.c.round_id == round_id, runs.c.status == "running"
    )
    for run_id in db.execute(running).scalars().all():
        stop_run(db, run_id, reason)


def take_the_lock(db: Connection) -> None:
    """Take work_lock's one row until the transaction ends."""
    if not db.execute(update(work_lock).values(taken_at=now())).rowcount:
        db.execute(insert(work_lock).values(lock_id=1, taken_at=now()))


def going(db: Connection, own_round: int | None) -> str | None:
    """The work going, if any, stopping work that went quiet; a round's own
    evaluations don't count against it."""
    working = select(rounds).where(
        rounds.c.status == "open", rounds.c.stage.not_in(WAITING)
    )
    for row in db.execute(working).mappings().all():
        if row["round_id"] == own_round:
            continue
        if heard_lately(row["started_at"], row["heard_at"]):
            return f"round {row['round_id']}"
        stop_round(db, row["round_id"], STOPPED_ANSWERING)
    running = select(runs).where(runs.c.status == "running", runs.c.round_id.is_(None))
    for run in db.execute(running).mappings().all():
        if heard_lately(run["started_at"], run["heard_at"]):
            return f"{run['kind']} {run['run_id']}"
        stop_run(db, run["run_id"], STOPPED_ANSWERING)
    return None


def claim_the_slot(db: Connection, own_round: int | None = None) -> None:
    """Take the lock, then refuse with a 409 that names the work going, if any."""
    take_the_lock(db)
    what = going(db, own_round)
    if what:
        raise HTTPException(409, BUSY.format(what=what))
