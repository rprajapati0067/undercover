"""Scoring an evaluation against the handlers' decisions, with the labs' measures."""

from typing import Any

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


def measures(rows: list[dict[str, Any]], seconds: float) -> dict[str, float]:
    """The scores for a whole evaluation: quality, cost and time."""
    count = len(rows)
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
        "seconds": seconds,
    }
