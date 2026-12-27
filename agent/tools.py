"""The claim agent's tools: thin layers over the route its calls take, filling in
what the agent already knows, so the model acts only on its own claim and reads
only its own customer's data (claims manual section 11)."""

import json
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Literal

from langchain_core.tools import BaseTool, tool

from agent import direct, gateway
from backend.payout import Benefit, Line

APP = "undercover-app"
CONTEXT = "undercover-context"
Document = Literal["wording", "manual"]
TARGETS = {
    "get_claim": APP,
    "get_policy": APP,
    "get_claim_history": APP,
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


def claim_tools(claim: ClaimContext, way: ModuleType) -> list[BaseTool]:
    """The model's tools for one claim, on one route."""

    def use(name: str, **arguments: Any) -> str:
        return way.call_tool(TARGETS[name], name, arguments)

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
    def search_documents(query: str) -> str:
        """Find the sections of the policy wording and the claims manual that hold
        every word of a query."""
        return use("search_documents", query=query)

    @tool
    def read_section(document: Document, number: str) -> str:
        """Read one numbered section of the policy wording or the claims manual."""
        return use("read_section", document=document, number=number)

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

    return [
        get_claim,
        get_policy,
        get_claim_history,
        search_documents,
        read_section,
        calculate_payout,
        record_decision,
    ]


def pay(claim_id: str, amount: float, way: ModuleType) -> dict[str, Any]:
    """Pay an approved claim through the route, as the graph does, never the model."""
    return json.loads(
        way.call_tool(APP, "pay_claim", {"claim_id": claim_id, "amount": amount})
    )
