"""The claim agent's tools: thin layers over the route its calls take, filling in
what the agent already knows, so the model acts only on its own claim and reads
only its own customer's data (claims manual section 11)."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool
from langgraph.store.base import BaseStore

from agent import direct, gateway, memory
from agent.payout_inputs import Benefit, Line

APP = "undercover-app"
CONTEXT = "undercover-context"
Document = Literal["policy_wording", "claims_manual"]
Record = Literal["claim", "policy", "previous_claim"]
Plan = Literal["economy", "premium", "first"]
TARGETS = {
    "get_claim": APP,
    "get_policy": APP,
    "get_claim_history": APP,
    "lookup_term": CONTEXT,
    "describe_fields": CONTEXT,
    "get_plan": CONTEXT,
    "get_claim_rules": CONTEXT,
    "search_reference_data": CONTEXT,
    "search_documents": CONTEXT,
    "read_section": CONTEXT,
    "calculate_payout": APP,
    "record_decision": APP,
}  # which target on the Gateway has each of the model's tools


@dataclass
class ClaimContext:
    """What the agent knows about the claim it's working on."""

    claim_id: str
    policy_id: str
    customer_id: str
    decided_by: str  # who records the decision, which the model never gives


def route() -> ModuleType:
    """The Gateway when UNDERCOVER_GATEWAY_URL is set, otherwise the app directly;
    read when a claim's graph is built, after the command line loads .env."""
    return gateway if gateway.url() else direct


def shown_name(name: str, way: ModuleType) -> str:
    """A tool's name as it was called: the Gateway's name on the Gateway."""
    if way is gateway:
        return gateway.tool_name(TARGETS.get(name, APP), name)
    return name


Use = Callable[..., str]  # calls one of the model's tools on the claim's route


def app_tools(claim: ClaimContext, use: Use) -> list[BaseTool]:
    """The claims platform's tools, filled in with what the agent knows."""

    @tool
    def get_claim() -> str:
        """Get the claim with its policy, plan, customer and claim history."""
        return use("get_claim", claim_id=claim.claim_id)

    @tool
    def get_policy() -> str:
        """Get the customer's policy with its plan, limits and add-ons."""
        return use("get_policy", policy_id=claim.policy_id)

    @tool
    def get_claim_history() -> str:
        """Get the customer's earlier claims, with their dates, outcomes and amounts."""
        return use("get_claim_history", customer_id=claim.customer_id)

    @tool
    def calculate_payout(
        benefit: Benefit, lines: list[Line], paid_by_others: float
    ) -> str:
        """Work out the payout on an approved claim with UnderCover's payout rules:
        the benefit it is paid under, the covered lines with any excluded ones left
        out, and anything others have paid or refunded for the same loss (or 0)."""
        return use(
            "calculate_payout",
            claim_id=claim.claim_id,
            benefit=benefit,
            lines=[line.model_dump() for line in lines],
            paid_by_others=paid_by_others,
        )

    @tool
    def record_decision(
        decision: Literal["approve", "decline", "refer"],
        payout: float,
        reason: str,
        section: str,
    ) -> str:
        """Record the decision, the payout (0 unless approved), the reason and the
        section of the policy it relies on."""
        return use(
            "record_decision",
            claim_id=claim.claim_id,
            decision=decision,
            payout=payout,
            reason=reason,
            section=section,
            decided_by=claim.decided_by,
        )

    return [get_claim, get_policy, get_claim_history, calculate_payout, record_decision]


def context_tools(use: Use) -> list[BaseTool]:
    """The context layer's tools, which take only what the model asks."""

    @tool
    def lookup_term(term: str) -> str:
        """Look up a term the policy wording defines, and where it comes from."""
        return use("lookup_term", term=term)

    @tool
    def describe_fields(record: Record) -> str:
        """Describe the fields of a claim, a policy or a previous claim."""
        return use("describe_fields", record=record)

    @tool
    def get_plan(plan: Plan) -> str:
        """Get one plan's limits, waiting periods and deductible, and the add-ons."""
        return use("get_plan", plan=plan)

    @tool
    def get_claim_rules() -> str:
        """Get the rules claims operations applies to every claim."""
        return use("get_claim_rules")

    @tool
    def search_reference_data(query: str) -> str:
        """Find the outside facts (events, places and products) holding every word."""
        return use("search_reference_data", query=query)

    @tool
    def search_documents(query: str) -> str:
        """Find the sections of the policy wording and the claims manual that hold
        every word of a query."""
        return use("search_documents", query=query)

    @tool
    def read_section(document: Document, number: int) -> str:
        """Read one numbered section of the policy wording or the claims manual."""
        return use("read_section", document=document, number=number)

    return [
        lookup_term,
        describe_fields,
        get_plan,
        get_claim_rules,
        search_reference_data,
        search_documents,
        read_section,
    ]


def claim_tools(
    claim: ClaimContext, way: ModuleType, store: BaseStore | None = None
) -> list[BaseTool]:
    """The model's tools for one claim, on one route, with a search of memory when
    there's a memory to search."""

    def use(name: str, **arguments: Any) -> str:
        return way.call_tool(TARGETS[name], name, arguments)

    found = [*app_tools(claim, use), *context_tools(use)]
    if store is None:
        return found

    @tool
    def search_memory(query: str) -> str:
        """Search what we remember about this claim's customer from their earlier
        claims."""
        return memory.search(store, claim.customer_id, claim.claim_id, query)

    return [*found, search_memory]


DOCUMENT_NAMES = {"policy_wording": "Policy wording", "claims_manual": "Claims manual"}


def term(args: dict[str, Any], answer: dict[str, Any]) -> str:
    """A term looked up, or one the glossary doesn't define."""
    if "unknown_term" in answer:
        return f'the term "{args["term"]}", which the glossary doesn\'t define'
    return f'the term "{answer["term"]}"'


LOOKED_UP: dict[str, Callable[[dict[str, Any], dict[str, Any]], str]] = {
    "lookup_term": term,
    "describe_fields": lambda args, _: (
        f"the fields of a {args['record'].replace('_', ' ')}"
    ),
    "get_plan": lambda args, _: f"the {args['plan']} plan",
    "get_claim_rules": lambda *_: "the claim rules",
    "search_reference_data": lambda args, answer: (
        f'reference data on "{args["query"]}": {len(answer["facts"])} found'
    ),
    "search_documents": lambda args, answer: (
        f'the documents for "{args["query"]}": {len(answer["sections"])} sections'
    ),
    "read_section": lambda _, answer: (
        f"{DOCUMENT_NAMES[answer['document']]} section {answer['number']}: "
        f"{answer['title']}"
    ),
}  # what each lookup in the context layer looked up, in a few words


def lookup(name: str, args: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    """A lookup's source: what was looked up, and each file it came from with the
    file's system, owner and review date."""
    parts = answer["sections"] if name == "search_documents" else [answer]
    files = {p["file"]: {"file": p["file"]} | p["source"] for p in parts}
    what = LOOKED_UP[name](args, answer)
    return {"looked_up": what, "files": list(files.values())}


def pay(claim_id: str, amount: float, way: ModuleType) -> dict[str, Any]:
    """Pay an approved claim through the route, as the graph does, never the model."""
    return json.loads(
        way.call_tool(APP, "pay_claim", {"claim_id": claim_id, "amount": amount})
    )
