"""The agent's memory of each customer, in AgentCore Memory when UNDERCOVER_MEMORY_ID
is set. Each customer's memories are used only for that customer's claims (claims
manual section 11), and memory never decides a repeat claim: the claim history in our
records does (section 9)."""

import json
import logging
import os
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.store.base import BaseStore
from langgraph_checkpoint_aws import AgentCoreMemoryStore

from agent.mcp_call import Refused

FOUND = 5  # memories a search returns at most
UNREACHABLE = (BotoCoreError, ClientError)
log = logging.getLogger(__name__)


def store(setting: str = "UNDERCOVER_MEMORY_ID") -> BaseStore | None:
    """A memory, in the AWS CLI's region, or none when its setting isn't there: the
    claim agent's by default, read when a claim's graph is built."""
    memory_id = os.getenv(setting)
    if not memory_id:
        return None
    region = boto3.Session().region_name
    return AgentCoreMemoryStore(memory_id=memory_id, region_name=region)


def claim_message(claim: dict[str, Any]) -> str:
    """What memory keeps of a claim: its summary, the benefit claimed, the incident's
    date and place, and the items, never the story or the documents."""
    items = "; ".join(
        f"{i['description']} (${i['amount']:,.2f})" for i in claim["items"]
    )
    return (
        f"Claim {claim['claim_id']}, filed {claim['submitted_on']}: "
        f"{claim['summary']}. "
        f"Benefit claimed: {claim['claim_type']}. "
        f"Incident on {claim['incident_date']} in {claim['incident_location']}. "
        f"Items claimed: {items}."
    )


def decision_message(decided: dict[str, Any]) -> str:
    """What memory keeps of the agent's decision on a claim."""
    return (
        f"Decision on {decided['claim_id']}: {decided['decision']}, payout "
        f"${decided['payout'] or 0:,.2f}, under {decided['section']}. "
        f"{decided['reason']}"
    )


def save(memory: BaseStore, decided: dict[str, Any]) -> list[str] | None:
    """Save a decided claim as two events, the customer as the actor and the claim as
    the session: the claim as the customer's message and the decision as the agent's.
    Returns what was saved, or none when AgentCore can't be reached."""
    claim = decided["claim"]
    session = (claim["customer_id"], claim["claim_id"])
    saved = [claim_message(claim), decision_message(decided)]
    try:
        memory.put(session, "claim", {"message": HumanMessage(saved[0])})
        memory.put(session, "decision", {"message": AIMessage(saved[1])})
    except UNREACHABLE as error:
        log.warning("Couldn't save %s to memory: %s", claim["claim_id"], error)
        return None
    return saved


def search(memory: BaseStore, customer_id: str, claim_id: str, query: str) -> str:
    """Search what we remember about one customer, leaving out the summary of the
    claim being worked."""
    try:
        found = memory.search(("customers", customer_id), query=query, limit=FOUND)
    except UNREACHABLE as error:
        raise Refused(f"Memory can't be reached: {error}") from error
    own = f"/claims/{claim_id}/"
    return json.dumps(
        [
            item.value["content"]
            for item in found
            if not any(own in n for n in item.value.get("namespaces", []))
        ]
    )
