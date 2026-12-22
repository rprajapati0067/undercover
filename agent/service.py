"""The agent's service: picks a claim back up as soon as a handler signs it off."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI

from agent import tracing
from agent.checkpoint import checkpointer
from agent.queue_agent import carry_on


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Connect the checkpointer at start, so the first sign-off doesn't wait for it."""
    checkpointer()
    yield


app = FastAPI(title="UnderCover Agent", lifespan=lifespan)


def carry_on_traced(claim_id: str) -> None:
    """Carry a claim on and send its traces to Langfuse."""
    print(carry_on(claim_id), flush=True)
    tracing.flush()


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the agent's service is running."""
    return {"status": "ok"}


@app.post("/api/claims/{claim_id}/resume", operation_id="resume_claim", status_code=202)
def resume_claim(claim_id: str, background: BackgroundTasks) -> dict[str, str]:
    """Carry a signed-off claim on from where the agent stopped, in the background."""
    background.add_task(carry_on_traced, claim_id)
    return {"status": "accepted"}
