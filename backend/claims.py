"""Claims: the queue, each claim's lifecycle and its steps."""

import json
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.db import get_db, record
from backend.payout import Payout, PayoutRequest, work_out_payout

router = APIRouter(prefix="/api/claims")
Db = Annotated[sqlite3.Connection, Depends(get_db)]
MAX_ATTEMPTS = 2


class StartClaim(BaseModel):
    run_id: int


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float
    reason: str
    section: str


class Payment(BaseModel):
    amount: float


class SignOff(BaseModel):
    handler_id: str


class Failure(BaseModel):
    error: str


class NewStep(BaseModel):
    kind: Literal["tool", "read", "reply", "error"]
    text: str


def find(db: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    """Return a claim's row, or raise 404."""
    row = db.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"No claim {claim_id}")
    return row


def expect_status(row: sqlite3.Row, status: str) -> None:
    """Raise 409 unless the claim has the given status."""
    if row["status"] != status:
        raise HTTPException(409, f"{row['claim_id']} is {row['status']}, not {status}")


def summary(row: sqlite3.Row) -> dict[str, Any]:
    """Return a claim's place in the queue and its outcome."""
    return {
        key: row[key]
        for key in (
            "claim_id",
            "status",
            "attempts",
            "decision",
            "payout",
            "reason",
            "section",
            "signed_off_by",
            "error",
        )
    } | {"paid": bool(row["paid"])}


def add(db: sqlite3.Connection, claim_id: str, kind: str, text: str) -> None:
    """Record a step on a claim."""
    db.execute(
        "INSERT INTO steps (claim_id, kind, text) VALUES (?, ?, ?)",
        (claim_id, kind, text),
    )


def fail(db: sqlite3.Connection, row: sqlite3.Row, error: str) -> str:
    """Count a failed attempt: back to the queue, or to a handler the second time."""
    attempts = row["attempts"] + 1
    status = "handler" if attempts >= MAX_ATTEMPTS else "waiting"
    db.execute(
        "UPDATE claims SET status = ?, attempts = ?, error = ? WHERE claim_id = ?",
        (status, attempts, error, row["claim_id"]),
    )
    add(db, row["claim_id"], "error", f"Attempt {attempts} failed: {error}")
    return status


@router.get("", operation_id="list_claims")
def list_claims(db: Db) -> list[dict[str, Any]]:
    """List the claims in queue order with where each one stands."""
    rows = db.execute("SELECT * FROM claims ORDER BY position").fetchall()
    result = []
    for row in rows:
        claim = json.loads(row["data"])
        customer = record(db, "customers", claim["customer_id"])
        result.append(
            summary(row)
            | {
                "claim_type": claim["claim_type"],
                "customer_name": customer["name"],
                "summary": claim["summary"],
                "amount_claimed": claim["amount_claimed"],
            }
        )
    return result


