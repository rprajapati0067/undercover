"""The direct route: the app's operations over HTTP with the agent's API key, and
the context layer's tools over MCP, unsigned."""

import json
import os
from typing import Any
from urllib.parse import urlencode

from agent.backend_api import BackendError, call
from agent.mcp_call import Refused
from agent.mcp_call import call_tool as call_mcp_tool

APP = "undercover-app"
CONTEXT_URL = "http://127.0.0.1:8006/mcp"  # unless UNDERCOVER_CONTEXT names it
OPERATIONS = {
    "get_claim": ("GET", "/api/claims/{claim_id}"),
    "get_policy": ("GET", "/api/policies/{policy_id}"),
    "get_claim_history": ("GET", "/api/customers/{customer_id}/claims"),
    "calculate_payout": ("POST", "/api/claims/{claim_id}/payout"),
    "record_decision": ("POST", "/api/claims/{claim_id}/decision"),
    "pay_claim": ("POST", "/api/claims/{claim_id}/pay"),
}


def request(operation: str, arguments: dict[str, Any]) -> tuple[str, str, Any]:
    """The method, path and body of an operation: its path's inputs fill the path,
    and the rest go in the query of a read or the body of a write."""
    method, template = OPERATIONS[operation]
    path = template.format(**arguments)
    rest = {k: v for k, v in arguments.items() if "{" + k + "}" not in template}
    if method == "GET":
        return method, f"{path}?{urlencode(rest)}" if rest else path, None
    return method, path, rest


def context_url() -> str:
    """The context layer's address on the laptop."""
    return os.getenv("UNDERCOVER_CONTEXT") or CONTEXT_URL


def call_tool(target: str, operation: str, arguments: dict[str, Any]) -> str:
    """Call one of the app's operations, or one of the context layer's tools, and
    return its answer as text."""
    if target != APP:
        return call_mcp_tool(context_url(), operation, arguments)
    try:
        return json.dumps(call(*request(operation, arguments)))
    except BackendError as error:
        raise Refused(str(error)) from error
