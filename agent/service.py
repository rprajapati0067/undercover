"""The agent's service: starts dispatches, evaluations and the improver's rounds,
and picks claims back up after a sign-off."""

import os
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import improver, tracing
from agent import improver_api as rounds
from agent.backend_api import BackendError, call
from agent.checkpoint import checkpointer
from agent.dispatcher import dispatch
from agent.heartbeat import heartbeat
from agent.main import carry_on, paused, take

MAX_AGENTS = 25
BACKEND_WAIT = 60  # seconds to wait for the backend when both start together
busy = threading.Lock()  # one dispatch, evaluation or stretch of a round at a time


def stop_runs() -> None:
    """Mark any run left running as stopped, and any round left working, once the
    backend is up; a round waiting for a handler waits on."""
    for _ in range(BACKEND_WAIT):
        try:
            call("POST", "/api/runs/stop")
            return
        except httpx.TransportError:
            time.sleep(1)
    call("POST", "/api/runs/stop")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to start without the agent's API key; then stop runs a restart left
    behind, and connect the checkpointer."""
    if not os.getenv("UNDERCOVER_API_KEY"):
        raise RuntimeError(
            "UNDERCOVER_API_KEY is missing from .env: the agent's service needs it "
            "to reach the backend"
        )
    stop_runs()
    checkpointer()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


class StartDispatch(BaseModel):
    concurrency: int = Field(ge=1, le=MAX_AGENTS)


class StartEvaluation(StartDispatch):
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


class StartRound(BaseModel):
    handler_id: str


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str
    handler_id: str


def carry_on_traced(claim_id: str) -> None:
    """Resume a paused claim, taking it first if it was sent back, and tell the app
    every minute while it works, so a dispatch leaves it alone; traced in Langfuse."""
    if call("GET", f"/api/claims/{claim_id}")["status"] == "sent_back":
        refused = take(claim_id, None)
        if refused:
            print(refused, flush=True)
            return
    with heartbeat(f"/api/claims/{claim_id}/heard"):
        print(carry_on(claim_id, None, current=True), flush=True)
    tracing.flush()


def run_in_background(body: dict[str, Any]) -> None:
    """Create the run through the backend, work it, then let the next one start."""
    try:
        run = call("POST", "/api/runs", body | {"version": None, "round_id": None})
        for line in dispatch(run["run_id"], body["concurrency"]):
            print(line, flush=True)
    finally:
        busy.release()
        tracing.flush()


def take_the_lock() -> None:
    """Hold the lock for a run or a round's stretch, or refuse while one is going."""
    if not busy.acquire(blocking=False):
        raise HTTPException(409, "A dispatch, evaluation or round is already running")


def begin(body: dict[str, Any], background: BackgroundTasks) -> dict[str, str]:
    """Start a run in the background, or refuse while one is going."""
    take_the_lock()
    background.add_task(run_in_background, body)
    return {"status": "accepted"}


def stretch_in_background(work: Callable[..., str], *args: Any) -> None:
    """Run a stretch of a round, then let the next run or stretch start."""
    try:
        print(work(*args), flush=True)
    finally:
        busy.release()
        tracing.flush()


def refused(error: BackendError) -> HTTPException:
    """Pass on the backend's refusal, having let go of the lock."""
    busy.release()
    return HTTPException(409, str(error))


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/api/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, background: BackgroundTasks) -> dict[str, str]:
    """Start a dispatch of the queue with N claim agents at once."""
    run = {"kind": "dispatch", "set_name": None, "tiny": False}
    return begin(run | body.model_dump(), background)


@app.post("/api/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(
    body: StartEvaluation, background: BackgroundTasks
) -> dict[str, str]:
    """Start an evaluation of a labelled set, whole or tiny, with N claim agents."""
    return begin({"kind": "evaluation"} | body.model_dump(), background)


@app.post("/api/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, background: BackgroundTasks) -> dict[str, str]:
    """Resume a paused claim with the handler's answer, in the background."""
    if not paused(claim_id):
        raise HTTPException(409, f"{claim_id} isn't paused for a handler's answer")
    background.add_task(carry_on_traced, claim_id)
    return {"status": "accepted"}


@app.post("/api/rounds", operation_id="start_round", status_code=202)
def start_round(body: StartRound, background: BackgroundTasks) -> dict[str, Any]:
    """Start a round of improvement: its first evaluations, then the improver."""
    take_the_lock()
    try:
        row = rounds.create_round(body.handler_id)
    except BackendError as error:
        raise refused(error) from error
    background.add_task(stretch_in_background, improver.first_stretch, row["round_id"])
    return {"status": "accepted", "round_id": row["round_id"]}


@app.post(
    "/api/rounds/{round_id}/review", operation_id="review_proposal", status_code=202
)
def review_proposal(
    round_id: int, body: Review, background: BackgroundTasks
) -> dict[str, str]:
    """Record a handler's review of a proposal and carry the round on with it."""
    take_the_lock()
    try:
        rounds.record_review(round_id, body.model_dump())
    except BackendError as error:
        raise refused(error) from error
    background.add_task(
        stretch_in_background, improver.resume, round_id, body.model_dump()
    )
    return {"status": "accepted"}
