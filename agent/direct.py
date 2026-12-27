"""The direct route: the app's operations over HTTP with the agent's API key."""

import json
from typing import Any
from urllib.parse import urlencode

from agent.backend_api import BackendError, call
from agent.mcp_call import Refused

APP = "undercover-app"
OPERATIONS = {
    "get_claim": ("GET", "/api/claims/{claim_id}"),
    "get_policy": ("GET", "/api/policies/{policy_id}"),
    "get_claim_history": ("GET", "/api/customers/{customer_id}/claims"),
    "search_documents": ("GET", "/api/documents/search"),
    "read_section": ("GET", "/api/documents/{document}/sections/{number}"),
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


def call_tool(target: str, operation: str, arguments: dict[str, Any]) -> str:
    """Call one of the app's operations and return its answer as text."""
    try:
        return json.dumps(call(*request(operation, arguments)))
    except BackendError as error:
        raise Refused(str(error)) from error