@router.get("/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str, db: Db) -> dict[str, Any]:
    """Get a claim with its policy, plan, customer and claim history."""
    row = find(db, claim_id)
    claim = json.loads(row["data"])
    policy = record(db, "policies", claim["policy_id"])
    plans = record(db, "plans", "all")
    plan = next(p for p in plans["plans"] if p["plan"] == policy["plan"])
    return summary(row) | {
        "claim": claim,
        "policy": policy,
        "plan": plan
        | {
            "deductible_applies_to": plans["deductible_applies_to"],
            "add_ons": [
                a for a in plans["add_ons"] if a["add_on"] in policy["add_ons"]
            ],
        },
        "customer": record(db, "customers", claim["customer_id"]),
    }


@router.post("/{claim_id}/payout", operation_id="calculate_payout")
def calculate_payout(claim_id: str, body: PayoutRequest, db: Db) -> Payout:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    claim = json.loads(find(db, claim_id)["data"])
    return work_out_payout(record(db, "policies", claim["policy_id"]), body)


@router.post("/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str, body: StartClaim, db: Db) -> dict[str, Any]:
    """Start work on a waiting claim as part of a run."""
    row = find(db, claim_id)
    expect_status(row, "waiting")
    run = db.execute("SELECT * FROM runs WHERE run_id = ?", (body.run_id,)).fetchone()
    if run is None or run["status"] != "running":
        raise HTTPException(409, f"Run {body.run_id} is not running")
    started = {
        r["claim_id"]
        for r in db.execute(
            "SELECT claim_id FROM run_claims WHERE run_id = ?", (body.run_id,)
        )
    }
    if run["cap"] and claim_id not in started and len(started) >= run["cap"]:
        raise HTTPException(
            409, f"Run {body.run_id} has reached its cap of {run['cap']}"
        )
    db.execute(
        "INSERT OR IGNORE INTO run_claims VALUES (?, ?)", (body.run_id, claim_id)
    )
    db.execute(
        "UPDATE claims SET status = 'in_progress', run_id = ? WHERE claim_id = ?",
        (body.run_id, claim_id),
    )
    return summary(find(db, claim_id))


@router.post("/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: Decision, db: Db) -> dict[str, Any]:
    """Record the decision on a claim in progress."""
    row = find(db, claim_id)
    expect_status(row, "in_progress")
    if body.decision != "approve" and body.payout != 0:
        raise HTTPException(422, "Only an approval has a payout")
    limit = record(db, "company", "company")["payout_approval_limit"]
    over = body.decision == "approve" and body.payout > limit
    db.execute(
        "UPDATE claims SET status = ?, decision = ?, payout = ?, reason = ?,"
        " section = ? WHERE claim_id = ?",
        (
            "awaiting_signoff" if over else "decided",
            body.decision,
            body.payout,
            body.reason,
            body.section,
            claim_id,
        ),
    )
    return summary(find(db, claim_id))


@router.post("/{claim_id}/pay", operation_id="pay_claim")
def pay_claim(claim_id: str, body: Payment, db: Db) -> dict[str, Any]:
    """Pay an approved claim its payout."""
    row = find(db, claim_id)
    if row["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} is not approved")
    if row["paid"]:
        raise HTTPException(409, f"{claim_id} is already paid")
    if row["status"] == "awaiting_signoff":
        raise HTTPException(409, f"{claim_id} waits for a handler's sign-off")
    if body.amount != row["payout"]:
        raise HTTPException(409, f"The payout on {claim_id} is {row['payout']:.2f}")
    db.execute("UPDATE claims SET paid = 1 WHERE claim_id = ?", (claim_id,))
    return summary(find(db, claim_id))


@router.post("/{claim_id}/signoff", operation_id="sign_off")
def sign_off(claim_id: str, body: SignOff, db: Db) -> dict[str, Any]:
    """Sign off a payout over the limit and release the payment."""
    row = find(db, claim_id)
    expect_status(row, "awaiting_signoff")
    handler = record(db, "handlers", body.handler_id)
    if handler is None or not handler["can_approve_over_limit"]:
        raise HTTPException(403, f"{body.handler_id} cannot sign off this payout")
    db.execute(
        "UPDATE claims SET status = 'decided', paid = 1, signed_off_by = ?"
        " WHERE claim_id = ?",
        (body.handler_id, claim_id),
    )
    return summary(find(db, claim_id))


@router.post("/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, body: Failure, db: Db) -> dict[str, Any]:
    """Record a failed attempt on a claim in progress."""
    row = find(db, claim_id)
    expect_status(row, "in_progress")
    fail(db, row, body.error)
    return summary(find(db, claim_id))


@router.get("/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: Db) -> list[dict[str, Any]]:
    """List the steps recorded on a claim, oldest first."""
    find(db, claim_id)
    rows = db.execute(
        "SELECT step_id, kind, text, created_at FROM steps WHERE claim_id = ?"
        " ORDER BY step_id",
        (claim_id,),
    )
    return [dict(row) for row in rows]


@router.post("/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, body: NewStep, db: Db) -> dict[str, str]:
    """Record a step on a claim."""
    find(db, claim_id)
    add(db, claim_id, body.kind, body.text)
    return {"status": "recorded"}
