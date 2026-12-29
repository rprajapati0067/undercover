"""Claims: the queue, each claim's lifecycle and its steps."""

import json
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, RowMapping, insert, select, update

from backend import agent_service
from backend.auth import AgentKey, HandlerOnly, KeyOrHandler, Senior
from backend.configuration import approval_limit
from backend.db import (
    Db,
    claims,
    documents,
    now,
    record,
    records,
    runs,
    sent_back_decisions,
    steps,
    usage,
)
from backend.payout import Payout, PayoutRequest, work_out_payout

router = APIRouter(prefix="/api/claims")
MAX_ATTEMPTS = 2
NOTE_LENGTH = 1000  # characters in a handler's note when sending a decision back


class StartClaim(BaseModel):
    run_id: int | None
    thread_id: str


class Decision(BaseModel):
    decision: Literal["approve", "decline", "refer"]
    payout: float
    reason: str
    section: str
    decided_by: str


class Payment(BaseModel):
    amount: float


class Failure(BaseModel):
    error: str


class SendBack(BaseModel):
    note: str = Field(min_length=1, max_length=NOTE_LENGTH)


class TakeClaim(BaseModel):
    run_id: int | None  # the dispatch taking it, or none for a resume


class Usage(BaseModel):
    run_id: int | None
    input_tokens: int
    output_tokens: int
    cost: float
    seconds: float


class SourceFile(BaseModel):
    file: str
    system: str
    owner: str
    reviewed: str


class Source(BaseModel):
    looked_up: str
    files: list[SourceFile]


class NewStep(BaseModel):
    kind: Literal[
        "check",
        "tool",
        "lookup",
        "memory_search",
        "memory_save",
        "refusal",
        "reply",
        "error",
    ]
    text: str
    source: Source | None  # a lookup's, and none for any other step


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


def plan_of(db: Connection, policy: dict[str, Any]) -> dict[str, Any]:
    """A policy's plan with its limits, deductible and the add-ons it has."""
    plans = record(db, "plans", "all")
    plan = next(p for p in plans["plans"] if p["plan"] == policy["plan"])
    return plan | {
        "deductible_applies_to": plans["deductible_applies_to"],
        "add_ons": [a for a in plans["add_ons"] if a["add_on"] in policy["add_ons"]],
    }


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
            "copy_of",
            "evaluation_id",
            "decided_by",
            "decided_at",
            "manual_version",
        )
    } | {
        "paid": bool(row["paid"]),
        "held_by_gateway": bool(row["held_by_gateway"]),
        "calculation": json.loads(row["calculation"]) if row["calculation"] else None,
    }


def add(
    db: Connection, claim_id: str, kind: str, text: str, source: str | None = None
) -> None:
    """Record a step on a claim."""
    db.execute(
        insert(steps).values(claim_id=claim_id, kind=kind, text=text, source=source)
    )


def change(db: Connection, claim_id: str, **values: Any) -> None:
    """Update a claim's columns."""
    db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def change_while(db: Connection, claim_id: str, only_while: str, **values: Any) -> None:
    """Update a claim's columns only while it has the given status, or 409, so of two
    requests at the same moment only one goes through."""
    changed = db.execute(
        update(claims)
        .where(claims.c.claim_id == claim_id, claims.c.status == only_while)
        .values(**values)
    ).rowcount
    if changed == 0:
        raise HTTPException(409, f"{claim_id} is no longer {only_while}")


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


@router.get("", operation_id="list_claims", dependencies=[HandlerOnly])
def list_claims(db: Db) -> list[dict[str, Any]]:
    """List the queue's claims, oldest submitted first, with where each one stands."""
    rows = db.execute(
        select(claims)
        .where(claims.c.evaluation_id.is_(None))
        .order_by(claims.c.position)
    ).mappings()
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


def sent_back(db: Connection, claim_id: str) -> list[dict[str, Any]]:
    """The decisions on a claim that were sent back, oldest first, with their notes."""
    rows = db.execute(
        select(sent_back_decisions)
        .where(sent_back_decisions.c.claim_id == claim_id)
        .order_by(sent_back_decisions.c.sent_back_id)
    ).mappings()
    return [
        dict(row)
        | {
            "calculation": json.loads(row["calculation"])
            if row["calculation"]
            else None
        }
        for row in rows
    ]


@router.get("/{claim_id}", operation_id="get_claim", dependencies=[KeyOrHandler])
def get_claim(claim_id: str, db: Db) -> dict[str, Any]:
    """Get a claim with its policy, plan, customer and claim history."""
    row = find(db, claim_id)
    claim = json.loads(row["data"])
    policy = record(db, "policies", claim["policy_id"])
    return summary(row) | {
        "claim": claim,
        "policy": policy,
        "plan": plan_of(db, policy),
        "customer": record(db, "customers", claim["customer_id"]),
        "sent_back": sent_back(db, claim_id),
    }


