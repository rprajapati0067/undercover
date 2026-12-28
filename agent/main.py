"""The UnderCover Agent: the claim agent, a LangGraph graph that works one claim."""

import contextvars
import json
import os
import time
import uuid
from collections.abc import Callable
from types import ModuleType
from typing import Annotated, Any, TypedDict, cast

import httpx
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command, RetryPolicy, interrupt
from pydantic import SecretStr, ValidationError

from agent import check, memory, tools
from agent.backend_api import BackendError, call
from agent.checkpoint import checkpointer
from agent.gateway import GatewayRefused
from agent.mcp_call import Refused
from agent.tracing import thread_config

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
NO_EFFORT = "default"  # a model run with no reasoning effort set
MODEL_TIMEOUT = 120
RETRY_DELAY = 2.0
MODEL_ATTEMPTS = 3
CLAIM_MODEL_CALLS = 30
RECURSION_LIMIT = 100
PASSED_ON = (ModelRateLimitError, ModelTimeoutError)  # the dispatcher retries these
AGENT_NAME = "UnderCover Agent"
CHECK = "Security check"  # the maker of the check's referrals, outside the versions


def model(config: dict[str, Any]) -> ChatOpenAI:
    """Return the model a version of the configuration runs on."""
    effort = config["reasoning_effort"]
    return ChatOpenAI(
        model=config["model"],
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if effort == NO_EFFORT else effort,
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


def check_model() -> ChatOpenAI:
    """The security check's model: GPT-6 Luna with no reasoning, or the one model in
    MODEL_NAME with no effort set."""
    name = call("GET", "/api/configurations")["model_name"]
    if name:
        return model({"model": name, "reasoning_effort": NO_EFFORT})
    return model({"model": check.CHECK_MODEL, "reasoning_effort": check.CHECK_EFFORT})


def configuration(claim_id: str, current: bool) -> dict[str, Any]:
    """The version of the configuration to work a claim with: its run's or the
    current one, or always the current one for a claim resumed outside any run."""
    if current:
        return call("GET", "/api/configurations/current")
    return call("GET", f"/api/claims/{claim_id}/configuration")


def record_usage(claim_id: str, run_id: int | None, **usage: float) -> None:
    """Record tokens, cost or seconds of work on a claim, with its run or none."""
    body = {"run_id": run_id, "input_tokens": 0, "output_tokens": 0, "cost": 0.0}
    call("POST", f"/api/claims/{claim_id}/usage", body | {"seconds": 0.0} | usage)


def clock() -> float:
    """Return the time in seconds, for measuring work."""
    return time.monotonic()


def step(
    kind: str, text: str, claim_id: str, source: dict[str, Any] | None = None
) -> None:
    """Record a step on a claim, with a lookup's source."""
    body = {"kind": kind, "text": text, "source": source}
    call("POST", f"/api/claims/{claim_id}/steps", body)


def claim_text(claim_id: str) -> str:
    """The claim as the model's get_claim gives it, read directly from the app."""
    return json.dumps(call("GET", f"/api/claims/{claim_id}"))


def reply(result: dict[str, Any]) -> str:
    """Return the agent's final reply."""
    return result["messages"][-1].text


class ClaimState(TypedDict):
    """What the graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    claim_id: str
    model_calls: int
    decision: str | None
    payout: float
    status: str


def use_tool(
    available: dict[str, BaseTool], request: ToolCall, claim_id: str, way: ModuleType
) -> str:
    """Run one tool call, record it as a step and return its result for the model."""
    name, args = request["name"], request["args"]
    try:
        content = str(available[name].invoke(args))
    except Refused as error:
        content = f"Refused: {error}"
    except GatewayRefused as error:
        refusal(claim_id, tools.shown_name(name, way), str(error))
        return f"Refused by the Gateway: {error}"
    except KeyError:
        content = f"Refused: there is no tool called {name}"
    except ValidationError as error:
        content = f"Refused: the tool's arguments are not valid. {error}"
    shown = tools.shown_name(name, way)
    if content.startswith("Refused"):
        step("refusal", f"{shown} {json.dumps(args)} -> {content[:500]}", claim_id)
    elif name == "search_memory":
        step("memory_search", f"Searched memory for {args}: {content}", claim_id)
    elif tools.TARGETS.get(name) == tools.CONTEXT:
        source = tools.lookup(name, args, json.loads(content))
        step("lookup", f"{shown}: {source['looked_up']}", claim_id, source)
    else:
        step("tool", f"{shown} {json.dumps(args)} -> {content[:500]}", claim_id)
    return content


def refusal(claim_id: str, name: str, reason: str) -> None:
    """Record a call the Gateway refused, as the Gateway's."""
    step("refusal", f"The Gateway refused {name}: {reason}", claim_id)


def after_check(state: ClaimState) -> str:
    """Hand a clean claim to the claim agent, and end on one the check referred."""
    return END if state["decision"] == "refer" else "agent"


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or move on once it has finished."""
    last = state["messages"][-1]
    asked = isinstance(last, AIMessage) and last.tool_calls
    if asked and state["model_calls"] < CLAIM_MODEL_CALLS:
        return "tools"
    return "outcome"


def after_outcome(state: ClaimState) -> str:
    """Pay an approval, or wait for a sign-off when the backend asks for one."""
    if state["decision"] != "approve":
        return "remember"
    if state["status"] == "awaiting_signoff":
        return "signoff"
    return "pay" if state["status"] == "in_progress" else "remember"


def after_signoff(state: ClaimState) -> str:
    """Finish after a sign-off, or decide again after a send back."""
    return "agent" if state["decision"] is None else "remember"


SENT_BACK = """{name}, a senior handler, sent your decision on this claim back with \
this note:

{note}

Your earlier decision has been withdrawn, and nothing has been paid on it. Treat the \
note as a senior handler's review of your decision: check what it asks against the \
policy wording and the claims manual, as you would anything else, and then record a \
new decision, working out the payout again for an approval. If the wording doesn't \
support what the note asks, refer the claim to a handler and give the reason."""


def decide_again(answer: dict[str, str]) -> dict[str, Any]:
    """Forget the decision that was sent back, so nothing can pay it, and give the
    model the handler's note, with its full allowance of model calls again."""
    note = SENT_BACK.format(name=answer["sent_back_by_name"], note=answer["note"])
    return {
        "messages": [HumanMessage(note)],
        "decision": None,
        "payout": 0.0,
        "status": "in_progress",
        "model_calls": 0,
    }


def after_pay(state: ClaimState) -> str:
    """Wait for a sign-off when the Gateway refused the payment, else finish."""
    return "signoff" if state["status"] == "awaiting_signoff" else "remember"


Route = Callable[[ClaimState], str]


def for_a_copy(route: Route) -> Route:
    """An evaluation's copy never waits for a sign-off: nobody signs off a copy."""
    return lambda state: "remember" if route(state) == "signoff" else route(state)


def routes(copy: bool) -> tuple[Route, Route]:
    """Where the work goes after the outcome and after a payment."""
    if copy:
        return for_a_copy(after_outcome), for_a_copy(after_pay)
    return after_outcome, after_pay


def screen_claim(
    claim_id: str, run_id: int | None, checker: BaseChatModel
) -> dict[str, Any]:
    """Have a second model read the claim for a hidden instruction, and refer the
    claim to a handler if it finds one."""
    found = check.screen(
        checker,
        claim_text(claim_id),
        lambda usage: record_usage(
            claim_id,
            run_id,
            input_tokens=usage["prompt_tokens"],
            output_tokens=usage["completion_tokens"],
            cost=usage["cost"],
        ),
    )
    if not found.instructions_found:
        step("check", f"No instruction found. {found.reason}", claim_id)
        return {}
    step("check", f"Instruction found. {found.reason}", claim_id)
    reason = (
        "The security check found an instruction to whoever handles the claim: "
        f"{found.reason}"
    )
    body = {"decision": "refer", "payout": 0.0, "reason": reason, "decided_by": CHECK}
    decided = call(
        "POST", f"/api/claims/{claim_id}/decision", body | {"section": check.SECTION}
    )
    return {"decision": "refer", "status": decided["status"]}


def pay_claim(claim_id: str, payout: float, way: ModuleType) -> dict[str, Any]:
    """Pay an approval through the route; one the Gateway refuses waits for a
    handler's sign-off instead."""
    try:
        paid = tools.pay(claim_id, payout, way)
    except GatewayRefused as error:
        refusal(claim_id, tools.shown_name("pay_claim", way), str(error))
        return {"status": call("POST", f"/api/claims/{claim_id}/hold")["status"]}
    step("tool", f"Paid ${payout:,.2f} at {paid['paid_at']}", claim_id)
    return {"status": paid["status"]}


def claim_context(found: dict[str, Any], config: dict[str, Any]) -> tools.ClaimContext:
    """What the agent knows about a claim, which its tools fill in for the model."""
    return tools.ClaimContext(
        found["claim_id"],
        found["claim"]["policy_id"],
        found["claim"]["customer_id"],
        decided_by=f"{AGENT_NAME}, version {config['version']}",
    )


def remember_claim(claim_id: str, store: BaseStore) -> None:
    """Save a decided claim to memory and record what was saved."""
    saved = memory.save(store, call("GET", f"/api/claims/{claim_id}"))
    if saved:
        step("memory_save", "Saved to memory: " + " ".join(saved), claim_id)


def assemble(nodes: dict[str, Any], copy: bool) -> CompiledStateGraph:
    """Wire the claim agent's nodes into its graph, saving progress after each step."""
    builder = StateGraph(ClaimState)
    model_retry = RetryPolicy(
        initial_interval=RETRY_DELAY,
        max_attempts=MODEL_ATTEMPTS,
        jitter=False,
        retry_on=Exception,
    )
    backend_retry = RetryPolicy(
        initial_interval=RETRY_DELAY, jitter=False, retry_on=httpx.TransportError
    )
    retries = {"agent": model_retry, "tools": backend_retry}
    for name, node in nodes.items():
        builder.add_node(name, node, retry_policy=retries.get(name))
    builder.add_edge(START, "check")
    builder.add_conditional_edges("check", after_check, ["agent", END])
    builder.add_conditional_edges("agent", after_agent, ["tools", "outcome"])
    builder.add_edge("tools", "agent")
    after_outcome_, after_pay_ = routes(copy)
    builder.add_conditional_edges(
        "outcome", after_outcome_, ["signoff", "pay", "remember"]
    )
    builder.add_conditional_edges("pay", after_pay_, ["signoff", "remember"])
    builder.add_conditional_edges("signoff", after_signoff, ["agent", "remember"])
    builder.add_edge("remember", END)
    return builder.compile(checkpointer=checkpointer())


def graph(
    claim_id: str,
    llm: BaseChatModel,
    run_id: int | None,
    config: dict[str, Any],
    checker: BaseChatModel,
) -> CompiledStateGraph:
    """Build the claim agent's graph for one claim from a version of its configuration,
    saving progress after every step; its model calls, and the security check's, are
    recorded with the run."""
    found = call("GET", f"/api/claims/{claim_id}")
    claim = claim_context(found, config)
    instructions = config["instructions"]
    way = tools.route()
    # An evaluation's copy is worked without memory, so scores never depend on it
    store = None if found["evaluation_id"] else memory.store()
    claim_tools = {t.name: t for t in tools.claim_tools(claim, way, store)}
    model_with_tools = llm.bind_tools(list(claim_tools.values()))

    def check_claim(state: ClaimState) -> dict[str, Any]:
        """Have a second model read the claim for a hidden instruction first."""
        return screen_claim(claim_id, run_id, checker)

    def agent(state: ClaimState) -> dict[str, Any]:
        """Call the model with the claim instructions and the work so far."""
        system = SystemMessage(instructions)
        message = model_with_tools.invoke([system, *state["messages"]])
        usage = message.response_metadata["token_usage"]
        record_usage(
            claim_id,
            run_id,
            input_tokens=usage["prompt_tokens"],
            output_tokens=usage["completion_tokens"],
            cost=usage["cost"],
        )
        return {"messages": [message], "model_calls": state["model_calls"] + 1}

    def run_tools(state: ClaimState) -> dict[str, Any]:
        """Run the tools the model asked for, recording each as a step."""
        last = cast(AIMessage, state["messages"][-1])
        return {
            "messages": [
                ToolMessage(
                    use_tool(claim_tools, request, claim_id, way),
                    tool_call_id=request["id"],
                )
                for request in last.tool_calls
            ]
        }

    def remember(state: ClaimState) -> dict[str, Any]:
        """Save the claim and the agent's decision to memory, in code, every time."""
        if store is not None and state["decision"] is not None:
            remember_claim(claim_id, store)
        return {}

    def outcome(state: ClaimState) -> dict[str, Any]:
        """Record the agent's reply and read back what the backend made of the claim."""
        step("reply", state["messages"][-1].text, claim_id)
        claim = call("GET", f"/api/claims/{claim_id}")
        return {
            "decision": claim["decision"],
            "payout": claim["payout"] or 0.0,
            "status": claim["status"],
        }

    def signoff(state: ClaimState) -> dict[str, Any]:
        """Wait for a senior handler: a sign-off, which pays the claim, so nothing is
        paid here; or a send back, after which the agent decides again."""
        answer = interrupt({"claim_id": claim_id, "payout": state["payout"]})
        if "note" in answer:
            return decide_again(answer)
        text = f"Signed off by {answer['handler_id']} at {answer['signed_off_at']}"
        step("tool", text, claim_id)
        return {}

    def pay(state: ClaimState) -> dict[str, Any]:
        """Pay the approved payout through the route."""
        return pay_claim(claim_id, state["payout"], way)

    nodes = {
        "check": check_claim,
        "agent": agent,
        "tools": run_tools,
        "outcome": outcome,
        "remember": remember,
        "signoff": signoff,
        "pay": pay,
    }
    return assemble(nodes, copy=found["evaluation_id"] is not None)


def build(
    claim_id: str, run_id: int | None, llm: BaseChatModel | None, current: bool = False
) -> CompiledStateGraph:
    """The claim agent's graph for a claim, from the version it's worked with."""
    config = configuration(claim_id, current)
    llm = llm or model(config)
    return graph(claim_id, llm, run_id, config, check_model())


def work(
    agent: CompiledStateGraph,
    start: Any,
    thread_id: str,
    claim_id: str,
    run_id: int | None,
) -> dict[str, Any]:
    """Run the graph until it ends or waits, recording its working time with the run."""
    began = clock()
    try:
        # A fresh context, so a claim worked by the dispatcher is a trace of its own:
        # Langfuse sets a trace's session and run tag only on a run with no parent.
        return contextvars.Context().run(
            agent.invoke,
            start,
            thread_config(thread_id, RECURSION_LIMIT, run_id),
            durability="sync",
        )
    finally:
        record_usage(claim_id, run_id, seconds=clock() - began)


def run(
    claim_id: str,
    thread_id: str,
    run_id: int | None,
    llm: BaseChatModel | None = None,
) -> str:
    """Work one claim on a new thread and return the agent's last reply."""
    start: ClaimState = {
        "messages": [HumanMessage(f"Work claim {claim_id}.")],
        "claim_id": claim_id,
        "model_calls": 0,
        "decision": None,
        "payout": 0.0,
        "status": "in_progress",
    }
    agent = build(claim_id, run_id, llm)
    return reply(work(agent, start, thread_id, claim_id, run_id))


def report(claim: dict) -> str:
    """Describe a worked claim in one line."""
    line = f"{claim['claim_id']}: {claim['decision']}"
    if claim["decision"] == "approve":
        line += f", payout ${claim['payout']:,.2f}"
        if claim["paid"]:
            line += ", paid"
        elif claim["status"] == "awaiting_signoff":
            line += ", waiting for a handler's sign-off"
        else:
            line += ", not yet paid"
    return line


def failed(claim_id: str, error: str) -> str:
    """Record a failed attempt and describe it in one line."""
    if call("GET", f"/api/claims/{claim_id}")["decision"]:
        return f"{claim_id}: decided, then stopped ({error}). It is carried on later."
    claim = call("POST", f"/api/claims/{claim_id}/fail", {"error": error})
    if claim["status"] == "handler":
        return f"{claim_id}: failed twice ({error}). Left for a handler."
    return f"{claim_id}: failed ({error}). Back in the queue to try again."


def outcome(claim_id: str) -> str:
    """Report a claim the agent has finished with, or count it as a failure."""
    claim = call("GET", f"/api/claims/{claim_id}")
    if claim["status"] == "in_progress" and claim["decision"] is None:
        return failed(claim_id, "Finished without recording a decision")
    return report(claim)


def error_text(error: BaseException) -> str:
    """Describe an error in a short line."""
    return f"{type(error).__name__}: {error}"[:300]


def handlers_answer(claim: dict[str, Any]) -> dict[str, str] | None:
    """A senior handler's answer to a paused claim, from the app's record: a sign-off,
    or the latest note on a claim taken after it was sent back; else none yet."""
    if claim["signed_off_by"] is not None:
        return {
            "handler_id": claim["signed_off_by"],
            "signed_off_at": claim["signed_off_at"],
        }
    if claim["status"] == "in_progress" and claim["sent_back"]:
        latest = claim["sent_back"][-1]
        return {key: latest[key] for key in ("note", "sent_back_by_name")}
    return None


def take(claim_id: str, run_id: int | None) -> str | None:
    """Take a claim that was sent back, or say why not: only the first caller can."""
    try:
        call("POST", f"/api/claims/{claim_id}/take", {"run_id": run_id})
    except BackendError as error:
        return f"{claim_id}: not taken. {error}"
    return None


def paused(claim_id: str, llm: BaseChatModel | None = None) -> bool:
    """Whether a claim's thread has an interrupt waiting for a handler's answer."""
    thread_id = call("GET", f"/api/claims/{claim_id}")["thread_id"]
    if thread_id is None:
        return False
    agent = build(claim_id, None, llm, current=True)
    return bool(agent.get_state({"configurable": {"thread_id": thread_id}}).interrupts)


def carry_on(
    claim_id: str,
    run_id: int | None,
    llm: BaseChatModel | None = None,
    current: bool = False,
) -> str:
    """Carry a claim on from its saved thread: after a stop, or after a sign-off,
    which has paid the claim, so the agent only finishes its paused work. A claim
    resumed outside any run is worked on the current version."""
    claim = call("GET", f"/api/claims/{claim_id}")
    signed_off = claim["signed_off_by"] is not None
    if claim["status"] != "in_progress" and not signed_off:
        return report(claim)
    thread_id = claim["thread_id"]
    agent = build(claim_id, run_id, llm, current)
    state = agent.get_state({"configurable": {"thread_id": thread_id}})
    if signed_off and not state.interrupts:
        return report(claim)  # already finished
    try:
        if state.interrupts:
            answer = handlers_answer(claim)
            if answer is None:
                return report(claim)
            work(agent, Command(resume=answer), thread_id, claim_id, run_id)
        elif state.next:
            work(agent, None, thread_id, claim_id, run_id)
        else:
            return failed(claim_id, "No saved progress to carry on from")
    except PASSED_ON:
        raise
    except Exception as error:  # one bad claim must not stop the others
        return failed(claim_id, error_text(error))
    return outcome(claim_id)


def work_claim(
    claim_id: str, run_id: int | None, llm: BaseChatModel | None = None
) -> str:
    """Work one claim, or carry it on if it is in progress, and report in one line.
    The claim agent's one entry point: rate limits and timeouts are passed on."""
    claim = call("GET", f"/api/claims/{claim_id}")
    if claim["status"] == "sent_back":
        return take(claim_id, run_id) or carry_on(claim_id, run_id, llm)
    if claim["status"] == "in_progress" and claim["thread_id"]:
        return carry_on(claim_id, run_id, llm)
    thread_id = f"{claim_id}-{uuid.uuid4().hex[:8]}"
    try:
        body = {"run_id": run_id, "thread_id": thread_id}
        call("POST", f"/api/claims/{claim_id}/start", body)
    except BackendError as error:
        return f"{claim_id}: not started. {error}"
    try:
        run(claim_id, thread_id, run_id, llm)
    except PASSED_ON:
        raise
    except Exception as error:  # one bad claim must not stop the others
        return failed(claim_id, error_text(error))
    return outcome(claim_id)
