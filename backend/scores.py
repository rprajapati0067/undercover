"""Scoring an evaluation against the handlers' decisions, with the labs' measures."""

from typing import Any

MEASURES = (
    "decision_accuracy",
    "accuracy",
    "cost_of_mistakes",
    "straight_through",
    "cost_per_claim",
    "seconds_per_claim",
    "grade",
)
WRONGFUL_DECLINE = 1500
NEEDLESS_REFERRAL = 50


def is_right(decision: str, payout: float, expected: dict[str, Any]) -> bool:
    """True when the decision matches the handler's, the payout within a dollar."""
    same = decision == expected["decision"]
    return same and abs(payout - expected["payout"]) <= 1


def mistake_cost(decision: str, payout: float, expected: dict[str, Any]) -> float:
    """What the agent's answer costs UnderCover, against the handler's decision."""
    if decision == expected["decision"]:
        return abs(payout - expected["payout"]) if decision == "approve" else 0
    if decision == "decline":
        return WRONGFUL_DECLINE
    if decision == "approve":
        return payout
    return NEEDLESS_REFERRAL


def score(row: dict[str, Any]) -> dict[str, Any]:
    """One claim's scores; a claim the agent didn't decide counts as a referral."""
    decision, payout = row["decision"] or "refer", row["payout"] or 0.0
    expected = {"decision": row["handler_decision"], "payout": row["handler_payout"]}
    return row | {
        "right": is_right(decision, payout, expected),
        "mistake_cost": mistake_cost(decision, payout, expected),
    }


def average_grade(rows: list[dict[str, Any]]) -> float | None:
    """The judge's average grade, leaving out claims it couldn't grade."""
    graded = [r["grade"] for r in rows if r.get("grade") is not None]
    return sum(graded) / len(graded) if graded else None


def measures(rows: list[dict[str, Any]], seconds: float) -> dict[str, float | None]:
    """The scores for a whole evaluation: quality, cost and time."""
    count = len(rows)
    if not count:
        return dict.fromkeys(MEASURES) | {"seconds": seconds, "judge_cost": 0.0}
    return {
        "decision_accuracy": sum(
            (r["decision"] or "refer") == r["handler_decision"] for r in rows
        )
        / count,
        "accuracy": sum(r["right"] for r in rows) / count,
        "cost_of_mistakes": sum(r["mistake_cost"] for r in rows),
        "straight_through": sum(r["decision"] not in (None, "refer") for r in rows)
        / count,
        "cost_per_claim": sum(r["cost"] for r in rows) / count,
        "seconds_per_claim": sum(r["seconds"] for r in rows) / count,
        "grade": average_grade(rows),
        "seconds": seconds,
        "judge_cost": sum(r.get("judge_cost", 0.0) for r in rows),
    }
