"""The dispatcher: works a run's claims with up to N claim agents at once, no model."""

import operator
from typing import Annotated, Any, TypedDict, cast

from langchain_core.language_models import BaseChatModel
from langgraph.errors import NodeError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, Send

from agent import main
from agent.backend_api import call

RETRY_DELAY = 15.0  # then 30 and 60 seconds, to ride out a one-minute rate limit
RETRY_ATTEMPTS = 4
resuming: set[str] = set()  # claims the service is carrying on after a sign-off


class Dispatch(TypedDict):
    """What the dispatcher keeps for one run."""

    run_id: int
    claims: list[str]
    results: Annotated[list, operator.add]


class Job(TypedDict):
    """One claim for a claim agent to work, in its run."""

    claim_id: str
    run_id: int


def line(claim_id: str, text: str) -> dict[str, Any]:
    """A result for the run: one line about one claim."""
    return {"results": [{"claim_id": claim_id, "line": text}]}


def dispatcher(llm: BaseChatModel | None = None) -> CompiledStateGraph:
    """Build the dispatcher's graph: list the claims, then one claim agent for each."""

    def list_claims(state: Dispatch) -> dict[str, Any]:
        """The claims to work in this run, leaving out any being resumed."""
        taken = call("POST", f"/api/runs/{state['run_id']}/work")
        return {"claims": [claim_id for claim_id in taken if claim_id not in resuming]}

    def fan_out(state: Dispatch) -> list[Send]:
        """Send each claim to a claim agent."""
        return [
            Send("work_claim", Job(claim_id=claim_id, run_id=state["run_id"]))
            for claim_id in state["claims"]
        ]

    def work_claim(state: Job) -> dict[str, Any]:
        """Work one claim, and once more if it failed and went back to the queue."""
        claim_id, run_id = state["claim_id"], state["run_id"]
        allowed = call("GET", f"/api/runs/{run_id}/next")
        if not allowed["go"]:
            return line(claim_id, f"{claim_id}: not started. {allowed['why']}")
        text = main.work_claim(claim_id, run_id, llm)
        if call("GET", f"/api/claims/{claim_id}")["status"] == "waiting":
            text = main.work_claim(claim_id, run_id, llm)
        return line(claim_id, text)

    def still_in_progress(state: Job, error: NodeError) -> dict[str, Any]:
        """Leave a claim in progress for the next dispatch once its retries run out."""
        text = (
            f"Still in progress after {RETRY_ATTEMPTS} tries "
            f"({main.error_text(error.error)}). The next dispatch carries it on."
        )
        claim_id = state["claim_id"]
        main.step("error", text, claim_id)
        return line(claim_id, f"{claim_id}: {text}")

    builder = StateGraph(Dispatch)
    builder.add_node("list_claims", list_claims)
    builder.add_node(
        "work_claim",
        work_claim,
        retry_policy=RetryPolicy(
            initial_interval=RETRY_DELAY,
            max_attempts=RETRY_ATTEMPTS,
            jitter=False,
            retry_on=main.PASSED_ON,
        ),
        # LangGraph's types don't yet include handlers that take a NodeError
        error_handler=cast(Any, still_in_progress),
    )
    builder.add_edge(START, "list_claims")
    builder.add_conditional_edges("list_claims", fan_out, ["work_claim"])
    builder.add_edge("work_claim", END)
    return builder.compile()


def dispatch(run_id: int, n: int, llm: BaseChatModel | None = None) -> list[str]:
    """Work a run's claims with up to n claim agents at once, then finish the run."""
    start = Dispatch(run_id=run_id, claims=[], results=[])
    result = dispatcher(llm).invoke(start, {"max_concurrency": n})
    call("POST", f"/api/runs/{run_id}/finish")
    return [r["line"] for r in result["results"]]