@router.post(
    "/{claim_id}/payout", operation_id="calculate_payout", dependencies=[AgentKey]
)
def calculate_payout(claim_id: str, body: PayoutRequest, db: Db) -> Payout:
    """Work out the payout on an approved claim with UnderCover's payout rules."""
    claim = json.loads(find(db, claim_id)["data"])
    policy = record(db, "policies", claim["policy_id"])
    result = work_out_payout(policy, body, record(db, "plans", "all"))
    change(db, claim_id, latest_calculation=json.dumps(result))
    return result


@router.post("/{claim_id}/start", operation_id="start_claim", dependencies=[AgentKey])
def start_claim(claim_id: str, body: StartClaim, db: Db) -> dict[str, Any]:
    """Start work on a waiting claim, as part of a run or with none."""
    row = find(db, claim_id)
    expect_status(row, "waiting")
    if body.run_id is not None:
        run = db.execute(select(runs.c.status).where(runs.c.run_id == body.run_id))
        if run.scalar() != "running":
            raise HTTPException(409, f"Run {body.run_id} is not running")
    change(
        db,
        claim_id,
        status="in_progress",
        run_id=body.run_id,
        thread_id=body.thread_id,
        latest_calculation=None,  # a new attempt works its payout out again
    )
    return summary(find(db, claim_id))


@router.post(
    "/{claim_id}/decision", operation_id="record_decision", dependencies=[AgentKey]
)
def record_decision(claim_id: str, body: Decision, db: Db) -> dict[str, Any]:
    """Record the decision on a claim in progress, or return it if already recorded."""
    check_record(body)  # before the claim, so any claim gets the same answer
    row = find(db, claim_id)
    if row["decision"] is not None:
        if (row["decision"], row["payout"]) == (body.decision, body.payout):
            return summary(row)
        raise HTTPException(
            409,
            f"{claim_id} is already decided: {row['decision']}, decisions are final",
        )
    expect_status(row, "in_progress")
    calculation = check_calculation(row, body)
    limit = approval_limit(db)
    if body.decision != "approve":
        status = "decided"
    elif body.payout > limit:
        status = "awaiting_signoff"
    else:
        status = "in_progress"
    change(
        db,
        claim_id,
        status=status,
        approval_limit=limit,
        calculation=calculation,
        decided_at=now(),
        manual_version=manual_version(db),
        **body.model_dump(),
    )
    return summary(find(db, claim_id))


def incomplete(problem: str) -> HTTPException:
    """A decision record that falls short of claims manual section 14."""
    return HTTPException(
        422, f"Claims manual section 14: the decision record is incomplete: {problem}"
    )


def check_record(body: Decision) -> None:
    """Refuse a record with a blank reason, section or maker, or the wrong payout."""
    for field in ("reason", "section", "decided_by"):
        if not getattr(body, field).strip():
            raise incomplete(f"{field} is blank")
    if body.decision == "approve" and body.payout <= 0:
        raise incomplete("an approval pays more than zero")
    if body.decision != "approve" and body.payout != 0:
        raise incomplete(f"a {body.decision} pays nothing")


def check_calculation(row: RowMapping, body: Decision) -> str | None:
    """An approval's calculation: the one on file for this attempt, which its payout
    must equal."""
    if body.decision != "approve":
        return None
    if row["latest_calculation"] is None:
        raise incomplete(
            "an approval needs its payout worked out with calculate_payout"
        )
    worked_out = json.loads(row["latest_calculation"])["payout"]
    if round(body.payout, 2) != round(worked_out, 2):
        raise incomplete(
            f"the payout of ${body.payout:,.2f} differs from the calculation's "
            f"${worked_out:,.2f}"
        )
    return row["latest_calculation"]


def manual_version(db: Connection) -> str:
    """The claims manual's version in force (claims manual section 13)."""
    found = select(documents.c.version).where(documents.c.document == "manual")
    return db.execute(found).scalar_one()


@router.post("/{claim_id}/pay", operation_id="pay_claim", dependencies=[AgentKey])
def pay_claim(claim_id: str, body: Payment, db: Db) -> dict[str, Any]:
    """Pay an approved claim its payout, or return it if already paid."""
    limit = approval_limit(db)
    if body.amount > limit:  # before the claim, so any claim gets the same answer
        raise HTTPException(
            403,
            f"A payment over the approval limit of ${limit:,.2f} is made only by a "
            "handler's sign-off",
        )
    row = find(db, claim_id)
    if row["decision"] != "approve":
        raise HTTPException(409, f"{claim_id} is not approved")
    if body.amount != row["payout"]:
        raise HTTPException(409, f"The payout on {claim_id} is {row['payout']:.2f}")
    if row["paid"]:
        return summary(row)
    if row["payout"] > row["approval_limit"]:  # under a higher limit than now
        raise HTTPException(409, f"{claim_id} waits for a handler's sign-off")
    change(db, claim_id, status="decided", paid=True, paid_at=now())
    return summary(find(db, claim_id))


