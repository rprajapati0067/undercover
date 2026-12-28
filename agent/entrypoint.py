"""The agent as an AgentCore app: one entrypoint for every operation, served the same
way on the laptop (npm run dev, port 8080) and on AgentCore Runtime.

Each payload names an operation and carries its inputs. Each operation checks what it
must, answers at once, and does its work on a thread of its own, registered with the
AgentCore app as an async task, so /ping says HealthyBusy while work is going and a
Runtime session lasts as long as its work. Nothing happens at import: the agent gets
ready on its first request, since on Runtime every session starts from one snapshot.
"""

import logging
import os
import random
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

import httpx
from bedrock_agentcore import BedrockAgentCoreApp
from bedrock_agentcore.identity.auth import requires_api_key
from bedrock_agentcore.runtime.context import RequestContext
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import improver, tracing
from agent import improver_api as rounds
from agent.backend_api import BackendError, call
from agent.checkpoint import checkpointer
from agent.dispatcher import dispatch
from agent.heartbeat import heartbeat
from agent.main import carry_on, paused, take

MAX_AGENTS = 25
BACKEND_WAIT = 60  # seconds to wait for the backend when both start together
CREDENTIAL = re.compile(r"^AGENTCORE_CREDENTIAL_(.+)_NAME$")
logger = logging.getLogger(__name__)
app = BedrockAgentCoreApp()
busy = threading.Lock()  # one dispatch, evaluation or stretch of a round at a time
getting_ready = threading.Lock()
ready = threading.Event()


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Health(Operation):
    operation: Literal["health"]


class StartDispatch(Operation):
    operation: Literal["start_dispatch"]
    concurrency: int = Field(ge=1, le=MAX_AGENTS)


class StartEvaluation(Operation):
    operation: Literal["start_evaluation"]
    concurrency: int = Field(ge=1, le=MAX_AGENTS)
    set_name: Literal["evaluation", "held_out"]
    tiny: bool


class StartRound(Operation):
    operation: Literal["start_round"]
    handler_id: str


class ReviewProposal(Operation):
    operation: Literal["review_proposal"]
    round_id: int
    decision: Literal["approve", "reject"]
    reason: str
    handler_id: str


class ResumeClaim(Operation):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = TypeAdapter(
    Annotated[
        Health
        | StartDispatch
        | StartEvaluation
        | StartRound
        | ReviewProposal
        | ResumeClaim,
        Field(discriminator="operation"),
    ]
)


def credentials() -> dict[str, str]:
    """The settings the deployment fetches from AgentCore Identity: each setting's
    name, with the name of its credential provider."""
    return {
        found[1]: value
        for name, value in os.environ.items()
        if (found := CREDENTIAL.match(name))
    }


def on_runtime() -> bool:
    """Whether the agent runs on AgentCore Runtime, which gives it its credentials."""
    return bool(credentials())


def fetch(provider: str) -> str:
    """Fetch one credential's value from AgentCore Identity, while handling a request,
    whose token Identity needs."""
    return requires_api_key(provider_name=provider)(lambda api_key: api_key)()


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


def get_ready() -> None:
    """Get ready once in this process, on its first request: on Runtime, reseed the
    random numbers and fetch the credentials; then check for the agent's key, open
    the checkpoint pool, and stop runs a restart left behind. A failure answers the
    request with the error, and the next request tries again."""
    with getting_ready:
        if ready.is_set():
            return
        if on_runtime():
            random.seed()
            for name, provider in credentials().items():
                os.environ[name] = fetch(provider)
        if not os.getenv("UNDERCOVER_API_KEY"):
            raise RuntimeError(
                "UNDERCOVER_API_KEY is missing: the agent needs it to reach the app"
            )
        checkpointer()
        stop_runs()
        ready.set()


def check_key(context: RequestContext | None) -> None:
    """Off Runtime, refuse a request without the agent's key; on Runtime, AWS has
    checked the caller before the request arrives."""
    headers = (context.request_headers if context else None) or {}
    given = headers.get("Authorization", "").removeprefix("Bearer ")
    expected = os.getenv("UNDERCOVER_API_KEY", "")
    if not (expected and secrets.compare_digest(given.encode(), expected.encode())):
        raise HTTPException(401, "The agent's key is missing or wrong")


