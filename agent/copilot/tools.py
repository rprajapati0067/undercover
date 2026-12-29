"""The Copilot's tools: the app's reads and actions with the handler's own sign-in,
which the app checks on every call, and the context layer's lookups on the claim
agent's own route. The sign-in reaches a tool in the graph's context, never in what
the graph saves."""

import json
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlencode

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool

from agent import tools as claim_agent_tools
from agent.backend_api import call

SetName = Literal["evaluation", "held_out"]
Kind = Literal["claims", "customers", "context", "work", "memory", "action"]
SIGN_OFF = "sign_off_claim"
CONTEXT: Kind = "context"


@dataclass
class Context:
    """What a turn knows that is never saved: the handler's sign-in, the turn it
    records its steps on, and the model the app named."""

    sign_in: str
    turn_id: int
    conversation_id: str = ""
    model: str = ""
    reasoning_effort: str = "default"
    extra: dict[str, Any] = field(default_factory=dict)  # stand-ins in tests


Runtime = ToolRuntime[Context]


def app(
    runtime: Runtime, method: str, path: str, body: dict[str, Any] | None = None
) -> Any:
    """Call the app as the handler: their sign-in, never the agent's key."""
    return call(method, path, body, sign_in=runtime.context.sign_in)


def text(answer: Any) -> str:
    """An answer as the model reads it."""
    return json.dumps(answer)


