"""The agent's service: starts dispatches and picks claims back up after a sign-off."""

import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from agent import tracing
from agent.backend_api import call
from agent.checkpoint import checkpointer
from agent.dispatcher import dispatch, resuming
from agent.main import carry_on, model_settings

MAX_AGENTS = 25
BACKEND_WAIT = 60  # seconds to wait for the backend when both start together
busy = threading.Lock()  # one dispatch or evaluation at a time


def stop_runs() -> None:
    """Mark any run left running as stopped, once the backend is up."""
    for _ in range(BACKEND_WAIT):
        try:
            call("POST", "/api/runs/stop")
            return
        except httpx.TransportError:
            time.sleep(1)
    call("POST", "/api/runs/stop")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Stop runs a restart left behind, and connect the checkpointer at start."""
    stop_runs()
    checkpointer()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


class StartDispatch(BaseModel):
    concurrency: int = Field(ge=1, le=MAX_AGENTS)


class StartEvaluation(StartDispatch):
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


def carry_on_traced(claim_id: str) -> None:
    """Carry a claim on, tracing it in Langfuse; a dispatch skips it meanwhile."""
    resuming.add(claim_id)
    try:
        print(carry_on(claim_id, None), flush=True)
    finally:
        resuming.discard(claim_id)
    tracing.flush()


def run_in_background(body: dict[str, Any]) -> None:
    """Create the run through the backend, work it, then let the next one start."""
    try:
        name, effort = model_settings()
        run = call(
            "POST", "/api/runs", body | {"model": name, "reasoning_effort": effort}
        )
        for line in dispatch(run["run_id"], body["concurrency"]):
            print(line, flush=True)
    finally:
        busy.release()
        tracing.flush()


def begin(body: dict[str, Any], background: BackgroundTasks) -> dict[str, str]:
    """Start a run in the background, or refuse while one is going."""
    if not busy.acquire(blocking=False):
        raise HTTPException(409, "A dispatch or evaluation is already running")
    background.add_task(run_in_background, body)
    return {"status": "accepted"}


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
    """Carry a signed-off claim on from where the agent stopped, in the background."""
    background.add_task(carry_on_traced, claim_id)
    return {"status": "accepted"}
