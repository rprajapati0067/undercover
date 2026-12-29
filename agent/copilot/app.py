"""The Copilot as an AgentCore app of its own: one entrypoint, served the same way on
the laptop (npm run dev, port 8081) and on AgentCore Runtime.

The app sends each turn, and each answer to a confirmation, with the handler's
sign-in, which the app checks on everything the Copilot does, so there is no key to
ask for. Each operation answers at once and works the turn on a thread of its own,
registered as an async task, so a Runtime session lasts as long as the turn. Nothing
happens at import: it gets ready on its first request."""

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Annotated, Any, Literal

from bedrock_agentcore import BedrockAgentCoreApp
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.exceptions import HTTPException

from agent import tracing
from agent.checkpoint import checkpointer
from agent.copilot import graph as copilot_graph
from agent.copilot import memory as copilot_memory
from agent.copilot.tools import Context
from agent.ready import fetch, fetch_credentials, on_runtime, what_is_wrong

WANTED = ("OPENROUTER_API_KEY", "DATABASE_URL")  # all it fetches from Identity
logger = logging.getLogger(__name__)
app = BedrockAgentCoreApp()
getting_ready = threading.Lock()
ready = threading.Event()
conversations: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Health(Operation):
    operation: Literal["health"]


class Work(Operation):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9-]{33,100}$")
    turn_id: int
    sign_in: str = Field(min_length=1)
    model: str = Field(min_length=1)
    reasoning_effort: str = Field(min_length=1)


class Turn(Work):
    operation: Literal["turn"]
    question: str = Field(min_length=1)


class Answer(Work):
    operation: Literal["answer"]
    answer: Literal["sign_off", "cancel"]


Payload = TypeAdapter(
    Annotated[Health | Turn | Answer, Field(discriminator="operation")]
)


def get_ready() -> None:
    """Get ready once in this process, on its first request: on Runtime, fetch only
    the two credentials the Copilot needs; then open the checkpoint pool. A failure
    answers the request with the error, and the next request tries again."""
    with getting_ready:
        if ready.is_set():
            return
        if on_runtime():
            fetch_credentials(fetch, WANTED)
        checkpointer()
        ready.set()


def model_for(request: Work) -> BaseChatModel:
    """The model the app named for this turn."""
    return copilot_graph.chat_model(request.model, request.reasoning_effort)


def context_of(request: Work) -> Context:
    """What the turn knows and never saves: the sign-in among it."""
    return Context(
        sign_in=request.sign_in,
        turn_id=request.turn_id,
        conversation_id=request.conversation_id,
        model=request.model,
        reasoning_effort=request.reasoning_effort,
    )


def in_background(
    name: str, request: Work, work: Callable[[copilot_graph.Graph], None]
) -> None:
    """Register the turn as an async task, then work it on a thread of its own, one
    turn of a conversation at a time; a failure to build the Copilot fails the turn."""
    task = app.add_async_task(name)

    def run() -> None:
        try:
            with conversations[request.conversation_id]:
                try:
                    graph = copilot_graph.build(
                        model_for(request), checkpointer(), copilot_memory.store()
                    )
                except Exception as error:
                    logger.exception("Couldn't build the Copilot")
                    copilot_graph.fail(context_of(request), error)
                    return
                work(graph)
        finally:
            app.complete_async_task(task)
            tracing.flush()

    threading.Thread(target=run, name=name, daemon=True).start()


def turn(request: Turn) -> dict[str, Any]:
    """Work a turn: the handler's question."""
    in_background(
        "turn",
        request,
        lambda graph: copilot_graph.work_turn(
            graph, request.conversation_id, request.question, context_of(request)
        ),
    )
    return {"accepted": True}


def answer(request: Answer) -> dict[str, Any]:
    """Carry a paused turn on with the handler's answer to its confirmation."""
    in_background(
        "answer",
        request,
        lambda graph: copilot_graph.answer_turn(
            graph, request.conversation_id, request.answer, context_of(request)
        ),
    )
    return {"accepted": True}


OPERATIONS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "health": lambda _: {"healthy": True},
    "turn": turn,
    "answer": answer,
}


@app.entrypoint
def invoke(payload: Any) -> dict[str, Any]:
    """Take one payload: check it, get ready, and hand it to its operation."""
    try:
        request = Payload.validate_python(payload)
    except ValidationError as error:
        raise HTTPException(400, what_is_wrong(error)) from error
    get_ready()
    return OPERATIONS[request.operation](request)
