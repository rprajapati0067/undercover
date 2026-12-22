"""The UnderCover Agent: the claim agent that works one claim."""

import json
import os
from collections.abc import Callable
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from langchain_openai import ChatOpenAI
from langgraph.types import Command
from pydantic import SecretStr

from agent.backend_api import BackendError, call
from backend.payout import Benefit, Line

load_dotenv(override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
RETRY_DELAY = 2.0
CLAIM_MODEL_CALLS = 30
DOCUMENT_NAMES = {"wording": "Policy wording", "manual": "Claims manual"}
Document = Literal["wording", "manual"]
Middleware = AgentMiddleware[Any, Any, Any]
ToolHandler = Callable[[ToolCallRequest], ToolMessage | Command]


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


def resilience() -> list[Middleware]:
    """Retry model errors and timeouts, and backend calls that did not get through."""
    return [
        ToolRetryMiddleware(
            retry_on=(httpx.TransportError,),
            initial_delay=RETRY_DELAY,
            jitter=False,
        ),
        ModelRetryMiddleware(
            on_failure="error", initial_delay=RETRY_DELAY, jitter=False
        ),
    ]


class Refusals(AgentMiddleware):
    """Pass the backend's refusals back to the model, so it can act on them."""

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: ToolHandler
    ) -> ToolMessage | Command:
        try:
            return handler(request)
        except BackendError as error:
            return ToolMessage(
                content=f"Refused: {error}",
                tool_call_id=request.tool_call["id"],
                status="error",
            )


class ClaimSteps(AgentMiddleware):
    """Record each tool call on the claim as a step, and each section read."""

    def __init__(self, claim_id: str) -> None:
        super().__init__()
        self.claim_id = claim_id

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: ToolHandler
    ) -> ToolMessage | Command:
        result = handler(request)
        name, args = request.tool_call["name"], request.tool_call["args"]
        content = result.text if isinstance(result, ToolMessage) else str(result)
        if name == "read_section" and not content.startswith("Refused"):
            title = json.loads(content)["title"]
            document = DOCUMENT_NAMES[args["document"]]
            step("read", f"{document} section {args['number']}: {title}", self.claim_id)
        else:
            step("tool", f"{name} {json.dumps(args)} -> {content[:500]}", self.claim_id)
        return result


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

    @tool
    def pay_claim(amount: float) -> str:
        """Pay an approved claim its payout."""
        return json.dumps(
            call("POST", f"/api/claims/{claim_id}/pay", {"amount": amount})
        )

    return [
        get_claim,
        list_sections,
        read_section,
        calculate_payout,
        record_decision,
        pay_claim,
    ]


def instructions(name: str) -> str:
    """Return the agent's instructions for the queue or a claim."""
    return call("GET", "/api/instructions")[name]


def reply(result: dict[str, Any]) -> str:
    """Return the agent's final reply."""
    return result["messages"][-1].text


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim from a clean start and return the agent's final reply."""
    middleware: list[Middleware] = [
        ClaimSteps(claim_id),
        Refusals(),
        *resilience(),
        ModelCallLimitMiddleware(run_limit=CLAIM_MODEL_CALLS, exit_behavior="end"),
    ]
    agent = create_agent(
        llm or model(),
        tools=claim_tools(claim_id),
        system_prompt=instructions("claim"),
        middleware=middleware,
    )
    result = agent.invoke(
        {"messages": [{"role": "user", "content": f"Work claim {claim_id}."}]},
        config={"configurable": {"thread_id": thread_id}, "recursion_limit": 100},
    )
    text = reply(result)
    step("reply", text, claim_id)
    return text
