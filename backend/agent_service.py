"""The app's link to the agent, an AgentCore app: asking it to work the runs, rounds
and reviews the app has created, and to resume claims.

On the laptop the app posts each payload to the agent's /invocations with the agent's
key. When UNDERCOVER_AGENT_RUNTIME names the agent's runtime on AgentCore Runtime, it
calls the runtime through boto3 instead, in the app's own region, where AWS checks
the caller. Either way the agent answers at once: accepted, or refused with a reason.
"""

import json
import logging
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ConnectionError
from fastapi import HTTPException
from sqlalchemy import Connection

AGENT_URL = "http://127.0.0.1:8080"
COPILOT_URL = "http://127.0.0.1:8081"
MAX_AGENTS = 25
CONFLICT_TRIES = 4  # a session starting or stopping: the first try and 3 more
CONFLICT_WAIT = 1.5  # seconds between them
MAYBE = 504  # the answer when the agent may or may not have taken the work
TIMEOUT = 10  # seconds for the laptop's route
CONNECT, READ = 5, 20  # seconds for the Runtime route
NOT_TAKEN = "The {name} didn't take the work: {reason}"
MAYBE_TAKEN = (
    "The {name} may or may not have taken the work ({reason}). Reload the page to see"
    " whether it went through"
)
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Target:
    """Where the app sends work: the claim agent, with its key, or the Copilot, with
    only the handler's sign-in in the payload."""

    name: str
    address_setting: str
    address: str
    runtime_setting: str
    with_key: bool


AGENT = Target("agent", "UNDERCOVER_AGENT", AGENT_URL, "UNDERCOVER_AGENT_RUNTIME", True)
COPILOT = Target(
    "Copilot", "UNDERCOVER_COPILOT", COPILOT_URL, "UNDERCOVER_COPILOT_RUNTIME", False
)


class NotTaken(Exception):
    """The agent didn't take the work: nothing was sent, or it said no."""


class MaybeTaken(Exception):
    """The request went, but its answer didn't come back whole."""


def agent_url(target: Target = AGENT) -> str:
    """Return a target's address on the laptop, from its setting or the default."""
    return os.getenv(target.address_setting, target.address)


def invoke_locally(payload: dict[str, Any], target: Target = AGENT) -> dict[str, Any]:
    """Post the payload to the target's /invocations, with the agent's key for the
    agent and none for the Copilot."""
    headers = {}
    if target.with_key:
        headers["Authorization"] = f"Bearer {os.getenv('UNDERCOVER_API_KEY', '')}"
    try:
        response = httpx.post(
            f"{agent_url(target)}/invocations",
            json=payload,
            headers=headers,
            timeout=TIMEOUT,
        )
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise NotTaken(f"the {target.name} isn't running") from error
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


def conflict(error: ClientError) -> bool:
    """Whether Runtime was starting or stopping the session, so the call never
    reached the agent and is safe to send again."""
    return error.response.get("Error", {}).get("Code") == "ConflictException"


def send_to_runtime(arn: str, payload: dict[str, Any], session: str) -> Any:
    """Invoke a runtime in a session, trying again while the session is starting
    or stopping."""
    client = runtime_client()
    for tried in range(1, CONFLICT_TRIES + 1):
        try:
            return client.invoke_agent_runtime(
                agentRuntimeArn=arn,
                runtimeSessionId=session,
                payload=json.dumps(payload).encode(),
                contentType="application/json",
                accept="application/json",
            )
        except ClientError as error:
            if not conflict(error) or tried == CONFLICT_TRIES:
                raise
            time.sleep(CONFLICT_WAIT)
    raise AssertionError("unreachable")  # pragma: no cover


def invoke_on_runtime(
    arn: str, payload: dict[str, Any], session: str | None = None
) -> dict[str, Any]:
    """Invoke a runtime with the payload, in the session given, or else in a new
    session of its own."""
    try:
        answer = send_to_runtime(
            arn,
            payload,
            session or f"undercover-{uuid.uuid4()}",  # 47 characters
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


def invoke(
    payload: dict[str, Any], target: Target = AGENT, session: str | None = None
) -> dict[str, Any]:
    """Send a target one payload by the route this app uses, and return its answer:
    a refusal is a 409; work not taken is a 503 and maybe taken a 504."""
    arn = os.getenv(target.runtime_setting)
    try:
        answer = (
            invoke_on_runtime(arn, payload, session)
            if arn
            else invoke_locally(payload, target)
        )
    except NotTaken as error:
        detail = NOT_TAKEN.format(name=target.name, reason=error)
        raise HTTPException(503, detail) from error
    except MaybeTaken as error:
        detail = MAYBE_TAKEN.format(name=target.name, reason=error)
        raise HTTPException(MAYBE, detail) from error
    if "refused" in answer:
        raise HTTPException(409, answer["refused"])
    return answer


def ask(
    db: Connection,
    payload: dict[str, Any],
    undo: Callable[[str], None],
    target: Target = AGENT,
    session: str | None = None,
) -> dict[str, Any]:
    """Ask a target to work what this request has just committed. If it didn't take
    it, or refused it, undo it with the reason and commit that; if it may have taken
    it, change nothing."""
    try:
        return invoke(payload, target, session)
    except HTTPException as error:
        if error.status_code != MAYBE:
            undo(error.detail)
            db.commit()
        raise


def resume(claim_id: str) -> None:
    """Ask the agent to pick a claim back up after a handler's answer."""
    try:
        invoke({"operation": "resume_claim", "claim_id": claim_id})
    except HTTPException as error:  # the answer stands; a dispatch picks it up
        logger.warning("The agent didn't resume %s: %s", claim_id, error.detail)
