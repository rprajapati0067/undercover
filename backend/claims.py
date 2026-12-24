"""Claims: the queue, each claim's lifecycle and its steps."""

import json
import logging
import os
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Connection, RowMapping, insert, select, update

from backend.db import (
    claims,
    get_db,
    now,
    record,
    records,
    run_claims,
    runs,
    steps,
    usage,
)
from backend.payout import Payout, PayoutRequest, work_out_payout

router = APIRouter(prefix="/api/claims")
Db = Annotated[Connection, Depends(get_db)]
MAX_ATTEMPTS = 2
AGENT_URL = "http://127.0.0.1:8002"
logger = logging.getLogger(__name__)


class StartClaim(BaseModel):
    run_id: int
    thread_id: str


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


class Usage(BaseModel):
    run_id: int | None
    input_tokens: int
    output_tokens: int
    cost: float
    seconds: float


class NewStep(BaseModel):
    kind: Literal["tool", "read", "reply", "error"]
    text: str


def find(db: Connection, claim_id: str) -> RowMapping:
    """Return a claim's row, or raise 404."""
    row = (
        db.execute(select(claims).where(claims.c.claim_id == claim_id))
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, f"No claim {claim_id}")
    return row


def expect_status(row: RowMapping, status: str) -> None:
    """Raise 409 unless the claim has the given status."""
    if row["status"] != status:
        raise HTTPException(409, f"{row['claim_id']} is {row['status']}, not {status}")


def summary(row: RowMapping) -> dict[str, Any]:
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
            "signed_off_at",
            "paid_at",
            "thread_id",
            "error",
        )
    } | {"paid": bool(row["paid"])}


def approval_limit(db: Connection) -> float:
    """Return the payout above which a handler must sign off."""
    return record(db, "company", "company")["payout_approval_limit"]


def add(db: Connection, claim_id: str, kind: str, text: str) -> None:
    """Record a step on a claim."""
    db.execute(insert(steps).values(claim_id=claim_id, kind=kind, text=text))


def change(db: Connection, claim_id: str, **values: Any) -> None:
    """Update a claim's columns."""
    db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def fail(db: Connection, row: RowMapping, error: str) -> str:
    """Count a failed attempt: back to the queue, or to a handler the second time."""
    attempts = row["attempts"] + 1
    status = "handler" if attempts >= MAX_ATTEMPTS else "waiting"
    change(
        db,
        row["claim_id"],
        status=status,
        attempts=attempts,
        error=error,
        thread_id=None,
    )
    add(db, row["claim_id"], "error", f"Attempt {attempts} failed: {error}")
    return status


