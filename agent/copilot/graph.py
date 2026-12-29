"""The Copilot's graph, written by hand: who is signed in, a node that calls the
model, LangGraph's ToolNode, and the loop between them. A sign-off is checked in
code and waits for the handler in a node of its own, which holds only the
interrupt, so resuming it repeats nothing that came before."""

import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.tool import ToolCall
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt
from pydantic import SecretStr

from agent.backend_api import BackendError, call
from agent.copilot import memory as copilot_memory
from agent.copilot import tools as copilot_tools
from agent.copilot import work
from agent.copilot.tools import SIGN_OFF, Context
from agent.main import MODEL_TIMEOUT, NO_EFFORT, OPENROUTER_BASE_URL, error_text

INSTRUCTIONS = Path(__file__).with_name("instructions.md")
MAX_MODEL_CALLS = 25
RECURSION_LIMIT = 120
AT_THE_LIMIT = (
    "I've reached the most work I can do in one turn (25 model calls) without a"
    " full answer. Ask me again, perhaps a narrower question, and I'll carry on."
)
CANCELLED = (
    "The handler pressed Cancel: nothing was signed off or paid. Tell them you"
    " haven't signed it off, and ask what they'd like instead."
)
ON_ITS_OWN = "Not run: ask for a sign-off on its own, then for this."
NOT_RUN = "Not run: the turn this was asked in ended first."
logger = logging.getLogger(__name__)


class State(TypedDict):
    """A conversation's saved state: its messages, and this turn's handler, model
    calls and cost, and any sign-off waiting for the handler. Never the sign-in."""

    messages: Annotated[list[AnyMessage], add_messages]
    handler: dict[str, Any] | None
    model_calls: int
    cost: float
    pending: dict[str, Any] | None  # the sign-off waiting: its card and its call
    memories: list[str]  # what the memory holds that bears on this turn


def chat_model(name: str, effort: str) -> ChatOpenAI:
    """The model the app named, through OpenRouter, as the claim agent's is."""
    return ChatOpenAI(
        model=name,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == NO_EFFORT else effort,
        timeout=MODEL_TIMEOUT,
        max_retries=2,
    )


def as_handler(runtime: Runtime[Context], method: str, path: str, body: Any = None):
    """Call the app with the handler's sign-in."""
    return call(method, path, body, sign_in=runtime.context.sign_in)


def start_step(
    runtime: Runtime[Context], name: str, args: dict[str, Any]
) -> tuple[int, float]:
    """Record a step as it starts, for the sidebar, and give its id and start."""
    step = {
        "tool": name,
        "kind": copilot_tools.kind(name),
        "main_input": copilot_tools.main_input(args),
        "asked": json.dumps(args),
    }
    turn = runtime.context.turn_id
    answer = as_handler(runtime, "POST", f"/api/copilot/turns/{turn}/steps", step)
    return answer["step_id"], time.monotonic()


def finish_step(
    runtime: Runtime[Context],
    step: tuple[int, float],
    state: str,
    answer: str,
    found: dict[str, Any] | None = None,
) -> None:
    """Record how a step ended, with what came back and its seconds."""
    step_id, began = step
    body = {
        "state": state,
        "answer": answer,
        "source": found,
        "seconds": round(time.monotonic() - began, 2),
    }
    as_handler(runtime, "POST", f"/api/copilot/steps/{step_id}/finish", body)


def recorded(request: ToolCallRequest, handler: Callable[..., Any]) -> Any:
    """Run one tool call as a step card: started, then done, refused (the app or
    the context layer said no) or failed, each answer passed to the model."""
    runtime: Any = request.runtime
    name, args = request.tool_call["name"], request.tool_call["args"]
    step = start_step(runtime, name, args)
    try:
        result = handler(request)
    except Exception as error:  # the model reads the reason and carries on
        refused = type(error).__name__ in ("Refused", "GatewayRefused", "BackendError")
        state = "refused" if refused else "failed"
        reason = str(error) if refused else error_text(error)
        finish_step(runtime, step, state, reason)
        content = f"{state.capitalize()}: {reason}"
        return ToolMessage(content, tool_call_id=request.tool_call["id"], name=name)
    answer = str(result.content) if isinstance(result, ToolMessage) else str(result)
    found = copilot_tools.source(name, args, answer)
    finish_step(runtime, step, "done", answer, found)
    return result


