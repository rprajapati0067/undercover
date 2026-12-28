"""The app's link to the agent, an AgentCore app: starting runs and rounds, and
resuming claims.

On the laptop the app posts each payload to the agent's /invocations with the agent's
key. When UNDERCOVER_AGENT_RUNTIME names the agent's runtime on AgentCore Runtime, it
calls the runtime through boto3 instead, in the app's own region, where AWS checks
the caller. Either way the agent answers at once: accepted, or refused with a reason.
"""

import json
import logging
import os
import uuid
from typing import Any, Literal

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectionError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.auth import SignedIn

router = APIRouter(prefix="/api")
AGENT_URL = "http://127.0.0.1:8080"
MAX_AGENTS = 25
TIMEOUT = 10  # seconds for the laptop's route
CONNECT, READ = 5, 20  # seconds for the Runtime route
NOT_TAKEN = "The agent didn't take the work: {reason}"
MAYBE_TAKEN = (
    "The agent may or may not have taken the work ({reason}). Reload the page to see"
    " whether it went through"
)
logger = logging.getLogger(__name__)


class StartDispatch(BaseModel):
    concurrency: int = Field(ge=1, le=MAX_AGENTS)


class StartEvaluation(StartDispatch):
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


class NotTaken(Exception):
    """The agent didn't take the work: nothing was sent, or it said no."""


class MaybeTaken(Exception):
    """The request went, but its answer didn't come back whole."""


def agent_url() -> str:
    """Return the agent's address on the laptop: UNDERCOVER_AGENT, or the default."""
    return os.getenv("UNDERCOVER_AGENT", AGENT_URL)


def invoke_locally(payload: dict[str, Any]) -> dict[str, Any]:
    """Post the payload to the agent's /invocations, with the agent's key."""
    key = os.getenv("UNDERCOVER_API_KEY", "")
    try:
        response = httpx.post(
            f"{agent_url()}/invocations",
            json=payload,
            headers={"Authorization": f"Bearer {key}"},
            timeout=TIMEOUT,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise NotTaken("the agent isn't running") from error
    except httpx.TransportError as error:
        raise MaybeTaken(type(error).__name__) from error
    if response.is_error:
        raise NotTaken(f"it answered {response.status_code}: {response.text[:200]}")
    try:
        return response.json()
    except ValueError as error:
        raise MaybeTaken("its answer was cut off") from error


def runtime_client() -> Any:
    """A client for AgentCore Runtime in the app's own region: one attempt, five
    seconds to connect and twenty to read."""
    config = Config(
        connect_timeout=CONNECT,
        read_timeout=READ,
        retries={"max_attempts": 1, "mode": "standard"},
    )
    return boto3.client("bedrock-agentcore", config=config)


def invoke_on_runtime(arn: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Invoke the agent's runtime with the payload, in a new session of its own."""
    try:
        answer = runtime_client().invoke_agent_runtime(
            agentRuntimeArn=arn,
            runtimeSessionId=f"undercover-{uuid.uuid4()}",  # 47 characters
            payload=json.dumps(payload).encode(),
            contentType="application/json",
            accept="application/json",
        )
    except ConnectionError as error:
        raise NotTaken("AgentCore Runtime couldn't be reached") from error
    except ClientError as error:
        raise NotTaken(error.response.get("Error", {}).get("Message", "")) from error
    except BotoCoreError as error:
        raise MaybeTaken(type(error).__name__) from error
    try:
        return json.loads(answer["response"].read())
    except (BotoCoreError, ValueError) as error:
        raise MaybeTaken("its answer was cut off") from error


def invoke(payload: dict[str, Any]) -> dict[str, Any]:
    """Send the agent one payload by the route this app uses, and return its answer:
    a refusal is a 409; work not taken is a 503 and maybe taken a 504."""
    arn = os.getenv("UNDERCOVER_AGENT_RUNTIME")
    try:
        answer = invoke_on_runtime(arn, payload) if arn else invoke_locally(payload)
    except NotTaken as error:
        raise HTTPException(503, NOT_TAKEN.format(reason=error)) from error
    except MaybeTaken as error:
        raise HTTPException(504, MAYBE_TAKEN.format(reason=error)) from error
    if "refused" in answer:
        raise HTTPException(409, answer["refused"])
    return answer


def resume(claim_id: str) -> None:
    """Ask the agent to pick a claim back up after a handler's answer."""
    try:
        invoke({"operation": "resume_claim", "claim_id": claim_id})
    except HTTPException as error:  # the answer stands; a dispatch picks it up
        logger.warning("The agent didn't resume %s: %s", claim_id, error.detail)


def start(operation: str, body: dict[str, Any]) -> dict[str, Any]:
    """Ask the agent to start work, passing on its refusal."""
    return invoke({"operation": operation} | body)


@router.post("/dispatches", operation_id="start_dispatch", status_code=202)
def start_dispatch(body: StartDispatch, _: SignedIn) -> dict[str, Any]:
    """Start a dispatch of the queue with N claim agents at once."""
    return start("start_dispatch", body.model_dump())


@router.post("/evaluations", operation_id="start_evaluation", status_code=202)
def start_evaluation(body: StartEvaluation, _: SignedIn) -> dict[str, Any]:
    """Start an evaluation of a labelled set, whole or tiny, with N claim agents."""
    return start("start_evaluation", body.model_dump())