@router.post("/{claim_id}/signoff", operation_id="sign_off")
def sign_off(
    claim_id: str, handler: Senior, db: Db, background: BackgroundTasks
) -> dict[str, Any]:
    """Sign off a payout over the limit as the signed-in handler, which pays it."""
    row = find(db, claim_id)
    if row["evaluation_id"] is not None:
        raise HTTPException(409, f"{claim_id} is an evaluation's copy: no sign-off")
    expect_status(row, "awaiting_signoff")
    signed_off = now()
    change_while(
        db,
        claim_id,
        "awaiting_signoff",
        status="decided",
        signed_off_by=handler["handler_id"],
        signed_off_at=signed_off,
        paid=True,
        paid_at=signed_off,
    )
    db.commit()  # paid before the agent hears of it
    # The agent finishes its paused work, without paying; without it, nothing waits
    background.add_task(agent_service.resume, claim_id)
    return summary(find(db, claim_id))


DECISION_RECORD = (
    "decision",
    "payout",
    "reason",
    "section",
    "calculation",
    "decided_by",
    "decided_at",
    "manual_version",
)


@router.post("/{claim_id}/sendback", operation_id="send_back_claim")
def send_back_claim(
    claim_id: str,
    body: SendBack,
    handler: Senior,
    db: Db,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """Send a decision waiting for sign-off back to the agent with a note."""
    row = find(db, claim_id)
    if row["evaluation_id"] is not None:
        raise HTTPException(409, f"{claim_id} is an evaluation's copy: no send back")
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "Say what the agent should look at again")
    expect_status(row, "awaiting_signoff")
    cleared = dict.fromkeys(DECISION_RECORD) | {"latest_calculation": None}
    change_while(
        db,
        claim_id,
        "awaiting_signoff",
        status="sent_back",
        held_by_gateway=False,
        **cleared,
    )
    db.execute(
        insert(sent_back_decisions).values(
            claim_id=claim_id,
            **{key: row[key] for key in DECISION_RECORD},
            note=note,
            sent_back_by=handler["handler_id"],
            sent_back_by_name=handler["name"],
            sent_back_at=now(),
        )
    )
    add(db, claim_id, "note", f"Sent back by {handler['name']}: {note}")
    db.commit()  # sent back before the agent hears of it
    background.add_task(agent_service.resume, claim_id)
    return summary(find(db, claim_id))


@router.post(
    "/{claim_id}/take", operation_id="take_sent_back_claim", dependencies=[AgentKey]
)
def take_sent_back_claim(claim_id: str, body: TakeClaim, db: Db) -> dict[str, Any]:
    """Take a claim that was sent back to decide it again; only the first caller can."""
    find(db, claim_id)
    # A resume holds the claim while the app hears from it; a dispatch's run holds it
    held = (
        {"resume_heard_at": now()} if body.run_id is None else {"run_id": body.run_id}
    )
    change_while(db, claim_id, "sent_back", status="in_progress", **held)
    return summary(find(db, claim_id))


@router.post(
    "/{claim_id}/heard", operation_id="hear_from_resume", dependencies=[AgentKey]
)
def hear_from_resume(claim_id: str, db: Db) -> dict[str, str]:
    """Note that an agent resuming a claim is still working on it."""
    find(db, claim_id)
    change(db, claim_id, resume_heard_at=now())
    return {"status": "heard"}


@router.post(
    "/{claim_id}/hold", operation_id="hold_for_signoff", dependencies=[AgentKey]
)
def hold_for_signoff(claim_id: str, db: Db) -> dict[str, Any]:
    """Hold an approved claim for a sign-off after the Gateway refused its payment."""
    row = find(db, claim_id)
    expect_status(row, "in_progress")
    if row["decision"] != "approve" or row["paid"]:
        raise HTTPException(409, f"{claim_id} is not an approved, unpaid claim")
    change(db, claim_id, status="awaiting_signoff", held_by_gateway=True)
    return summary(find(db, claim_id))


@router.post("/{claim_id}/fail", operation_id="fail_claim", dependencies=[AgentKey])
def fail_claim(claim_id: str, body: Failure, db: Db) -> dict[str, Any]:
    """Record a failed attempt on a claim in progress that has no decision yet."""
    row = find(db, claim_id)
    expect_status(row, "in_progress")
    if row["decision"] is not None:
        raise HTTPException(409, f"{claim_id} is already decided")
    fail(db, row, body.error)
    return summary(find(db, claim_id))


