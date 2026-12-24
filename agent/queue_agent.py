"""The queue agent: one run that works the waiting claims through claim subagents."""

from collections.abc import Callable
from typing import Any, Literal

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.types import Command
from pydantic import BaseModel

from agent import main
from agent.backend_api import BackendError, call
from agent.checkpoint import checkpointer
from agent.main import carry_on, instructions, model, reply, work_claim
from agent.tracing import thread_config

Middleware = AgentMiddleware[Any, Any, Any]
ToolHandler = Callable[[ToolCallRequest], ToolMessage | Command]
QUEUE_RECURSION_LIMIT = 1000


def resilience() -> list[Middleware]:
    """Retry model errors and timeouts, and backend calls that did not get through."""
    return [
        ToolRetryMiddleware(
            retry_on=(httpx.TransportError,),
            initial_delay=main.RETRY_DELAY,
            jitter=False,
        ),
        ModelRetryMiddleware(
            on_failure="error", initial_delay=main.RETRY_DELAY, jitter=False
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


class Todo(BaseModel):
    claim_id: str
    title: str
    status: Literal["todo", "in_progress", "done", "handler"]


def queue_tools(run_id: int, claim_llm: BaseChatModel | None) -> list[BaseTool]:
    """Return the queue agent's tools, each bound to its run."""

    @tool
    def list_waiting_claims() -> str:
        """List the claims waiting in the queue."""
        claims = [c for c in call("GET", "/api/claims") if c["status"] == "waiting"]
        return "\n".join(
            f"{c['claim_id']} | {c['claim_type']} | ${c['amount_claimed']:,.2f} | "
            f"attempts {c['attempts']} | {c['summary']}"
            for c in claims
        )

    @tool
    def write_todos(items: list[Todo]) -> str:
        """Replace the to-do list for this run, one item per claim."""
        body = {"items": [item.model_dump() for item in items]}
        call("PUT", f"/api/runs/{run_id}/todos", body)
        return f"To-do list saved with {len(items)} items."

    @tool(name_or_callable="work_claim")
    def work(claim_id: str) -> str:
        """Hand one claim to a claim agent that works it and reports back in a line."""
        return work_claim(claim_id, run_id, claim_llm)

    @tool
    def finish_run(summary: str) -> str:
        """Finish the run with a short summary for the handlers."""
        call("POST", f"/api/runs/{run_id}/finish", {"summary": summary})
        return "Run finished."

    return [list_waiting_claims, write_todos, work, finish_run]


def carry_on_stopped(llm: BaseChatModel | None = None) -> list[str]:
    """Carry on every claim that was stopped partway or signed off while away."""
    stopped = [
        c["claim_id"]
        for c in call("GET", "/api/claims")
        if c["status"] == "in_progress" and c["thread_id"]
    ]
    return [carry_on(claim_id, None, llm) for claim_id in stopped]


def run_queue(
    cap: int,
    llm: BaseChatModel | None = None,
    claim_llm: BaseChatModel | None = None,
) -> str:
    """Work the waiting claims, at most cap of them (0 for all), and return the
    summary; a run that was stopped is finished first, in place of a new one."""
    current = call("GET", "/api/runs/current") or {}
    stopped = current.get("status") == "running"
    if stopped:
        run_id, cap = current["run_id"], current["cap"]
    else:
        run_id = call("POST", "/api/runs", {"cap": cap})["run_id"]
    middleware: list[Middleware] = [Refusals(), *resilience()]
    agent = create_agent(
        llm or model(),
        tools=queue_tools(run_id, claim_llm),
        system_prompt=instructions("queue"),
        middleware=middleware,
        checkpointer=checkpointer(),
    )
    config = thread_config(f"run-{run_id}", QUEUE_RECURSION_LIMIT, run_id)
    if stopped and agent.get_state(config).next:
        result = agent.invoke(None, config, durability="sync")
    else:
        limit = f"at most {cap} claims" if cap else "every waiting claim"
        message = {"role": "user", "content": f"Run {run_id}: work {limit}."}
        result = agent.invoke({"messages": [message]}, config, durability="sync")
    summary = call("GET", "/api/runs/current")["summary"] or reply(result)
    return (
        f"Finished run {run_id}, which was stopped.\n{summary}" if stopped else summary
    )


def todo(claim_id: str, status: str) -> dict[str, str]:
    """A to-do item for one named claim."""
    return {"claim_id": claim_id, "title": f"Work {claim_id}", "status": status}


def run_claims(claim_ids: list[str], llm: BaseChatModel | None = None) -> str:
    """Work the named claims in one run, retrying each once, and return their lines."""
    statuses = {c["claim_id"]: c["status"] for c in call("GET", "/api/claims")}
    skipped = [
        f"{claim_id} is {statuses[claim_id]}, not waiting."
        for claim_id in claim_ids
        if statuses[claim_id] != "waiting"
    ]
    waiting = [claim_id for claim_id in claim_ids if statuses[claim_id] == "waiting"]
    if not waiting:
        return "\n".join(skipped)
    run_id = call("POST", "/api/runs", {"cap": len(waiting)})["run_id"]
    items = {claim_id: todo(claim_id, "todo") for claim_id in waiting}
    lines = []
    for claim_id in waiting:
        items[claim_id] = todo(claim_id, "in_progress")
        call("PUT", f"/api/runs/{run_id}/todos", {"items": list(items.values())})
        line = work_claim(claim_id, run_id, llm)
        if call("GET", f"/api/claims/{claim_id}")["status"] == "waiting":
            line = work_claim(claim_id, run_id, llm)
        status = call("GET", f"/api/claims/{claim_id}")["status"]
        items[claim_id] = todo(claim_id, "handler" if status == "handler" else "done")
        lines.append(line)
    call("PUT", f"/api/runs/{run_id}/todos", {"items": list(items.values())})
    call("POST", f"/api/runs/{run_id}/finish", {"summary": "\n".join(lines)})
    return "\n".join(skipped + lines)
