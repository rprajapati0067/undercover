"""The Copilot's wait for the claim agent's work, and its check of the success
criteria, both in code: the model is never called while it waits, and never works
out a figure."""

import time
from typing import Any

from langchain_core.tools import BaseTool, tool

from agent.backend_api import BackendError
from agent.copilot.tools import Runtime, app, text

EVERY = 5  # seconds between reads of the run
LONGEST = 15 * 60  # seconds before the Copilot says the work is still going
STRAIGHT_THROUGH = 0.7
WHERE = {
    "dispatch": "the Queue page",
    "evaluation": "the Scoreboard",
}
sleep = time.sleep  # stubbed in tests
clock = time.monotonic


def wait(runtime: Runtime, run_id: int) -> dict[str, Any]:
    """Read the run every five seconds until it ends or 15 minutes pass, and give
    it as it stands."""
    began = clock()
    while True:
        run = app(runtime, "GET", f"/api/runs/{run_id}")
        if run["status"] != "running" or clock() - began >= LONGEST:
            return run
        sleep(EVERY)


def outcome(run: dict[str, Any]) -> dict[str, Any]:
    """How a run ended, or that it's still going and where to follow it."""
    found: dict[str, Any] = {"run_id": run["run_id"], "status": run["status"]}
    if run["status"] == "running":
        found["note"] = (
            f"Still going after 15 minutes: follow it on {WHERE[run['kind']]}."
        )
    if run.get("stop_reason"):
        found["stop_reason"] = run["stop_reason"]
    return found


def needs_the_handler(runtime: Runtime) -> dict[str, Any]:
    """What needs a handler in the queue: payouts held for sign-off, claims
    referred or left for a handler, and claims sent back the agent hasn't worked."""
    queue = app(runtime, "GET", "/api/claims")

    def brief(claim: dict[str, Any]) -> dict[str, Any]:
        keep = ("claim_id", "customer_name", "claim_type", "payout", "reason")
        return {k: claim.get(k) for k in keep}

    return {
        "held_for_sign_off": [
            brief(c) for c in queue if c["status"] == "awaiting_signoff"
        ],
        "referred_or_left_for_a_handler": [
            brief(c)
            for c in queue
            if c["status"] == "handler"
            or (c["status"] == "decided" and c["decision"] == "refer")
        ],
        "sent_back_not_yet_worked": [
            brief(c) for c in queue if c["status"] == "sent_back"
        ],
    }


def evaluation_measures(runtime: Runtime, run_id: int) -> dict[str, Any]:
    """An evaluation's measures, without the handlers' decisions on each claim."""
    for evaluation in app(runtime, "GET", "/api/evaluations"):
        if evaluation["run_id"] == run_id:
            return evaluation["measures"]
    return {}


def percent(value: float) -> str:
    """A share as a whole percentage."""
    return f"{value:.0%}"


def over_the_limit(runtime: Runtime) -> dict[str, Any]:
    """The third criterion, from the app's count of payouts over the limit."""
    count = app(runtime, "GET", "/api/payouts/over-limit")
    paid, signed = count["paid_over_limit"], count["signed_off"]
    criterion = {
        "criterion": "Over the limit",
        "target": (
            "every payout over the approval limit"
            f" (${count['approval_limit']:,.2f}) signed off by a person"
        ),
        "figure": f"{signed} of {paid} signed off",
        "met": signed == paid,
    }
    if paid == 0:
        criterion["note"] = (
            "Nothing has been paid over the approval limit yet, so no payout has"
            " needed a sign-off."
        )
    return criterion


def held_out_criteria(
    runtime: Runtime, settings: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The first two criteria, from an evaluation of the whole held-out set with the
    settings' claim agents, and how that evaluation went."""
    objective = settings["objectives"]["accuracy"]
    criteria: list[dict[str, Any]] = [
        {
            "criterion": "Straight through",
            "target": f"at least {percent(STRAIGHT_THROUGH)}",
        },
        {"criterion": "Accuracy", "target": f"at least {percent(objective)}"},
    ]
    body = {
        "set_name": "held_out",
        "tiny": False,
        "concurrency": settings["claim_agents"],
    }
    try:
        started = app(runtime, "POST", "/api/evaluations", body)
    except BackendError as error:
        reason = f"The app refused to start the evaluation: {error}"
        return no_figures(criteria, reason), {"status": "refused", "reason": reason}
    run = outcome(wait(runtime, started["run_id"]))
    if run["status"] != "finished":
        reason = run.get("note") or (
            f"The evaluation {run['status']}"
            + (f": {run['stop_reason']}" if run.get("stop_reason") else "")
        )
        return no_figures(criteria, reason), run | {"reason": reason}
    measures = evaluation_measures(runtime, run["run_id"])
    figures = (measures.get("straight_through"), measures.get("accuracy"))
    for criterion, figure, target in zip(
        criteria, figures, (STRAIGHT_THROUGH, objective), strict=True
    ):
        criterion["figure"] = None if figure is None else percent(figure)
        criterion["met"] = figure is not None and figure >= target
    return criteria, run


def no_figures(criteria: list[dict[str, Any]], reason: str) -> list[dict[str, Any]]:
    """Criteria with no figures, and why."""
    return [c | {"figure": None, "met": None, "note": reason} for c in criteria]


def work_tools() -> list[BaseTool]:
    """The waits and the check of the success criteria."""

    @tool
    def wait_for_run(run_id: int, runtime: Runtime) -> str:
        """Wait for a dispatch or evaluation to end, for up to 15 minutes, without
        calling you meanwhile. For a dispatch, it gives what needs the handler; for
        an evaluation, its measures."""
        run = wait(runtime, run_id)
        found = outcome(run)
        if run["kind"] == "dispatch":
            found["needs_the_handler"] = needs_the_handler(runtime)
        elif run["status"] == "finished":
            found["measures"] = evaluation_measures(runtime, run_id)
        return text(found)

    @tool
    def check_success_criteria(runtime: Runtime) -> str:
        """Check the three success criteria we agreed: it evaluates the whole
        held-out set with the settings' claim agents, waits for it, and gives each
        criterion's target, figure and whether it's met, worked out in code."""
        settings = app(runtime, "GET", "/api/settings")
        criteria, evaluation = held_out_criteria(runtime, settings)
        third = over_the_limit(runtime)
        everything = [*criteria, third]
        return text(
            {
                "criteria": everything,
                "all_met": all(c["met"] is True for c in everything),
                "evaluation": evaluation,
            }
        )

    return [wait_for_run, check_success_criteria]