def unanswered(messages: list[AnyMessage]) -> list[ToolMessage]:
    """Answers for the tool calls an earlier turn left without one, so the model
    is never sent a call with no answer."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    return [
        ToolMessage(NOT_RUN, tool_call_id=c["id"], name=c["name"])
        for m in messages
        if isinstance(m, AIMessage)
        for c in m.tool_calls
        if c["id"] not in answered
    ]


def instructions(handler: dict[str, Any], memories: list[str]) -> str:
    """The Copilot's instructions, with who it works for this turn and what it
    remembers about them."""
    may = "can" if handler["can_approve_over_limit"] else "can't"
    text = (
        INSTRUCTIONS.read_text()
        + "\n\n## Who you work for\n\n"
        + f"{handler['name']} ({handler['handler_id']}), who {may} sign off payouts"
        + " over the approval limit."
    )
    if memories:
        text += (
            "\n\n## What you remember about them\n\nFrom earlier conversations;"
            " follow their preferences.\n\n" + "\n".join(f"- {m}" for m in memories)
        )
    return text


def who(state: State, runtime: Runtime[Context]) -> dict[str, Any]:
    """Ask the app who is signed in, and start the turn's counts afresh. Any tool
    call an earlier turn left unanswered gets its answer before the new question."""
    try:
        handler = as_handler(runtime, "GET", "/api/me")
    except BackendError:
        return {"handler": None}
    repairs = unanswered(state["messages"][:-1])
    question = state["messages"][-1]
    moved: list[Any] = []
    if repairs:
        moved = [
            RemoveMessage(id=str(question.id)),
            *repairs,
            question.model_copy(update={"id": None}),
        ]
    return {
        "handler": handler,
        "model_calls": 0,
        "cost": 0.0,
        "pending": None,
        "messages": moved,
    }


def after_who(state: State) -> str:
    """What the Copilot remembers, or the end when the app didn't accept the
    sign-in."""
    return "remember" if state["handler"] else END


def question_of(state: State) -> str:
    """The handler's message this turn."""
    asked = next(m for m in reversed(state["messages"]) if isinstance(m, HumanMessage))
    return asked.text


def remember(state: State, runtime: Runtime[Context]) -> dict[str, Any]:
    """Look up what the memory holds about the handler that bears on their message,
    as a card; with no memory, nothing, and with memory away, a failed card."""
    if runtime.store is None:
        return {"memories": []}
    handler_id = (state["handler"] or {})["handler_id"]
    message = question_of(state)
    step = start_step(runtime, "recall", {"message": message})
    try:
        found = copilot_memory.recall(runtime.store, handler_id, message)
    except copilot_memory.UNREACHABLE as error:
        finish_step(runtime, step, "failed", f"Memory can't be reached: {error}")
        return {"memories": []}
    finish_step(runtime, step, "done", json.dumps(found))
    return {"memories": found}


def model_node(bound: Runnable) -> Any:
    """The node that calls the model, at most 25 times a turn."""

    def call_model(state: State) -> dict[str, Any]:
        """Call the model with the instructions and the conversation."""
        calls = state.get("model_calls", 0)
        if calls >= MAX_MODEL_CALLS:
            return {"messages": [AIMessage(AT_THE_LIMIT)]}
        system = SystemMessage(
            instructions(state["handler"] or {}, state.get("memories") or [])
        )
        reply = bound.invoke([system, *state["messages"]])
        usage = reply.response_metadata.get("token_usage") or {}
        return {
            "messages": [reply],
            "model_calls": calls + 1,
            "cost": state.get("cost", 0.0) + float(usage.get("cost") or 0.0),
        }

    return call_model


def tool_calls(state: State) -> list[ToolCall]:
    """The tool calls in the latest message, if it's the model's."""
    last = state["messages"][-1]
    return last.tool_calls if isinstance(last, AIMessage) else []