def claims_in_view(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The queue's claims with what a handler asks about, and no more."""
    keep = (
        "claim_id",
        "status",
        "claim_type",
        "customer_name",
        "amount_claimed",
        "decision",
        "payout",
        "signed_off_by",
    )
    return [{k: c.get(k) for k in keep} for c in claims]


def started_run(answer: dict[str, Any], agents: int) -> dict[str, Any]:
    """What a start tells the model: the run to wait for."""
    return {"run_id": answer["run_id"], "status": "started", "claim_agents": agents}


def claim_reads() -> list[BaseTool]:
    """The app's reads of the queue and its claims."""

    @tool
    def list_claims(runtime: Runtime, status: str | None = None) -> str:
        """List the queue's claims in queue order with where each one stands, or
        only those with one status: waiting, working, awaiting_signoff, sent_back,
        referred, decided or failed."""
        found = claims_in_view(app(runtime, "GET", "/api/claims"))
        return text([c for c in found if status in (None, c["status"])])

    @tool
    def get_claim(claim_id: str, runtime: Runtime) -> str:
        """Get a claim: its details, the agent's decision, payout and reason, its
        policy, plan and customer, and any decision sent back with its note."""
        return text(app(runtime, "GET", f"/api/claims/{claim_id}"))

    @tool
    def list_steps(claim_id: str, runtime: Runtime) -> str:
        """List the steps the claim agent took on a claim, oldest first."""
        return text(app(runtime, "GET", f"/api/claims/{claim_id}/steps"))

    return [list_claims, get_claim, list_steps]


def customer_reads() -> list[BaseTool]:
    """The app's reads of customers and policies."""

    @tool
    def find_customers(name: str, runtime: Runtime) -> str:
        """Find customers whose name holds the text given."""
        return text(app(runtime, "GET", f"/api/customers?{urlencode({'name': name})}"))

    @tool
    def get_customer(customer_id: str, runtime: Runtime) -> str:
        """Get a customer with their policies, earlier claims and claims in the
        queue."""
        return text(app(runtime, "GET", f"/api/customers/{customer_id}"))

    @tool
    def get_policy(policy_id: str, runtime: Runtime) -> str:
        """Get a policy with its plan's limits."""
        return text(app(runtime, "GET", f"/api/policies/{policy_id}"))

    return [find_customers, get_customer, get_policy]


def work_reads() -> list[BaseTool]:
    """The app's reads of the agent's work and the settings."""

    @tool
    def get_latest_dispatch(runtime: Runtime) -> str:
        """Get the latest dispatch with its claims and summary."""
        return text(app(runtime, "GET", "/api/runs/current"))

    @tool
    def list_evaluations(runtime: Runtime) -> str:
        """List the evaluations, newest first, each with its measures."""
        return text(app(runtime, "GET", "/api/evaluations"))

    @tool
    def get_settings(runtime: Runtime) -> str:
        """Get the settings: the approval limit, the objectives and the number of
        claim agents a dispatch uses."""
        return text(app(runtime, "GET", "/api/settings"))

    return [get_latest_dispatch, list_evaluations, get_settings]


def actions() -> list[BaseTool]:
    """The actions that change something, besides a sign-off."""

    @tool
    def start_dispatch(runtime: Runtime, claim_agents: int | None = None) -> str:
        """Start the claim agents on the queue's waiting claims: as many agents as
        the settings say, unless the handler names a number. It gives the run's id
        to wait for."""
        agents = claim_agents or app(runtime, "GET", "/api/settings")["claim_agents"]
        started = app(runtime, "POST", "/api/dispatches", {"concurrency": agents})
        return text(started_run(started, agents))

    @tool
    def start_evaluation(
        set_name: SetName,
        runtime: Runtime,
        tiny: bool = False,
        claim_agents: int | None = None,
    ) -> str:
        """Start an evaluation of the claim agent on a set: evaluation or held_out,
        whole, or tiny for its five claims. It gives the run's id to wait for."""
        agents = claim_agents or app(runtime, "GET", "/api/settings")["claim_agents"]
        body = {"set_name": set_name, "tiny": tiny, "concurrency": agents}
        started = app(runtime, "POST", "/api/evaluations", body)
        return text(started_run(started, agents))

    @tool
    def send_back(claim_id: str, note: str, runtime: Runtime) -> str:
        """Send a decision waiting for sign-off back to the claim agent, with a note
        on what it should look at again."""
        body = {"note": note}
        return text(app(runtime, "POST", f"/api/claims/{claim_id}/sendback", body))

    return [start_dispatch, start_evaluation, send_back]


def app_tools() -> list[BaseTool]:
    """The app's reads and actions, each called with the handler's sign-in."""
    return [*claim_reads(), *customer_reads(), *work_reads(), *actions()]


@tool(SIGN_OFF)
def sign_off_claim(claim_id: str) -> str:
    """Sign off a payout held over the approval limit, which pays it. The handler
    confirms on a card first; nothing is paid until they do."""
    raise AssertionError("The graph's check_sign_off answers this, never the tool")


def context_tools() -> list[BaseTool]:
    """The context layer's seven lookups, on the claim agent's route: the Gateway
    when UNDERCOVER_GATEWAY_URL is set, otherwise the context layer over MCP."""
    way = claim_agent_tools.route()

    def use(name: str, **arguments: Any) -> str:
        return way.call_tool(claim_agent_tools.TARGETS[name], name, arguments)

    return claim_agent_tools.context_tools(use)


CONTEXT_TOOLS = {
    "lookup_term",
    "describe_fields",
    "get_plan",
    "get_claim_rules",
    "search_reference_data",
    "search_documents",
    "read_section",
}
KINDS: dict[str, Kind] = {
    "list_claims": "claims",
    "get_claim": "claims",
    "list_steps": "claims",
    "find_customers": "customers",
    "get_customer": "customers",
    "get_policy": "customers",
    "get_latest_dispatch": "work",
    "list_evaluations": "work",
    "get_settings": "work",
    "wait_for_run": "work",
    "check_success_criteria": "work",
    "start_dispatch": "action",
    "start_evaluation": "action",
    "send_back": "action",
    SIGN_OFF: "action",
    "recall": "memory",
}
KINDS.update(dict.fromkeys(CONTEXT_TOOLS, CONTEXT))


def kind(name: str) -> Kind:
    """A tool's kind, for its icon in the sidebar."""
    return KINDS.get(name, "work")


def main_input(args: dict[str, Any]) -> str:
    """A call's main input, shown beside the tool's name: its first argument."""
    first = next(iter(args.values()), "")
    return "" if first is None else str(first)[:80]


def source(name: str, args: dict[str, Any], answer: str) -> dict[str, Any] | None:
    """A context-layer answer's files and owners, or None for any other tool."""
    if name not in CONTEXT_TOOLS:
        return None
    try:
        return claim_agent_tools.lookup(name, args, json.loads(answer))
    except (ValueError, KeyError, TypeError):
        return None
