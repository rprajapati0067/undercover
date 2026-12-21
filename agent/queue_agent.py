"""The queue agent: one run that works the waiting claims through claim subagents."""

import uuid
from typing import Literal

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel

from agent.backend_api import BackendError, call
from agent.main import Middleware, Refusals, instructions, model, reply, resilience, run


class Todo(BaseModel):
    claim_id: str
    title: str
    status: Literal["todo", "in_progress", "done", "handler"]


def report(claim: dict) -> str:
    """Describe a worked claim in one line."""
    line = f"{claim['claim_id']}: {claim['decision']}"
    if claim["decision"] == "approve":
        line += f", payout ${claim['payout']:,.2f}"
        line += ", paid" if claim["paid"] else ", waiting for a handler's sign-off"
    return line


def failed(claim_id: str, error: str) -> str:
    """Record a failed attempt and describe it in one line."""
    claim = call("POST", f"/api/claims/{claim_id}/fail", {"error": error})
    if claim["status"] == "handler":
        return f"{claim_id}: failed twice ({error}). Left for a handler."
    return f"{claim_id}: failed ({error}). Back in the queue to try again."


def work_claim(run_id: int, claim_id: str, llm: BaseChatModel | None) -> str:
    """Hand one claim to a fresh claim agent and report the outcome in one line."""
    try:
        call("POST", f"/api/claims/{claim_id}/start", {"run_id": run_id})
    except BackendError as error:
        return f"{claim_id}: not started. {error}"
    try:
        run(claim_id, f"{claim_id}-{uuid.uuid4().hex[:8]}", llm)
    except Exception as error:  # one bad claim must not stop the run
        return failed(claim_id, f"{type(error).__name__}: {error}"[:300])
    claim = call("GET", f"/api/claims/{claim_id}")
    if claim["status"] == "in_progress":
        return failed(claim_id, "Finished without recording a decision")
    return report(claim)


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
        return work_claim(run_id, claim_id, claim_llm)

    @tool
    def finish_run(summary: str) -> str:
        """Finish the run with a short summary for the handlers."""
        call("POST", f"/api/runs/{run_id}/finish", {"summary": summary})
        return "Run finished."

    return [list_waiting_claims, write_todos, work, finish_run]


def run_queue(
    cap: int,
    llm: BaseChatModel | None = None,
    claim_llm: BaseChatModel | None = None,
) -> str:
    """Work the waiting claims, at most cap of them (0 for all); return the summary."""
    run_id = call("POST", "/api/runs", {"cap": cap})["run_id"]
    middleware: list[Middleware] = [Refusals(), *resilience()]
    agent = create_agent(
        llm or model(),
        tools=queue_tools(run_id, claim_llm),
        system_prompt=instructions("queue"),
        middleware=middleware,
    )
    limit = f"at most {cap} claims" if cap else "every waiting claim"
    result = agent.invoke(
        {"messages": [{"role": "user", "content": f"Run {run_id}: work {limit}."}]},
        config={
            "configurable": {"thread_id": f"run-{run_id}"},
            "recursion_limit": 1000,
        },
    )
    return call("GET", "/api/runs/current")["summary"] or reply(result)


def run_one(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one named claim in a run of its own and return its line."""
    status = call("GET", f"/api/claims/{claim_id}")["status"]
    if status != "waiting":
        return f"{claim_id} is {status}, not waiting."
    run_id = call("POST", "/api/runs", {"cap": 1})["run_id"]
    line = work_claim(run_id, claim_id, llm)
    if call("GET", f"/api/claims/{claim_id}")["status"] == "waiting":
        line = work_claim(run_id, claim_id, llm)
    status = call("GET", f"/api/claims/{claim_id}")["status"]
    todo = {
        "claim_id": claim_id,
        "title": f"Work {claim_id}",
        "status": "handler" if status == "handler" else "done",
    }
    call("PUT", f"/api/runs/{run_id}/todos", {"items": [todo]})
    call("POST", f"/api/runs/{run_id}/finish", {"summary": line})
    return line