def after_model(state: State) -> str:
    """A sign-off goes to its check in code, other calls to the tools, and an
    answer to the finish."""
    calls = tool_calls(state)
    if any(c["name"] == SIGN_OFF for c in calls):
        return "check_sign_off"
    return "tools" if calls else "finish"


def check_sign_off(state: State, runtime: Runtime[Context]) -> dict[str, Any]:
    """Check in code that the handler may sign off this claim; if so, read the
    card from the app, else give the model the refusal."""
    calls = tool_calls(state)
    others = [
        ToolMessage(ON_ITS_OWN, tool_call_id=c["id"], name=c["name"])
        for c in calls
        if c["name"] != SIGN_OFF
    ]
    asked = next(c for c in calls if c["name"] == SIGN_OFF)
    claim_id = str(asked["args"].get("claim_id", ""))
    step = start_step(runtime, SIGN_OFF, {"claim_id": claim_id})
    refusal, card = sign_off_refusal(runtime, state["handler"] or {}, claim_id)
    if refusal:
        finish_step(runtime, step, "refused", refusal)
        answer = ToolMessage(
            f"Refused: {refusal}", tool_call_id=asked["id"], name=SIGN_OFF
        )
        return {"messages": [*others, answer], "pending": None}
    finish_step(runtime, step, "done", "Waiting for the handler to confirm")
    return {"messages": others, "pending": {"card": card, "call": asked["id"]}}


def after_check(state: State) -> str:
    """The confirmation, or back to the model with the refusal."""
    return "confirm" if state["pending"] else "model"


def confirm(state: State, runtime: Runtime[Context]) -> dict[str, Any]:
    """Wait for the handler's answer to the card, then sign off as them, or don't.
    It holds only the interrupt and what follows it, as LangGraph runs it again from
    the top when it resumes."""
    pending = state["pending"] or {}
    answer = interrupt(pending["card"])
    claim_id = pending["card"]["claim_id"]
    content = signed_off(runtime, claim_id) if answer == "sign_off" else CANCELLED
    message = ToolMessage(content, tool_call_id=pending["call"], name=SIGN_OFF)
    return {"messages": [message], "pending": None}


def finish(state: State, runtime: Runtime[Context]) -> dict[str, Any]:
    """Tell the app the answer, with the turn's model calls and their cost."""
    last = state["messages"][-1]
    body = {
        "answer": last.text if isinstance(last, AIMessage) else str(last.content),
        "model_calls": state.get("model_calls", 0),
        "cost": round(state.get("cost", 0.0), 6),
    }
    turn = runtime.context.turn_id
    as_handler(runtime, "POST", f"/api/copilot/turns/{turn}/end", body)
    if runtime.store is not None:  # the message and the answer, and nothing else
        handler_id = (state["handler"] or {})["handler_id"]
        conversation = runtime.context.conversation_id
        copilot_memory.keep(
            runtime.store, handler_id, conversation, question_of(state), body["answer"]
        )
    return {}


Graph = CompiledStateGraph[State, Context, State, State]


def build(
    model: BaseChatModel,
    checkpointer: BaseCheckpointSaver,
    store: BaseStore | None = None,
    extra_tools: list[BaseTool] | None = None,
) -> Graph:
    """Build the Copilot's graph on a model, saving its state with the checkpointer,
    with the handlers' memory when there's a store."""
    tools = [
        *copilot_tools.app_tools(),
        *work.work_tools(),
        *copilot_tools.context_tools(),
        *(extra_tools or []),
    ]
    bound = model.bind_tools([*tools, copilot_tools.sign_off_claim])
    graph = StateGraph(State, context_schema=Context)
    graph.add_node("who", who)
    graph.add_node("remember", remember)
    graph.add_node("model", model_node(bound))
    graph.add_node("tools", ToolNode(tools, wrap_tool_call=recorded))
    graph.add_node("check_sign_off", check_sign_off)
    graph.add_node("confirm", confirm)
    graph.add_node("finish", finish)
    graph.add_edge(START, "who")
    graph.add_conditional_edges("who", after_who, ["remember", END])
    graph.add_edge("remember", "model")
    graph.add_conditional_edges(
        "model", after_model, ["tools", "check_sign_off", "finish"]
    )
    graph.add_edge("tools", "model")
    graph.add_conditional_edges("check_sign_off", after_check, ["confirm", "model"])
    graph.add_edge("confirm", "model")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer, store=store)