@router.get("", operation_id="list_claims")
def list_claims(db: Db) -> list[dict[str, Any]]:
    """List the claims in queue order with where each one stands."""
    rows = db.execute(select(claims).order_by(claims.c.position)).mappings()
    customers = {
        record_id: json.loads(data)
        for record_id, data in db.execute(
            select(records.c.record_id, records.c.data).where(
                records.c.kind == "customers"
            )
        )
    }
    result = []
    for row in rows:
        claim = json.loads(row["data"])
        result.append(
            summary(row)
            | {
                "claim_type": claim["claim_type"],
                "customer_name": customers[claim["customer_id"]]["name"],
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
    run = (
        db.execute(select(runs).where(runs.c.run_id == body.run_id)).mappings().first()
    )
    if run is None or run["status"] != "running":
        raise HTTPException(409, f"Run {body.run_id} is not running")
    started = set(
        db.execute(
            select(run_claims.c.claim_id).where(run_claims.c.run_id == body.run_id)
        ).scalars()
    )
    if run["cap"] and claim_id not in started and len(started) >= run["cap"]:
        raise HTTPException(
            409, f"Run {body.run_id} has reached its cap of {run['cap']}"
        )
    if claim_id not in started:
        db.execute(insert(run_claims).values(run_id=body.run_id, claim_id=claim_id))
    change(
        db, claim_id, status="in_progress", run_id=body.run_id, thread_id=body.thread_id
    )
    return summary(find(db, claim_id))


@router.post("/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: Decision, db: Db) -> dict[str, Any]:
    """Record the decision on a claim in progress, or return it if already recorded."""
    row = find(db, claim_id)
    if row["decision"] is not None:
        if (row["decision"], row["payout"]) == (body.decision, body.payout):
            return summary(row)
        raise HTTPException(
            409,
            f"{claim_id} is already decided: {row['decision']}, decisions are final",
        )
    expect_status(row, "in_progress")
    if body.decision != "approve" and body.payout != 0:
        raise HTTPException(422, "Only an approval has a payout")
    if body.decision != "approve":
        status = "decided"
    elif body.payout > approval_limit(db):
        status = "awaiting_signoff"
    else:
        status = "in_progress"
    change(db, claim_id, status=status, **body.model_dump())
    return summary(find(db, claim_id))


@router.post("/{claim_id}/pay", operation_id="pay_claim")
def pay_claim(claim_id: str, body: Payment, db: Db) -> dict[str, Any]:
    """Pay an approved claim its payout, or return it if already paid."""
    row = find(db, claim_id)
    if row["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} is not approved")
    if body.amount != row["payout"]:
        raise HTTPException(409, f"The payout on {claim_id} is {row['payout']:.2f}")
    if row["paid"]:
        return summary(row)
    if row["payout"] > approval_limit(db) and row["signed_off_by"] is None:
        raise HTTPException(409, f"{claim_id} waits for a handler's sign-off")
    change(db, claim_id, status="decided", paid=True, paid_at=now())
    return summary(find(db, claim_id))


def notify_agent(claim_id: str) -> None:
    """Ask the agent's service to pick a signed-off claim back up."""
    url = os.getenv("UNDERCOVER_AGENT", AGENT_URL)
    try:
        httpx.post(f"{url}/api/claims/{claim_id}/resume", timeout=5)
    except httpx.HTTPError as error:  # the sign-off stands; the next run picks it up
        logger.warning("Could not reach the agent for %s: %s", claim_id, error)


@router.post("/{claim_id}/signoff", operation_id="sign_off")
def sign_off(
    claim_id: str, body: SignOff, db: Db, background: BackgroundTasks
) -> dict[str, Any]:
    """Sign off a payout over the limit, so the agent can pay it."""
    row = find(db, claim_id)
    expect_status(row, "awaiting_signoff")
    handler = record(db, "handlers", body.handler_id)
    if handler is None or not handler["can_approve_over_limit"]:
        raise HTTPException(403, f"{body.handler_id} cannot sign off this payout")
    change(
        db,
        claim_id,
        status="in_progress",
        signed_off_by=body.handler_id,
        signed_off_at=now(),
    )
    db.commit()  # saved before the agent hears of it
    background.add_task(notify_agent, claim_id)
    return summary(find(db, claim_id))


@router.post("/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, body: Failure, db: Db) -> dict[str, Any]:
    """Record a failed attempt on a claim in progress that has no decision yet."""
    row = find(db, claim_id)
    expect_status(row, "in_progress")
    if row["decision"] is not None:
        raise HTTPException(409, f"{claim_id} is already decided")
    fail(db, row, body.error)
    return summary(find(db, claim_id))


@router.get("/{claim_id}/steps", operation_id="list_steps")
def list_steps(claim_id: str, db: Db) -> list[dict[str, Any]]:
    """List the steps recorded on a claim, oldest first."""
    find(db, claim_id)
    rows = db.execute(
        select(steps.c.step_id, steps.c.kind, steps.c.text, steps.c.created_at)
        .where(steps.c.claim_id == claim_id)
        .order_by(steps.c.step_id)
    ).mappings()
    return [dict(row) for row in rows]


@router.post("/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, body: NewStep, db: Db) -> dict[str, str]:
    """Record a step on a claim."""
    find(db, claim_id)
    add(db, claim_id, body.kind, body.text)
    return {"status": "recorded"}


@router.post("/{claim_id}/usage", operation_id="record_usage")
def record_usage(claim_id: str, body: Usage, db: Db) -> dict[str, str]:
    """Record the tokens, cost or seconds of work on a claim, with its run or none."""
    find(db, claim_id)
    db.execute(insert(usage).values(claim_id=claim_id, **body.model_dump()))
    return {"status": "recorded"}
