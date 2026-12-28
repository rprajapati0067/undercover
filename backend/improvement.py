"""The improver's rounds: what it reads, what the agent records for it,
and the verdict on each version it tries."""

import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import Connection, func, insert, select, update

from backend import agent_service
from backend.auth import AgentKey, HandlerOnly, KeyOrHandler, Senior
from backend.configuration import (
    configuration,
    current_settings,
    current_version,
    model_name,
    models_allowed,
    version_rows,
)
from backend.db import (
    Db,
    answers,
    claims,
    configurations,
    current,
    grades,
    now,
    recipes,
    round_usage,
    rounds,
    runs,
    usage,
)
from backend.diff import diff
from backend.evaluations import scoreboard_row
from backend.rule import RULE, keep_or_roll_back
from backend.runs import Failed, find_run
from backend.scores import MEASURES
from backend.work import WAITING, claim_the_slot, stop_round, stop_run

router = APIRouter(prefix="/api")
NEEDED = {"evaluation": 1, "held_out": 2}  # whole-set evaluations a version needs
SETTINGS = ("objectives", "noise", "tolerance", "spending_limit", "claim_agents")
WEAKEST = 5  # right claims the improver sees, the ones it explained least well
LIKELY = 0.5  # a check the judge thinks more likely than not counts as yes


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str


class Stage(BaseModel):
    stage: Literal["first_evaluations", "improver_working", "evaluations", "verdict"]
    progress: str | None


class Proposal(BaseModel):
    kind: Literal["change", "recipe"]
    args: dict[str, str]


class NewVersion(BaseModel):
    instructions: str
    model: str
    reasoning_effort: str
    reason: str


class NewRecipe(BaseModel):
    recipe: str
    reason: str


class RoundUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cost: float


class EvaluationPlan(BaseModel):
    version: int
    claims: int


# Scores


def version_runs(db: Connection, version: int, set_name: str) -> list[dict[str, Any]]:
    """The whole-set evaluations that rounds ran on a version, on one set."""
    found = select(runs).where(
        runs.c.kind == "evaluation",
        runs.c.round_id.is_not(None),
        runs.c.version == version,
        runs.c.set_name == set_name,
        runs.c.tiny.is_(False),
        runs.c.status == "finished",
    )
    return [dict(run) for run in db.execute(found.order_by(runs.c.run_id)).mappings()]