def sign_off_refusal(
    runtime: Runtime[Context], handler: dict[str, Any], claim_id: str
) -> tuple[str | None, dict[str, Any] | None]:
    """Why the handler may not sign off the claim, or else its card from the app's
    records: the claim, the customer, the amount and the agent's reason."""
    if not handler.get("can_approve_over_limit"):
        return (
            f"{handler.get('name', 'This handler')} can't sign off payouts over the"
            " approval limit. A senior handler must sign this one off.",
            None,
        )
    try:
        claim = as_handler(runtime, "GET", f"/api/claims/{claim_id}")
    except BackendError as error:
        return str(error), None
    if claim["evaluation_id"] is not None:
        return f"{claim_id} is an evaluation's copy, which is never signed off.", None
    if claim["status"] != "awaiting_signoff":
        return f"{claim_id} isn't waiting for a sign-off: it's {claim['status']}.", None
    card = {
        "claim_id": claim_id,
        "customer": claim["customer"]["name"],
        "amount": claim["payout"],
        "reason": claim["reason"] or "",
    }
    return None, card


def signed_off(runtime: Runtime[Context], claim_id: str) -> str:
    """Sign off the claim as the handler, which pays it, as a step of its own."""
    step = start_step(runtime, SIGN_OFF, {"claim_id": claim_id, "confirmed": True})
    try:
        claim = as_handler(runtime, "POST", f"/api/claims/{claim_id}/signoff")
    except BackendError as error:
        finish_step(runtime, step, "refused", str(error))
        return f"Refused: {error}"
    answer = (
        f"Signed off and paid {claim_id}: ${claim['payout']:,.2f}, signed off by"
        f" {claim['signed_off_by']}."
    )
    finish_step(runtime, step, "done", answer)
    return answer


def config(conversation_id: str) -> RunnableConfig:
    """A conversation's config: only its thread, never the sign-in."""
    return {
        "configurable": {"thread_id": conversation_id},
        "recursion_limit": RECURSION_LIMIT,
    }


def fail(context: Context, error: BaseException) -> None:
    """Tell the app the turn failed, with why."""
    reason = f"The Copilot's work failed: {error_text(error)}"
    path = f"/api/copilot/turns/{context.turn_id}/fail"
    try:
        call("POST", path, {"reason": reason}, sign_in=context.sign_in)
    except Exception:  # the turn shows as stopped after 20 minutes instead
        logger.exception("Couldn't record that turn %s failed", context.turn_id)


def pause(graph: Graph, conversation_id: str, context: Context) -> None:
    """Tell the app the turn waits for the handler, with the card, if it does."""
    waiting = graph.get_state(config(conversation_id)).interrupts
    if waiting:
        path = f"/api/copilot/turns/{context.turn_id}/pause"
        call("POST", path, {"card": waiting[0].value}, sign_in=context.sign_in)


def work_turn(
    graph: Graph, conversation_id: str, question: str, context: Context
) -> None:
    """Work one turn of a conversation: answer it, or pause it for a confirmation,
    or fail it with its reason."""
    try:
        graph.invoke(
            State(
                messages=[HumanMessage(question)],
                handler=None,
                model_calls=0,
                cost=0.0,
                pending=None,
                memories=[],
            ),
            config(conversation_id),
            context=context,
            durability="sync",
        )
        pause(graph, conversation_id, context)
    except Exception as error:
        logger.exception("Turn %s failed", context.turn_id)
        fail(context, error)


def answer_turn(
    graph: Graph, conversation_id: str, answer: str, context: Context
) -> None:
    """Carry a paused turn on with the handler's answer to its confirmation."""
    try:
        if not graph.get_state(config(conversation_id)).interrupts:
            raise RuntimeError("Nothing in this conversation waits for an answer")
        graph.invoke(
            Command(resume=answer),
            config(conversation_id),
            context=context,
            durability="sync",
        )
        pause(graph, conversation_id, context)
    except Exception as error:
        logger.exception("Turn %s failed", context.turn_id)
        fail(context, error)
