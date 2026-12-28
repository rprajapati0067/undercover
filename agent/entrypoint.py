"""The agent as an AgentCore app: one entrypoint for every operation, served the same
way on the laptop (npm run dev, port 8080) and on AgentCore Runtime.

Each payload names an operation and carries its inputs. The app creates the runs,
rounds and reviews, and keeps one at a time; the agent works them by id. Each
operation checks what it must, answers at once, and does its work on a thread of its
own, registered with the AgentCore app as an async task, so /ping says HealthyBusy
while work is going and a Runtime session lasts as long as its work. Nothing happens
at import: the agent gets ready on its first request, since on Runtime every session
starts from one snapshot.
"""

import logging
import os
import random
import re
import secrets
import threading
from collections.abc import Callable
from typing import Annotated, Any, Literal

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
from agent.main import carry_on, error_text, paused, take

CREDENTIAL = re.compile(r"^AGENTCORE_CREDENTIAL_(.+)_NAME$")
logger = logging.getLogger(__name__)
app = BedrockAgentCoreApp()
getting_ready = threading.Lock()
ready = threading.Event()


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Health(Operation):
    operation: Literal["health"]


class WorkRun(Operation):
    operation: Literal["work_run"]
    run_id: int


class WorkRound(Operation):
    operation: Literal["work_round"]
    round_id: int


class CarryRoundOn(Operation):
    operation: Literal["carry_round_on"]
    round_id: int
    proposal_id: int  # the proposal's number in the round


class ResumeClaim(Operation):
    operation: Literal["resume_claim"]
    claim_id: str


Payload = TypeAdapter(
    Annotated[
        Health | WorkRun | WorkRound | CarryRoundOn | ResumeClaim,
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


def get_ready() -> None:
    """Get ready once in this process, on its first request: on Runtime, reseed the
    random numbers and fetch the credentials; then check for the agent's key and
    open the checkpoint pool. A failure answers the request with the error, and the
    next request tries again."""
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
        ready.set()


def check_key(context: RequestContext | None) -> None:
    """Off Runtime, refuse a request without the agent's key; on Runtime, AWS has
    checked the caller before the request arrives."""
    headers = (context.request_headers if context else None) or {}
    given = headers.get("Authorization", "").removeprefix("Bearer ")
    expected = os.getenv("UNDERCOVER_API_KEY", "")
    if not (expected and secrets.compare_digest(given.encode(), expected.encode())):
        raise HTTPException(401, "The agent's key is missing or wrong")


def in_background(
    name: str, work: Callable[[], str], heard: str, failed: str | None = None
) -> dict[str, bool]:
    """Register the work as an async task, then do it on a thread of its own, telling
    the app every minute at heard that it's working. If the work fails, tell the app
    at failed, so it stops that work only; complete the task however it ends."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            with heartbeat(heard):
                print(work(), flush=True)
        except Exception as error:
            logger.exception("The agent's %s failed", name)
            if failed:
                reason = f"The agent's work failed: {error_text(error)}"
                call("POST", failed, {"reason": reason})
        finally:
            app.complete_async_task(task)
            tracing.flush()

    threading.Thread(target=run, name=name, daemon=True).start()
    return {"accepted": True}


def refused(reason: str) -> dict[str, str]:
    """Refuse the work, with the reason."""
    return {"refused": reason}


def work_run(request: WorkRun) -> dict[str, Any]:
    """Work a dispatch or an evaluation the app has created, if it's running."""
    run_id = request.run_id
    run = call("GET", f"/api/runs/{run_id}")
    if run["status"] != "running":
        return refused(f"Run {run_id} isn't running")
    path = f"/api/runs/{run_id}"
    return in_background(
        run["kind"],
        lambda: "\n".join(dispatch(run_id, run["concurrency"])),
        f"{path}/heard",
        f"{path}/fail",
    )


def open_round(round_id: int) -> dict[str, Any] | None:
    """The round, if it's open."""
    row = rounds.get_round(round_id)
    return row if row["status"] == "open" else None


def work_round(request: WorkRound) -> dict[str, Any]:
    """Work a round the app has created: its first evaluations, then the improver."""
    round_id = request.round_id
    if not open_round(round_id):
        return refused(f"Round {round_id} isn't open")
    path = f"/api/improver/rounds/{round_id}"
    return in_background(
        "round",
        lambda: improver.first_stretch(round_id),
        f"{path}/heard",
        f"{path}/fail",
    )


def carry_round_on(request: CarryRoundOn) -> dict[str, Any]:
    """Carry a round on with the handler's review of its proposal, read from the app."""
    round_id, number = request.round_id, request.proposal_id
    row = open_round(round_id)
    if not row or row["stage"] != "improver_working":
        return refused(f"Round {round_id} isn't working on a review")
    if len(row["reviews"]) != number:
        return refused(f"Proposal {number} isn't round {round_id}'s latest review")
    review = {k: row["reviews"][number - 1][k] for k in ("decision", "reason")}
    path = f"/api/improver/rounds/{round_id}"
    return in_background(
        "review",
        lambda: improver.resume(round_id, review),
        f"{path}/heard",
        f"{path}/fail",
    )


def resume(claim_id: str) -> str:
    """Resume a paused claim, taking it first if it was sent back, and tell the app
    every minute while it works, so a dispatch leaves it alone."""
    if call("GET", f"/api/claims/{claim_id}")["status"] == "sent_back":
        not_taken = take(claim_id, None)
        if not_taken:
            return not_taken
    return carry_on(claim_id, None, current=True)


def resume_claim(request: ResumeClaim) -> dict[str, Any]:
    """Resume a paused claim with the handler's answer, in the background."""
    if not paused(request.claim_id):
        return refused(f"{request.claim_id} isn't paused for a handler's answer")
    claim_id = request.claim_id
    return in_background(
        "resume", lambda: resume(claim_id), f"/api/claims/{claim_id}/heard"
    )


OPERATIONS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "health": lambda _: {"healthy": True},
    "work_run": work_run,
    "work_round": work_round,
    "carry_round_on": carry_round_on,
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
    hand it to its operation; one the app refuses to say about is refused."""
    if not on_runtime() and payload_operation(payload) != "health":
        check_key(context)
    try:
        request = Payload.validate_python(payload)
    except ValidationError as error:
        raise HTTPException(400, what_is_wrong(error)) from error
    get_ready()
    try:
        return OPERATIONS[request.operation](request)
    except BackendError as error:
        return refused(str(error))


def payload_operation(payload: Any) -> Any:
    """The operation a payload names, if it names one."""
    return payload.get("operation") if isinstance(payload, dict) else None