def in_background(name: str, work: Callable[[], str]) -> dict[str, bool]:
    """Register the work as an async task, then do it on a thread of its own, and
    complete the task however the work ends."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            print(work(), flush=True)
        except Exception:
            logger.exception("The agent's %s failed", name)
        finally:
            app.complete_async_task(task)
            tracing.flush()

    threading.Thread(target=run, name=name, daemon=True).start()
    return {"accepted": True}


def refused(reason: str) -> dict[str, str]:
    """Refuse the work, with the reason."""
    return {"refused": reason}


def holding_the_lock(work: Callable[[], str]) -> Callable[[], str]:
    """Work that lets the next run or stretch start once it ends."""

    def run() -> str:
        try:
            return work()
        finally:
            busy.release()

    return run


def start_run(body: dict[str, Any]) -> dict[str, Any]:
    """Start a run in the background, or refuse while one is going."""
    if not busy.acquire(blocking=False):
        return refused("A dispatch, evaluation or round is already running")

    def work() -> str:
        run = call("POST", "/api/runs", body | {"version": None, "round_id": None})
        return "\n".join(dispatch(run["run_id"], body["concurrency"]))

    return in_background(body["kind"], holding_the_lock(work))


def start_dispatch(request: StartDispatch) -> dict[str, Any]:
    """Start a dispatch of the queue with N claim agents at once."""
    body = {"kind": "dispatch", "set_name": None, "tiny": False}
    return start_run(body | {"concurrency": request.concurrency})


def start_evaluation(request: StartEvaluation) -> dict[str, Any]:
    """Start an evaluation of a labelled set, whole or tiny, with N claim agents."""
    return start_run({"kind": "evaluation"} | request.model_dump(exclude={"operation"}))


def start_round(request: StartRound) -> dict[str, Any]:
    """Start a round of improvement: its first evaluations, then the improver."""
    if not busy.acquire(blocking=False):
        return refused("A dispatch, evaluation or round is already running")
    try:
        row = rounds.create_round(request.handler_id)
    except BackendError as error:
        busy.release()
        return refused(str(error))
    work = holding_the_lock(lambda: improver.first_stretch(row["round_id"]))
    return in_background("round", work)


def review_proposal(request: ReviewProposal) -> dict[str, Any]:
    """Record a handler's review of a proposal and carry the round on with it."""
    if not busy.acquire(blocking=False):
        return refused("A dispatch, evaluation or round is already running")
    review = request.model_dump(exclude={"operation", "round_id"})
    try:
        rounds.record_review(request.round_id, review)
    except BackendError as error:
        busy.release()
        return refused(str(error))
    work = holding_the_lock(lambda: improver.resume(request.round_id, review))
    return in_background("review", work)


def resume(claim_id: str) -> str:
    """Resume a paused claim, taking it first if it was sent back, and tell the app
    every minute while it works, so a dispatch leaves it alone."""
    if call("GET", f"/api/claims/{claim_id}")["status"] == "sent_back":
        not_taken = take(claim_id, None)
        if not_taken:
            return not_taken
    with heartbeat(f"/api/claims/{claim_id}/heard"):
        return carry_on(claim_id, None, current=True)


def resume_claim(request: ResumeClaim) -> dict[str, Any]:
    """Resume a paused claim with the handler's answer, in the background."""
    if not paused(request.claim_id):
        return refused(f"{request.claim_id} isn't paused for a handler's answer")
    return in_background("resume", lambda: resume(request.claim_id))


OPERATIONS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "health": lambda _: {"healthy": True},
    "start_dispatch": start_dispatch,
    "start_evaluation": start_evaluation,
    "start_round": start_round,
    "review_proposal": review_proposal,
    "resume_claim": resume_claim,
}


def what_is_wrong(error: ValidationError) -> str:
    """A payload's problems in one line."""
    return "; ".join(
        f"{'.'.join(str(part) for part in problem['loc'][1:]) or 'operation'}: "
        f"{problem['msg']}"
        for problem in error.errors()
    )


@app.entrypoint
def invoke(payload: Any, context: RequestContext | None = None) -> dict[str, Any]:
    """Take one payload: check the key off Runtime, check the payload, get ready, and
    hand it to its operation."""
    if not on_runtime() and payload_operation(payload) != "health":
        check_key(context)
    try:
        request = Payload.validate_python(payload)
    except ValidationError as error:
        raise HTTPException(400, what_is_wrong(error)) from error
    get_ready()
    return OPERATIONS[request.operation](request)


def payload_operation(payload: Any) -> Any:
    """The operation a payload names, if it names one."""
    return payload.get("operation") if isinstance(payload, dict) else None
