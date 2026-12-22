"""The UnderCover Agent: the claim agent, a LangGraph graph that works one claim."""

import json
import os
from typing import Annotated, Any, Literal, TypedDict, cast

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.tools import BaseTool, tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, interrupt
from pydantic import SecretStr, ValidationError

from agent.backend_api import BackendError, call
from agent.checkpoint import checkpointer
from agent.tracing import thread_config
from backend.payout import Benefit, Line

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
RETRY_DELAY = 2.0
MODEL_ATTEMPTS = 3
CLAIM_MODEL_CALLS = 30
RECURSION_LIMIT = 100
DOCUMENT_NAMES = {"wording": "Policy wording", "manual": "Claims manual"}
Document = Literal["wording", "manual"]


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


def step(kind: str, text: str, claim_id: str) -> None:
    """Record a step on a claim."""
    call("POST", f"/api/claims/{claim_id}/steps", {"kind": kind, "text": text})


def claim_tools(claim_id: str) -> list[BaseTool]:
    """Return the claim agent's tools, each bound to its claim."""

    @tool
    def get_claim() -> str:
        """Get the claim with its policy, plan, customer and claim history."""
        return json.dumps(call("GET", f"/api/claims/{claim_id}"))

    @tool
    def list_sections(document: Document) -> str:
        """List the sections of the policy wording or the claims manual."""
        sections = call("GET", f"/api/documents/{document}/sections")
        return "\n".join(f"{s['number']}. {s['title']}" for s in sections)

    @tool
    def read_section(document: Document, number: str) -> str:
        """Read one numbered section of the policy wording or the claims manual."""
        return json.dumps(call("GET", f"/api/documents/{document}/sections/{number}"))

    @tool
    def calculate_payout(
        benefit: Benefit, lines: list[Line], paid_by_others: float
    ) -> str:
        """Work out the payout on an approved claim with UnderCover's payout rules:
        the benefit it is paid under, the covered lines with any excluded ones left
        out, and anything others have paid or refunded for the same loss (or 0)."""
        body = {
            "benefit": benefit,
            "lines": [line.model_dump() for line in lines],
            "paid_by_others": paid_by_others,
        }
        return json.dumps(call("POST", f"/api/claims/{claim_id}/payout", body))

    @tool
    def record_decision(
        decision: Literal["approve", "decline", "refer"],
        payout: float,
        reason: str,
        section: str,
    ) -> str:
        """Record the decision, the payout (0 unless approved), the reason and the
        section of the policy it relies on."""
        body = {
            "decision": decision,
            "payout": payout,
            "reason": reason,
            "section": section,
        }
        return json.dumps(call("POST", f"/api/claims/{claim_id}/decision", body))

    return [get_claim, list_sections, read_section, calculate_payout, record_decision]


def instructions(name: str) -> str:
    """Return the agent's instructions for the queue or a claim."""
    return call("GET", "/api/instructions")[name]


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


def use_tool(tools: dict[str, BaseTool], request: ToolCall, claim_id: str) -> str:
    """Run one tool call, record it as a step and return its result for the model."""
    name, args = request["name"], request["args"]
    try:
        content = str(tools[name].invoke(args))
    except BackendError as error:
        content = f"Refused: {error}"
    except KeyError:
        content = f"Refused: there is no tool called {name}"
    except ValidationError as error:
        content = f"Refused: the tool's arguments are not valid. {error}"
    if name == "read_section" and not content.startswith("Refused"):
        title = json.loads(content)["title"]
        document = DOCUMENT_NAMES[args["document"]]
        step("read", f"{document} section {args['number']}: {title}", claim_id)
    else:
        step("tool", f"{name} {json.dumps(args)} -> {content[:500]}", claim_id)
    return content


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or move on once it has finished."""
    last = state["messages"][-1]
    asked = isinstance(last, AIMessage) and last.tool_calls
    if asked and state["model_calls"] < CLAIM_MODEL_CALLS:
        return "tools"
    return "outcome"


def after_outcome(state: ClaimState) -> str:
    """Pay an approval, after a sign-off when the backend asks for one."""
    if state["decision"] != "approve":
        return END
    if state["status"] == "awaiting_signoff":
        return "signoff"
    return "pay" if state["status"] == "in_progress" else END


def graph(claim_id: str, llm: BaseChatModel) -> CompiledStateGraph:
    """Build the claim agent's graph for one claim, saving progress after every step."""
    tools = {t.name: t for t in claim_tools(claim_id)}
    model_with_tools = llm.bind_tools(list(tools.values()))

    def agent(state: ClaimState) -> dict[str, Any]:
        """Call the model with the claim instructions and the work so far."""
        system = SystemMessage(instructions("claim"))
        message = model_with_tools.invoke([system, *state["messages"]])
        return {"messages": [message], "model_calls": state["model_calls"] + 1}

    def run_tools(state: ClaimState) -> dict[str, Any]:
        """Run the tools the model asked for, recording each as a step."""
        last = cast(AIMessage, state["messages"][-1])
        return {
            "messages": [
                ToolMessage(
                    use_tool(tools, request, claim_id), tool_call_id=request["id"]
                )
                for request in last.tool_calls
            ]
        }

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
        """Wait for a handler to sign off the payout."""
        answer = interrupt({"claim_id": claim_id, "payout": state["payout"]})
        text = f"Signed off by {answer['handler_id']} at {answer['signed_off_at']}"
        step("tool", text, claim_id)
        return {}

    def pay(state: ClaimState) -> dict[str, Any]:
        """Pay the approved payout through the backend."""
        body = {"amount": state["payout"]}
        claim = call("POST", f"/api/claims/{claim_id}/pay", body)
        step("tool", f"Paid ${state['payout']:,.2f} at {claim['paid_at']}", claim_id)
        return {"status": claim["status"]}

    builder = StateGraph(ClaimState)
    builder.add_node(
        "agent",
        agent,
        retry_policy=RetryPolicy(
            initial_interval=RETRY_DELAY,
            max_attempts=MODEL_ATTEMPTS,
            jitter=False,
            retry_on=Exception,
        ),
    )
    builder.add_node(
        "tools",
        run_tools,
        retry_policy=RetryPolicy(
            initial_interval=RETRY_DELAY, jitter=False, retry_on=httpx.TransportError
        ),
    )
    builder.add_node("outcome", outcome)
    builder.add_node("signoff", signoff)
    builder.add_node("pay", pay)

    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "outcome"])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("outcome", after_outcome, ["signoff", "pay", END])
    builder.add_edge("signoff", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=checkpointer())


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim on a new thread and return the agent's last reply."""
    start: ClaimState = {
        "messages": [HumanMessage(f"Work claim {claim_id}.")],
        "claim_id": claim_id,
        "model_calls": 0,
        "decision": None,
        "payout": 0.0,
        "status": "in_progress",
    }
    result = graph(claim_id, llm or model()).invoke(
        start, thread_config(thread_id, RECURSION_LIMIT), durability="sync"
    )
    return reply(result)
