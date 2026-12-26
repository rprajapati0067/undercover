"""The backend's link to the agent's service: starting runs and resuming claims."""

import logging
import os
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.auth import SignedIn

router = APIRouter(prefix="/api")
AGENT_URL = "http://127.0.0.1:8002"
MAX_AGENTS = 25
logger = logging.getLogger(__name__)


class StartDispatch(BaseModel):
    concurrency: int = Field(ge=1, le=MAX_AGENTS)


class StartEvaluation(StartDispatch):
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


def agent_url() -> str:
    """Return the agent's service, from UNDERCOVER_AGENT or the default."""
    return os.getenv("UNDERCOVER_AGENT", AGENT_URL)


def resume(claim_id: str) -> None:
    """Ask the agent's service to pick a signed-off claim back up."""
    try:
        httpx.post(f"{agent_url()}/api/claims/{claim_id}/resume", timeout=5)
    except httpx.HTTPError as error:  # the sign-off stands; a dispatch picks it up
        logger.warning("Could not reach the agent for %s: %s", claim_id, error)


def start(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent's service to start a run, passing on its refusal."""
    try:
        response = httpx.post(f"{agent_url()}{path}", json=body, timeout=5)
    except httpx.TransportError as error:
        raise HTTPException(503, "The agent's service is not running") from error
    if response.status_code == httpx.codes.CONFLICT:
        raise HTTPException(response.status_code, response.json()["detail"])
    response.raise_for_status()
    return response.json()


@router.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, _: SignedIn) -> dict[str, Any]:
    """Start a dispatch of the queue with N claim agents at once."""
    return start("/api/dispatches", body.model_dump())


@router.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: StartEvaluation, _: SignedIn) -> dict[str, Any]:
    """Start an evaluation of a labelled set, whole or tiny, with N claim agents."""
    return start("/api/evaluations", body.model_dump())