def average(runs_measures: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The average of each measure over some runs, or None with no runs."""
    if not runs_measures:
        return None
    scores: dict[str, Any] = {"runs": len(runs_measures)}
    for name in MEASURES:
        values = [m[name] for m in runs_measures if m[name] is not None]
        scores[name] = sum(values) / len(values) if values else None
    return scores


def version_scores(db: Connection, version: int) -> dict[str, Any]:
    """A version's scores on each set: the averages of its rounds' evaluations."""
    return {
        set_name: average(
            [
                scoreboard_row(db, run)["measures"]
                for run in version_runs(db, version, set_name)
            ]
        )
        for set_name in NEEDED
    }


def needed(db: Connection, version: int) -> list[str]:
    """The evaluations a version still needs before a round can judge against it."""
    have = {s: len(version_runs(db, version, s)) for s in NEEDED}
    return [s for s, n in NEEDED.items() for _ in range(max(n - have[s], 0))]


# Spending


def spent(db: Connection, round_id: int) -> float:
    """What a round has spent: its improver's calls, its claims and the judge."""
    its_runs = select(runs.c.run_id).where(runs.c.round_id == round_id)
    total = 0.0
    for table, column in (
        (usage, usage.c.run_id),
        (grades, grades.c.run_id),
        (round_usage, round_usage.c.round_id),
    ):
        match = column == round_id if table is round_usage else column.in_(its_runs)
        found = select(func.coalesce(func.sum(table.c.cost), 0.0)).where(match)
        total += db.execute(found).scalar_one()
    return total


def cost_per_claim_seen(db: Connection, model: str) -> float | None:
    """The highest cost per claim of any evaluation on a model so far."""
    costs = (
        select(
            func.sum(usage.c.cost).label("cost"),
            func.count(func.distinct(usage.c.claim_id)).label("claims"),
        )
        .join(runs, runs.c.run_id == usage.c.run_id)
        .where(runs.c.kind == "evaluation", runs.c.model == model)
        .group_by(usage.c.run_id)
    )
    per_claim = [cost / n for cost, n in db.execute(costs) if n]
    return max(per_claim) if per_claim else None


def estimate(db: Connection, model: str, count: int) -> float:
    """What evaluating some claims on a model is likely to cost."""
    seen = cost_per_claim_seen(db, model)
    if seen is not None:
        return count * seen
    base_model = configuration(db, current_version(db))["model"]
    base = cost_per_claim_seen(db, base_model) or 0.0
    prices = {m["model"]: m for m in models_allowed()}
    new, old = prices.get(model), prices.get(base_model)
    if not new or not old or not old["input_price"] or not old["output_price"]:
        return count * base
    ratio = max(
        new["input_price"] / old["input_price"],
        new["output_price"] / old["output_price"],
    )
    return count * base * ratio


# Rounds


def find_round(db: Connection, round_id: int) -> dict[str, Any]:
    """A round's row, or 404."""
    found = select(rounds).where(rounds.c.round_id == round_id)
    row = db.execute(found).mappings().first()
    if row is None:
        raise HTTPException(404, f"No round {round_id}")
    return dict(row)


def open_round(db: Connection, round_id: int) -> dict[str, Any]:
    """A round still open, or 409: a stopped round records nothing more."""
    row = find_round(db, round_id)
    if row["status"] != "open":
        raise HTTPException(409, f"Round {round_id} is {row['status']}")
    return row


def change_round(db: Connection, round_id: int, **values: Any) -> None:
    """Update a round's columns."""
    db.execute(update(rounds).where(rounds.c.round_id == round_id).values(**values))


def latest_recipe(db: Connection) -> dict[str, Any]:
    """The newest version of the recipe."""
    found = select(recipes).order_by(recipes.c.version.desc()).limit(1)
    return dict(db.execute(found).mappings().one())


def loads(text: str | None) -> Any:
    """JSON from a column, or None."""
    return json.loads(text) if text else None


def round_view(db: Connection, row: dict[str, Any]) -> dict[str, Any]:
    """A round as the dashboard shows it, with what it has spent."""
    settings = json.loads(row["settings"])
    return row | {
        "settings": settings,
        "before": loads(row["before"]),
        "after": loads(row["after"]),
        "proposal": loads(row["proposal"]),
        "reviews": json.loads(row["reviews"]),
        "cost": spent(db, row["round_id"]),
        "spending_limit": settings["spending_limit"],
    }


def earlier_rounds(db: Connection) -> list[dict[str, Any]]:
    """Every round, newest first."""
    found = select(rounds).order_by(rounds.c.round_id.desc())
    return [round_view(db, dict(row)) for row in db.execute(found).mappings()]


# The improver's view of the results


def evaluation_claims(db: Connection, run: dict[str, Any]) -> list[dict[str, Any]]:
    """An evaluation's claims, each with the handler's decision and reason beside
    the agent's and the judge's grade."""
    reasons = {
        row.claim_id: row
        for row in db.execute(
            select(answers.c.claim_id, answers.c.reason, answers.c.reference).where(
                answers.c.set_name == run["set_name"]
            )
        )
    }
    summaries = {
        claim_id: json.loads(data)["summary"]
        for claim_id, data in db.execute(
            select(claims.c.claim_id, claims.c.data).where(
                claims.c.evaluation_id == run["run_id"]
            )
        )
    }
    view = []
    for c in scoreboard_row(db, run)["claims"]:
        handler = reasons[c["copy_of"]]
        view.append(
            {
                "claim_id": c["copy_of"],
                "summary": summaries[c["claim_id"]],
                "right": c["right"],
                "agent": {
                    "decision": c["decision"],
                    "payout": c["payout"],
                    "reason": c["reason"],
                },
                "handler": {
                    "decision": c["handler_decision"],
                    "payout": c["handler_payout"],
                    "reason": handler.reason,
                    "reference": handler.reference,
                },
                "judge": {
                    "grade": c["grade"],
                    "letter": c["letter"],
                    "same_grounds": None
                    if c["same_grounds"] is None
                    else c["same_grounds"] >= LIKELY,
                    "same_section": None
                    if c["same_section"] is None
                    else c["same_section"] >= LIKELY,
                },
            }
        )
    return view


def mistakes(db: Connection, version: int) -> dict[str, Any]:
    """From a version's latest evaluation-set run: the claims it got wrong and the
    right ones it explained least well."""
    found = version_runs(db, version, "evaluation")
    if not found:
        return {"wrong": [], "explained_least_well": []}
    view = evaluation_claims(db, found[-1])
    right = [c for c in view if c["right"]]
    right.sort(key=lambda c: (c["judge"]["grade"] is None, c["judge"]["grade"] or 0))
    return {
        "wrong": [c for c in view if not c["right"]],
        "explained_least_well": right[:WEAKEST],
    }


def results(db: Connection, row: dict[str, Any]) -> dict[str, Any]:
    """Everything the improver reads; from the held-out set, only the scores."""
    settings = json.loads(row["settings"])
    version = current_version(db)
    config = configuration(db, version)
    earlier = [
        {
            k: r[k]
            for k in (
                "round_id",
                "version_tried",
                "reason",
                "before",
                "after",
                "kept",
                "why",
            )
        }
        for r in earlier_rounds(db)
        if r["round_id"] != row["round_id"]
    ]
    return {
        "current_version": {
            k: config[k]
            for k in ("version", "instructions", "model", "reasoning_effort")
        },
        "scores": version_scores(db, version),
        "evaluation_set": mistakes(db, version),
        "earlier_rounds": earlier,
        "objectives_on_the_held_out_set": settings["objectives"],
        "noise": settings["noise"],
        "tolerance": settings["tolerance"],
        "rule": RULE,
        "budget_left": round(
            settings["spending_limit"] - spent(db, row["round_id"]), 4
        ),
        "models_allowed": models_allowed(),
    }


# The dashboard's reads and a handler's actions


def chart(db: Connection) -> list[dict[str, Any]]:
    """The held-out accuracy and grade of each version rounds have decided on,
    leaving out one still being evaluated."""
    kept = {
        r["version_tried"]: r["kept"]
        for r in db.execute(select(rounds)).mappings()
        if r["version_tried"]
    }
    points = []
    for config in version_rows(db):
        verdict = kept.get(config["version"], config["version"] == 1)
        scores = version_scores(db, config["version"])["held_out"]
        if scores and verdict is not None:
            points.append(
                {
                    "version": config["version"],
                    "accuracy": scores["accuracy"],
                    "grade": scores["grade"],
                    "kept": verdict,
                }
            )
    return points


def recipe_versions(db: Connection) -> list[dict[str, Any]]:
    """Every version of the recipe, newest first, with what it changed."""
    found = select(recipes).order_by(recipes.c.version)
    rows = [dict(row) for row in db.execute(found).mappings()]
    with_diffs = [
        row | {"diff": diff(before["recipe"] if before else "", row["recipe"])}
        for before, row in zip([None, *rows], rows, strict=False)
    ]
    return with_diffs[::-1]


@router.get("/improvement", operation_id="get_improvement", dependencies=[HandlerOnly])
def get_improvement(db: Db) -> dict[str, Any]:
    """Get the rounds, newest first, the chart of versions tried and the recipes."""
    all_rounds = earlier_rounds(db)
    return {
        "round": all_rounds[0] if all_rounds else None,
        "rounds": all_rounds,
        "chart": chart(db),
        "recipes": recipe_versions(db),
        "current_version": current_version(db),
        "can_run": model_name() is None,
    }


@router.get(
    "/configurations", operation_id="list_configurations", dependencies=[KeyOrHandler]
)
def list_configurations(db: Db) -> dict[str, Any]:
    """List the versions, newest first, with held-out scores and what each changed."""
    rows = version_rows(db)
    versions = [
        row
        | {
            "diff": diff(before["instructions"] if before else "", row["instructions"]),
            "model_before": before["model"] if before else None,
            "reasoning_effort_before": before["reasoning_effort"] if before else None,
            "scores": version_scores(db, row["version"])["held_out"],
        }
        for before, row in zip([None, *rows], rows, strict=False)
    ]
    return {
        "current": current_version(db),
        "model_name": model_name(),
        "versions": versions[::-1],
    }


def the_open_round(db: Connection) -> int | None:
    """The round that's open, if any."""
    found = select(rounds.c.round_id).where(rounds.c.status == "open")
    return db.execute(found).scalar()


def new_round(db: Connection, handler_id: str) -> int:
    """Create a round for the improver, with the settings and recipe in force."""
    recipe = latest_recipe(db)
    in_force = current_settings(db)
    return db.execute(
        insert(rounds)
        .values(
            stage="first_evaluations",
            thread_id=f"round-{uuid.uuid4().hex[:12]}",
            recipe_version=recipe["version"],
            settings=json.dumps({k: in_force[k] for k in SETTINGS}),
            started_by=handler_id,
        )
        .returning(rounds.c.round_id)
    ).scalar_one()


def add_review(db: Connection, round_id: int, review: dict[str, str]) -> int:
    """Record a handler's review of the waiting proposal, before the improver hears,
    and return the proposal's number in the round."""
    row = find_round(db, round_id)
    proposal = loads(row["proposal"])
    entry = review | {"kind": proposal["kind"], "at": now()}
    reviews = [*json.loads(row["reviews"]), entry]
    change_round(
        db,
        round_id,
        stage="improver_working",
        proposal=None,
        reviews=json.dumps(reviews),
        heard_at=now(),  # the round works again from now
    )
    return len(reviews)


@router.post("/rounds", operation_id="start_round", status_code=202)
def start_round(handler: Senior, db: Db) -> dict[str, Any]:
    """Start a round of improvement, unless a round is open or other work is going."""
    # A round the agent didn't take is stopped with the reason
    claim_the_slot(db)
    open_id = the_open_round(db)
    if open_id is not None:
        raise HTTPException(409, f"Round {open_id} is open. Stop it or let it finish")
    round_id = new_round(db, handler["handler_id"])
    db.commit()
    answer = agent_service.ask(
        db,
        {"operation": "work_round", "round_id": round_id},
        lambda reason: stop_round(db, round_id, reason),
    )
    return answer | {"round_id": round_id}


@router.post("/rounds/{round_id}/stop", operation_id="stop_round")
def stop_a_round(round_id: int, handler: Senior, db: Db) -> dict[str, Any]:
    """Stop an open round and its evaluation; the current version stays as it is."""
    open_round(db, round_id)
    stop_round(db, round_id, f"Stopped by {handler['name']}")
    return round_view(db, find_round(db, round_id))


@router.post(
    "/rounds/{round_id}/review", operation_id="review_proposal", status_code=202
)
def review_proposal(
    round_id: int, body: Review, handler: Senior, db: Db
) -> dict[str, Any]:
    """Approve or reject the proposal a round waits on, unless other work is going."""
    # The agent carries the round on; a review it didn't take is taken off again
    claim_the_slot(db)
    row = open_round(db, round_id)
    if row["stage"] not in WAITING:
        raise HTTPException(409, f"Round {round_id} isn't waiting for a review")
    if body.decision == "reject" and not body.reason.strip():
        raise HTTPException(422, "Say why you're rejecting it, for the improver")
    review = body.model_dump() | {"handler_id": handler["handler_id"]}
    proposal_id = add_review(db, round_id, review)
    db.commit()
    before = {k: row[k] for k in ("stage", "proposal", "reviews", "heard_at")}
    payload = {
        "operation": "carry_round_on",
        "round_id": round_id,
        "proposal_id": proposal_id,
    }
    answer = agent_service.ask(
        db, payload, lambda _: change_round(db, round_id, **before)
    )
    return answer | {"round_id": round_id}


# The agent's records


@router.get(
    "/improver/rounds/{round_id}", operation_id="get_round", dependencies=[AgentKey]
)
def get_round(round_id: int, db: Db) -> dict[str, Any]:
    """Get a round with its recipe, what it has spent and the evaluations it needs."""
    row = find_round(db, round_id)
    recipe = select(recipes.c.recipe).where(recipes.c.version == row["recipe_version"])
    version = current_version(db)
    return round_view(db, row) | {
        "recipe": db.execute(recipe).scalar_one(),
        "current_version": version,
        "needed": needed(db, version),
    }


@router.get(
    "/improver/rounds/{round_id}/results",
    operation_id="read_results",
    dependencies=[AgentKey],
)
def read_results(round_id: int, db: Db) -> dict[str, Any]:
    """Read what the improver works from in a round."""
    return results(db, open_round(db, round_id))


@router.put(
    "/improver/rounds/{round_id}/stage",
    operation_id="set_round_stage",
    dependencies=[AgentKey],
)
def set_round_stage(round_id: int, body: Stage, db: Db) -> dict[str, str]:
    """Record where a round has got to."""
    open_round(db, round_id)
    change_round(db, round_id, stage=body.stage, progress=body.progress)
    return {"status": "recorded"}


@router.post(
    "/improver/rounds/{round_id}/proposal",
    operation_id="record_proposal",
    dependencies=[AgentKey],
)
def record_proposal(round_id: int, body: Proposal, db: Db) -> dict[str, str]:
    """Record a proposal waiting for a handler, with what it would change."""
    open_round(db, round_id)
    args = body.args
    if body.kind == "change":
        config = configuration(db, current_version(db))
        shown = {
            "diff": diff(config["instructions"], args["instructions"]),
            "model_before": config["model"],
            "reasoning_effort_before": config["reasoning_effort"],
        }
    else:
        shown = {"diff": diff(latest_recipe(db)["recipe"], args["recipe"])}
    proposal = {"kind": body.kind, "args": args} | shown
    stage = "change_waiting" if body.kind == "change" else "recipe_waiting"
    change_round(
        db, round_id, stage=stage, progress=None, proposal=json.dumps(proposal)
    )
    return {"status": "recorded"}


def approver(row: dict[str, Any], kind: str) -> str:
    """The handler who approved the round's latest proposal of a kind, or 409."""
    reviews = [r for r in json.loads(row["reviews"]) if r["kind"] == kind]
    if not reviews or reviews[-1]["decision"] != "approve":
        raise HTTPException(409, f"No approved {kind} to save")
    return reviews[-1]["handler_id"]


@router.post(
    "/improver/rounds/{round_id}/versions",
    operation_id="save_version",
    dependencies=[AgentKey],
)
def save_version(round_id: int, body: NewVersion, db: Db) -> dict[str, int]:
    """Save the change a handler approved as a new version, not yet current."""
    row = open_round(db, round_id)
    handler_id = approver(row, "change")
    version = db.execute(select(func.max(configurations.c.version))).scalar_one() + 1
    db.execute(
        insert(configurations).values(
            version=version,
            proposed_by="improver",
            round_id=round_id,
            approved_by=handler_id,
            approved_at=now(),
            **body.model_dump(),
        )
    )
    change_round(db, round_id, version_tried=version, reason=body.reason)
    return {"version": version}


@router.post(
    "/improver/rounds/{round_id}/recipes",
    operation_id="save_recipe",
    dependencies=[AgentKey],
)
def save_recipe(round_id: int, body: NewRecipe, db: Db) -> dict[str, int]:
    """Save the recipe a handler approved as its newest version."""
    row = open_round(db, round_id)
    handler_id = approver(row, "recipe")
    version = latest_recipe(db)["version"] + 1
    db.execute(
        insert(recipes).values(
            version=version,
            proposed_by="improver",
            round_id=round_id,
            approved_by=handler_id,
            approved_at=now(),
            **body.model_dump(),
        )
    )
    return {"version": version}


@router.post(
    "/improver/rounds/{round_id}/usage",
    operation_id="record_round_usage",
    dependencies=[AgentKey],
)
def record_round_usage(round_id: int, body: RoundUsage, db: Db) -> dict[str, str]:
    """Record the tokens and cost of one of the improver's model calls."""
    open_round(db, round_id)
    db.execute(insert(round_usage).values(round_id=round_id, **body.model_dump()))
    return {"status": "recorded"}


@router.post(
    "/improver/rounds/{round_id}/evaluations",
    operation_id="plan_evaluations",
    dependencies=[AgentKey],
)
def plan_evaluations(round_id: int, body: EvaluationPlan, db: Db) -> dict[str, Any]:
    """Check a round can afford to evaluate a version, rolling back one it can't."""
    row = open_round(db, round_id)
    model = configuration(db, body.version)["model"]
    likely = estimate(db, model, body.claims)
    left = json.loads(row["settings"])["spending_limit"] - spent(db, round_id)
    if likely <= left:
        return {"go": True, "why": None, "estimate": likely, "left": left}
    why = (
        f"Refused: the evaluations could cost about ${likely:.2f} "
        f"and ${left:.2f} of the round's limit is left"
    )
    if body.version == row["version_tried"]:
        change_round(db, round_id, kept=False, why="the round couldn't afford it")
    return {"go": False, "why": why, "estimate": likely, "left": left}


@router.post(
    "/improver/rounds/{round_id}/verdict",
    operation_id="decide_round",
    dependencies=[AgentKey],
)
def decide_round(round_id: int, db: Db) -> dict[str, Any]:
    """Keep or roll back the version a round tried, by our rule on held-out scores."""
    row = open_round(db, round_id)
    version = row["version_tried"]
    if version is None:
        raise HTTPException(409, f"Round {round_id} hasn't tried a version")
    before = version_scores(db, current_version(db))["held_out"]
    tried = select(runs.c.status).where(
        runs.c.round_id == round_id, runs.c.version == version
    )
    statuses = list(db.execute(tried).scalars())
    after = version_scores(db, version)["held_out"]
    if "stopped" in statuses or after is None or after["runs"] < NEEDED["held_out"]:
        kept, why = False, "its evaluations were stopped before they finished"
    elif before is None:
        kept, why = False, "the current version has no held-out scores to compare"
    else:
        kept, why = keep_or_roll_back(after, before, json.loads(row["settings"]))
    if kept:
        db.execute(update(current).values(version=version))
    change_round(
        db,
        round_id,
        stage="verdict",
        progress=None,
        before=json.dumps(before),
        after=json.dumps(after),
        kept=kept,
        why=why,
    )
    return {
        "verdict": "kept" if kept else "rolled back",
        "why": why,
        "held_out_before": before,
        "held_out_after": after,
        "evaluation_after": version_scores(db, version)["evaluation"],
        "current_version": current_version(db),
    }


@router.post(
    "/improver/rounds/{round_id}/heard",
    operation_id="hear_from_round",
    dependencies=[AgentKey],
)
def hear_from_round(round_id: int, db: Db) -> dict[str, str]:
    """Hear from the agent that it's still working a round, and its evaluation."""
    find_round(db, round_id)
    change_round(db, round_id, heard_at=now())
    return {"status": "heard"}


@router.post(
    "/improver/rounds/{round_id}/fail",
    operation_id="fail_round",
    dependencies=[AgentKey],
)
def fail_round(round_id: int, body: Failed, db: Db) -> dict[str, Any]:
    """Stop a round whose work failed, and its evaluation, with the reason."""
    find_round(db, round_id)
    stop_round(db, round_id, body.reason)
    return round_view(db, find_round(db, round_id))


@router.post(
    "/improver/rounds/{round_id}/finish",
    operation_id="finish_round",
    dependencies=[AgentKey],
)
def finish_round(round_id: int, db: Db) -> dict[str, Any]:
    """Mark a round finished."""
    open_round(db, round_id)
    change_round(
        db,
        round_id,
        status="finished",
        stage="finished",
        progress=None,
        finished_at=now(),
    )
    return round_view(db, find_round(db, round_id))


def may_start(db: Connection, run: dict[str, Any]) -> str | None:
    """Why a running run may not start another claim, or None if it may."""
    if run["status"] != "running":
        return f"Run {run['run_id']} is {run['status']}"
    if run["round_id"] is None:
        return None
    row = find_round(db, run["round_id"])
    if row["status"] != "open":
        return f"Round {row['round_id']} is {row['status']}"
    limit = json.loads(row["settings"])["spending_limit"]
    if spent(db, row["round_id"]) >= limit:
        return f"Round {row['round_id']} has spent its limit of ${limit:.2f}"
    return None


@router.get(
    "/runs/{run_id}/next", operation_id="may_start_claim", dependencies=[AgentKey]
)
def may_start_claim(run_id: int, db: Db) -> dict[str, Any]:
    """Say whether a run may start another claim; one that may not is stopped."""
    run = find_run(db, run_id)
    why = may_start(db, run)
    if why is not None:
        stop_run(db, run_id, why)
    return {"go": why is None, "why": why}