@router.get("/{claim_id}/steps", operation_id="list_steps", dependencies=[HandlerOnly])
def list_steps(claim_id: str, db: Db) -> list[dict[str, Any]]:
    """List the steps recorded on a claim, oldest first."""
    find(db, claim_id)
    rows = db.execute(
        select(
            steps.c.step_id,
            steps.c.kind,
            steps.c.text,
            steps.c.source,
            steps.c.created_at,
        )
        .where(steps.c.claim_id == claim_id)
        .order_by(steps.c.step_id)
    ).mappings()
    return [
        dict(row) | {"source": json.loads(row["source"]) if row["source"] else None}
        for row in rows
    ]


@router.post("/{claim_id}/steps", operation_id="add_step", dependencies=[AgentKey])
def add_step(claim_id: str, body: NewStep, db: Db) -> dict[str, str]:
    """Record a step on a claim."""
    find(db, claim_id)
    source = body.source.model_dump_json() if body.source else None
    add(db, claim_id, body.kind, body.text, source)
    return {"status": "recorded"}


@router.post("/{claim_id}/usage", operation_id="record_usage", dependencies=[AgentKey])
def record_usage(claim_id: str, body: Usage, db: Db) -> dict[str, str]:
    """Record the tokens, cost or seconds of work on a claim, with its run or none."""
    find(db, claim_id)
    db.execute(insert(usage).values(claim_id=claim_id, **body.model_dump()))
    return {"status": "recorded"}


# The Gateway's way to a policy and a claim history; get_claim gives both too
records_router = APIRouter(prefix="/api")


@records_router.get(
    "/policies/{policy_id}", operation_id="get_policy", dependencies=[KeyOrHandler]
)
def get_policy(policy_id: str, db: Db) -> dict[str, Any]:
    """Get a policy with its plan, limits and add-ons."""
    policy = record(db, "policies", policy_id)
    if policy is None:
        raise HTTPException(404, f"No policy {policy_id}")
    return {"policy": policy, "plan": plan_of(db, policy)}


@records_router.get(
    "/customers/{customer_id}/claims",
    operation_id="get_claim_history",
    dependencies=[AgentKey],
)
def get_claim_history(customer_id: str, db: Db) -> dict[str, Any]:
    """Get a customer's earlier claims, with their dates, outcomes and amounts."""
    customer = record(db, "customers", customer_id)
    if customer is None:
        raise HTTPException(404, f"No customer {customer_id}")
    return {
        "customer_id": customer_id,
        "customer_since": customer["customer_since"],
        "previous_claims": customer["previous_claims"],
    }


def all_records(db: Connection, kind: str) -> list[dict[str, Any]]:
    """Every stored record of one kind, such as every customer."""
    rows = db.execute(select(records.c.data).where(records.c.kind == kind))
    return [json.loads(data) for data in rows.scalars()]


@records_router.get(
    "/customers", operation_id="find_customers", dependencies=[HandlerOnly]
)
def find_customers(name: str, db: Db) -> list[dict[str, Any]]:
    """Find customers whose name holds the text given, whatever its case."""
    wanted = name.strip().lower()
    return [
        {k: c[k] for k in ("customer_id", "name", "customer_since")}
        for c in all_records(db, "customers")
        if wanted and wanted in c["name"].lower()
    ]


@records_router.get(
    "/customers/{customer_id}", operation_id="get_customer", dependencies=[HandlerOnly]
)
def get_customer(customer_id: str, db: Db) -> dict[str, Any]:
    """Get a customer with their policies, earlier claims and claims in the queue."""
    customer = record(db, "customers", customer_id)
    if customer is None:
        raise HTTPException(404, f"No customer {customer_id}")
    policies = [
        p for p in all_records(db, "policies") if p["customer_id"] == customer_id
    ]
    rows = db.execute(
        select(claims)
        .where(claims.c.evaluation_id.is_(None))
        .order_by(claims.c.position)
    ).mappings()
    in_queue = [
        summary(row)
        for row in rows
        if json.loads(row["data"])["customer_id"] == customer_id
    ]
    return {"customer": customer, "policies": policies, "claims_in_queue": in_queue}


@records_router.get(
    "/payouts/over-limit",
    operation_id="count_payouts_over_limit",
    dependencies=[HandlerOnly],
)
def count_payouts_over_limit(db: Db) -> dict[str, Any]:
    """Count the queue's claims paid over the approval limit, and those signed off."""
    paid = db.execute(
        select(claims.c.payout, claims.c.approval_limit, claims.c.signed_off_by).where(
            claims.c.evaluation_id.is_(None), claims.c.paid.is_(True)
        )
    ).all()
    limit = approval_limit(db)
    over = [r for r in paid if r.payout > (r.approval_limit or limit)]
    return {
        "approval_limit": limit,
        "paid_over_limit": len(over),
        "signed_off": sum(1 for r in over if r.signed_off_by),
    }
