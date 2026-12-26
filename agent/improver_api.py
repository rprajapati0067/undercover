"""The improver's client for the backend: the scores and the round's records, which
the claim agent's tools never reach."""

from typing import Any

from agent.backend_api import call


def create_round(handler_id: str) -> dict[str, Any]:
    """Create a round with the settings and recipe in force."""
    return call("POST", "/api/improver/rounds", {"handler_id": handler_id})


def get_round(round_id: int) -> dict[str, Any]:
    """A round as the backend has it."""
    return call("GET", f"/api/improver/rounds/{round_id}")


def read_results(round_id: int) -> dict[str, Any]:
    """What the improver works from: held-out scores only, evaluation-set detail."""
    return call("GET", f"/api/improver/rounds/{round_id}/results")


def set_stage(round_id: int, stage: str, progress: str | None = None) -> None:
    """Record where a round has got to."""
    body = {"stage": stage, "progress": progress}
    call("PUT", f"/api/improver/rounds/{round_id}/stage", body)


def record_proposal(round_id: int, kind: str, args: dict[str, str]) -> None:
    """Record a proposal waiting for a handler."""
    body = {"kind": kind, "args": args}
    call("POST", f"/api/improver/rounds/{round_id}/proposal", body)


def record_review(round_id: int, review: dict[str, str]) -> None:
    """Record a handler's review before the improver hears of it."""
    call("POST", f"/api/improver/rounds/{round_id}/reviews", review)


def save_version(round_id: int, change: dict[str, str]) -> int:
    """Save an approved change as a new version, and return its number."""
    saved = call("POST", f"/api/improver/rounds/{round_id}/versions", change)
    return saved["version"]


def save_recipe(round_id: int, recipe: dict[str, str]) -> int:
    """Save an approved recipe, and return its version."""
    return call("POST", f"/api/improver/rounds/{round_id}/recipes", recipe)["version"]


def record_usage(round_id: int, usage: dict[str, float]) -> None:
    """Record one of the improver's model calls."""
    call("POST", f"/api/improver/rounds/{round_id}/usage", usage)


def plan_evaluations(round_id: int, version: int, claims: int) -> str | None:
    """Why the round can't afford to evaluate a version, or None if it can."""
    body = {"version": version, "claims": claims}
    plan = call("POST", f"/api/improver/rounds/{round_id}/evaluations", body)
    return plan["why"]


def decide(round_id: int) -> dict[str, Any]:
    """Ask the backend to keep or roll back the version the round tried."""
    return call("POST", f"/api/improver/rounds/{round_id}/verdict")


def finish(round_id: int) -> None:
    """Mark a round finished."""
    call("POST", f"/api/improver/rounds/{round_id}/finish")


def create_evaluation(round_id: int, version: int, set_name: str, n: int) -> int:
    """Create one of a round's whole-set evaluations of a version."""
    body = {
        "kind": "evaluation",
        "concurrency": n,
        "set_name": set_name,
        "tiny": False,
        "version": version,
        "round_id": round_id,
    }
    return call("POST", "/api/runs", body)["run_id"]


def model_name() -> str | None:
    """The one model the platform runs on, if MODEL_NAME is set."""
    return call("GET", "/api/configurations")["model_name"]
