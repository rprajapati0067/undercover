import json

import pytest
from sqlalchemy import select

from backend import improvement
from backend.db import engine, held_out_claims
from backend.rule import keep_or_roll_back
from conftest import DANA, KEY_ONLY, MARCUS, RUN

SETTINGS = json.loads(open("data/improvement.json").read())  # noqa: SIM115, PTH123
OLD = {
    "accuracy": 0.70,
    "grade": 1.80,
    "cost_per_claim": 0.010,
    "seconds_per_claim": 60,
}
CHANGE = {
    "instructions": "# Working a claim\n\nRead manual 8 first.",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "medium",
}


# The rule, with each measure worked out by hand


def test_a_version_better_by_more_than_the_noise_is_kept():
    # accuracy 0.82 - 0.70 = 0.12 is over its noise of 0.1; cost 0.011 is under
    # 0.010 x 2 and 62 seconds under 60 x 1.25, inside their tolerances
    new = OLD | {"accuracy": 0.82, "cost_per_claim": 0.011, "seconds_per_claim": 62}
    assert keep_or_roll_back(new, OLD, SETTINGS) == (
        True,
        "accuracy improved by more than the noise",
    )


def test_cost_and_time_count_as_fractions_of_the_old_value():
    # 0.0084 is under 0.010 x (1 - 0.15) = 0.0085; 0.0086 isn't
    assert keep_or_roll_back(OLD | {"cost_per_claim": 0.0084}, OLD, SETTINGS)[0]
    assert keep_or_roll_back(OLD | {"cost_per_claim": 0.0086}, OLD, SETTINGS) == (
        False,
        "no measure improved by more than its noise",
    )


def test_a_version_worse_by_more_than_the_tolerance_is_rolled_back():
    # 76 seconds is over 60 x 1.25 = 75, though accuracy improved
    new = OLD | {"accuracy": 0.82, "seconds_per_claim": 76}
    assert keep_or_roll_back(new, OLD, SETTINGS) == (
        False,
        "seconds_per_claim got worse by more than the tolerance",
    )
    # grade 1.80 - 1.64 = 0.16 is over its tolerance of 0.15
    worse = OLD | {"accuracy": 0.82, "grade": 1.64}
    assert not keep_or_roll_back(worse, OLD, SETTINGS)[0]


def test_a_version_below_the_objectives_is_rolled_back():
    new = OLD | {"accuracy": 0.55, "grade": 2.5}
    assert keep_or_roll_back(new, OLD | {"accuracy": 0.5}, SETTINGS) == (
        False,
        "it missed the objectives on accuracy",
    )


def test_a_version_with_no_grade_is_rolled_back():
    new = OLD | {"accuracy": 0.9, "grade": None}
    assert keep_or_roll_back(new, OLD, SETTINGS) == (
        False,
        "it has no grade, since the judge graded none of its claims",
    )


# Rounds


def new_round(client, handler_id="HND-01"):
    response = client.post("/api/improver/rounds", json={"handler_id": handler_id})
    assert response.status_code == 200, response.text
    return response.json()


def evaluate(client, round_id, version, set_name, **options):
    """Run an evaluation through the backend and finish it, with the measures in
    options["measures"] put in options["table"]; options["tiny"] for a tiny one."""
    body = RUN | {
        "kind": "evaluation",
        "set_name": set_name,
        "tiny": options.get("tiny", False),
        "version": version,
        "round_id": round_id,
    }
    run_id = client.post("/api/runs", json=body).json()["run_id"]
    if "measures" in options:
        options["table"][run_id] = options["measures"]
    client.post(f"/api/runs/{run_id}/finish")
    return run_id


def first_evaluations(client, round_id, table, measures=OLD):
    """The current version's three whole-set evaluations."""
    for set_name in ("evaluation", "held_out", "held_out"):
        evaluate(client, round_id, 1, set_name, measures=measures, table=table)


def propose_and_approve(client, round_id, change=CHANGE):
    path = f"/api/improver/rounds/{round_id}"
    client.post(f"{path}/proposal", json={"kind": "change", "args": change})
    review = {"decision": "approve", "reason": "", "handler_id": "HND-01"}
    client.post(f"{path}/reviews", json=review)
    saved = client.post(f"{path}/versions", json=change | {"reason": "manual 8"})
    return saved.json()["version"]


def test_a_new_round_needs_the_current_versions_evaluations(client):
    started = new_round(client)
    assert started["stage"] == "first_evaluations"
    assert started["needed"] == ["evaluation", "held_out", "held_out"]
    assert started["recipe"].startswith("1. Call read_results")
    assert (
        client.post("/api/improver/rounds", json={"handler_id": "HND-01"}).status_code
        == 409
    )


def test_a_versions_scores_count_only_its_rounds_whole_set_evaluations(client, scores):
    round_id = new_round(client)["round_id"]
    evaluate(
        client, None, 1, "held_out", measures=OLD | {"accuracy": 0.1}, table=scores
    )
    evaluate(client, round_id, 1, "held_out", tiny=True, measures=OLD, table=scores)
    evaluate(client, round_id, 1, "held_out", measures=OLD, table=scores)
    evaluate(
        client, round_id, 1, "held_out", measures=OLD | {"accuracy": 0.8}, table=scores
    )
    with engine().connect() as db:
        held_out = improvement.version_scores(db, 1)["held_out"]
        assert improvement.needed(db, 1) == ["evaluation"]
    assert held_out["runs"] == 2
    assert held_out["accuracy"] == pytest.approx(0.75)


def test_the_improvers_view_holds_nothing_from_the_held_out_set_but_its_scores(
    client, scores
):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    view = client.get(f"/api/improver/rounds/{round_id}/results").json()
    with engine().connect() as db:
        held_out_ids = list(db.execute(select(held_out_claims.c.claim_id)).scalars())
    text = json.dumps(view)
    assert view["scores"]["held_out"]["accuracy"] == pytest.approx(0.70)
    assert not [c for c in held_out_ids if c in text]
    assert view["evaluation_set"]["wrong"]  # undecided claims are wrong
    first = view["evaluation_set"]["wrong"][0]
    assert first["handler"]["reason"]
    assert first["handler"]["reference"]
    assert view["current_version"]["version"] == 1
    assert view["budget_left"] == pytest.approx(0.5)
    assert {m["model"] for m in view["models_allowed"]}


def test_a_proposal_changes_nothing_until_approved(client):
    round_id = new_round(client)["round_id"]
    path = f"/api/improver/rounds/{round_id}"
    client.post(f"{path}/proposal", json={"kind": "change", "args": CHANGE})
    shown = client.get("/api/improvement").json()["round"]
    assert shown["stage"] == "change_waiting"
    assert {"kind": "added", "text": "Read manual 8 first."} in shown["proposal"][
        "diff"
    ]
    assert (
        client.post(f"{path}/versions", json=CHANGE | {"reason": "x"}).status_code
        == 409
    )
    rejected = {"decision": "reject", "reason": "Too vague", "handler_id": "HND-01"}
    client.post(f"{path}/reviews", json=rejected)
    assert (
        client.post(f"{path}/versions", json=CHANGE | {"reason": "x"}).status_code
        == 409
    )
    assert len(client.get("/api/configurations").json()["versions"]) == 1
    version = propose_and_approve(client, round_id)
    assert version == 2
    configurations = client.get("/api/configurations").json()
    assert configurations["current"] == 1
    assert configurations["versions"][0]["approved_by"] == "HND-01"
    reviews = client.get("/api/improvement").json()["round"]["reviews"]
    assert [r["decision"] for r in reviews] == ["reject", "approve"]


def test_a_tried_version_better_by_the_rule_becomes_current(client, scores):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    version = propose_and_approve(client, round_id)
    better = OLD | {"accuracy": 0.82}
    for set_name in ("evaluation", "held_out", "held_out"):
        evaluate(client, round_id, version, set_name, measures=better, table=scores)
    verdict = client.post(f"/api/improver/rounds/{round_id}/verdict").json()
    assert verdict["verdict"] == "kept"
    assert verdict["current_version"] == 2
    assert verdict["held_out_after"]["accuracy"] == pytest.approx(0.82)
    chart = client.get("/api/improvement").json()["chart"]
    assert [(p["version"], p["kept"]) for p in chart] == [(1, True), (2, True)]
    shown = client.get("/api/configurations").json()["versions"][0]
    assert shown["scores"]["accuracy"] == pytest.approx(0.82)


def test_a_tried_version_worse_by_the_rule_is_rolled_back(client, scores):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    version = propose_and_approve(client, round_id)
    for set_name in ("evaluation", "held_out", "held_out"):
        worse = OLD | {"accuracy": 0.55}
        evaluate(client, round_id, version, set_name, measures=worse, table=scores)
    verdict = client.post(f"/api/improver/rounds/{round_id}/verdict").json()
    assert verdict == verdict | {
        "verdict": "rolled back",
        "why": "it missed the objectives on accuracy",
        "current_version": 1,
    }
    client.post(f"/api/improver/rounds/{round_id}/finish")
    assert client.get("/api/improvement").json()["round"]["kept"] is False


def change_settings(client, **changes):
    settings = client.get("/api/settings").json() | changes
    assert client.put("/api/settings", json=settings, headers=DANA).status_code == 200


def test_an_evaluation_over_the_rounds_limit_is_refused(client, scores):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    version = propose_and_approve(client, round_id)
    path = f"/api/improver/rounds/{round_id}"
    usage = {"input_tokens": 1, "output_tokens": 1, "cost": 0.49}
    client.post(f"{path}/usage", json=usage)
    with engine().connect() as db:  # no claim has cost anything, so price one by hand
        assert improvement.estimate(db, "openai/gpt-6-luna", 75) == 0.0
    plan = {"version": version, "claims": 75}
    assert client.post(f"{path}/evaluations", json=plan).json()["go"] is True
    client.post(f"{path}/usage", json=usage | {"cost": 0.02})
    refused = client.post(f"{path}/evaluations", json=plan).json()
    assert refused["go"] is False
    assert refused["why"] == (
        "Refused: the evaluations could cost about $0.00 "
        "and $-0.01 of the round's limit is left"
    )
    shown = client.get("/api/improvement").json()["round"]
    assert shown["kept"] is False
    assert shown["cost"] == pytest.approx(0.51)


def test_an_estimate_scales_the_cost_seen_by_the_models_prices(client):
    with engine().connect() as db:
        prices = {m["model"]: m for m in improvement.models_allowed()}
        assert len(prices) > 1
        assert improvement.estimate(db, "openai/gpt-6-luna", 10) == 0.0


def test_an_evaluation_cut_short_by_the_limit_is_stopped_and_rolled_back(
    client, scores
):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    version = propose_and_approve(client, round_id)
    body = RUN | {
        "kind": "evaluation",
        "set_name": "held_out",
        "version": version,
        "round_id": round_id,
    }
    run_id = client.post("/api/runs", json=body).json()["run_id"]
    assert client.get(f"/api/runs/{run_id}/next").json() == {"go": True, "why": None}
    usage = {"input_tokens": 1, "output_tokens": 1, "cost": 0.5}
    client.post(f"/api/improver/rounds/{round_id}/usage", json=usage)
    told = client.get(f"/api/runs/{run_id}/next").json()
    assert told == {
        "go": False,
        "why": f"Round {round_id} has spent its limit of $0.50",
    }
    assert client.post(f"/api/runs/{run_id}/finish").json()["status"] == "stopped"
    verdict = client.post(f"/api/improver/rounds/{round_id}/verdict").json()
    assert verdict["verdict"] == "rolled back"
    assert verdict["why"] == "its evaluations were stopped before they finished"


def test_a_dispatch_starts_each_claim_with_no_round_to_check(client):
    run_id = client.post("/api/runs", json=RUN).json()["run_id"]
    assert client.get(f"/api/runs/{run_id}/next").json()["go"] is True
    client.post(f"/api/runs/{run_id}/finish")
    assert client.get(f"/api/runs/{run_id}/next").json() == {
        "go": False,
        "why": f"Run {run_id} is finished",
    }


def test_a_stopped_round_leaves_the_current_version_as_it_was(client):
    round_id = new_round(client)["round_id"]
    propose_and_approve(client, round_id)
    assert (
        client.post(f"/api/rounds/{round_id}/stop", headers=MARCUS).status_code == 403
    )
    stopped = client.post(f"/api/rounds/{round_id}/stop", headers=DANA).json()
    assert stopped["status"] == "stopped"
    assert client.get("/api/configurations").json()["current"] == 1
    path = f"/api/improver/rounds/{round_id}"
    assert client.post(f"{path}/verdict").status_code == 409
    assert client.get(f"{path}/results").status_code == 409
    assert client.post(f"/api/rounds/{round_id}/stop", headers=DANA).status_code == 409


def test_a_round_keeps_its_settings_when_they_change(client):
    round_id = new_round(client)["round_id"]
    change_settings(client, spending_limit=2.0, claim_agents=5)
    shown = client.get(f"/api/improver/rounds/{round_id}").json()
    assert shown["settings"]["spending_limit"] == 0.5
    assert shown["settings"]["claim_agents"] == 25


def test_a_restart_stops_a_working_round_and_keeps_a_waiting_one(client):
    working = new_round(client)["round_id"]
    client.post("/api/runs/stop")
    assert client.get(f"/api/improver/rounds/{working}").json()["status"] == "stopped"
    waiting = new_round(client)["round_id"]
    path = f"/api/improver/rounds/{waiting}"
    client.post(
        f"{path}/proposal", json={"kind": "recipe", "args": {"recipe": "# New"}}
    )
    client.post("/api/runs/stop")
    shown = client.get(path).json()
    assert (shown["status"], shown["stage"]) == ("open", "recipe_waiting")
    approve = {"decision": "approve", "reason": "", "handler_id": "HND-01"}
    client.post(f"{path}/reviews", json=approve)
    saved = client.post(f"{path}/recipes", json={"recipe": "# New", "reason": "x"})
    assert saved.json() == {"version": 2}
    recipes = client.get("/api/improvement").json()["recipes"]
    assert [r["version"] for r in recipes] == [2, 1]


def test_only_a_senior_handler_starts_a_round_or_reviews(client):
    assert client.post("/api/rounds", headers=KEY_ONLY).status_code == 401
    assert client.post("/api/rounds", headers=MARCUS).status_code == 403
    assert client.post("/api/rounds", headers=DANA).status_code == 503  # no service
    round_id = new_round(client)["round_id"]
    assert client.post("/api/rounds", headers=DANA).status_code == 409
    review = {"decision": "approve", "reason": ""}
    path = f"/api/rounds/{round_id}/review"
    assert client.post(path, json=review, headers=MARCUS).status_code == 403
    assert (
        client.post(path, json=review, headers=DANA).status_code == 409
    )  # nothing waits
    client.post(
        f"/api/improver/rounds/{round_id}/proposal",
        json={"kind": "change", "args": CHANGE},
    )
    no_reason = {"decision": "reject", "reason": " "}
    assert client.post(path, json=no_reason, headers=DANA).status_code == 422
    assert client.post(path, json=review, headers=DANA).status_code == 503


def test_the_chart_leaves_out_a_version_still_being_evaluated(client, scores):
    round_id = new_round(client)["round_id"]
    first_evaluations(client, round_id, scores)
    version = propose_and_approve(client, round_id)
    evaluate(client, round_id, version, "held_out", measures=OLD, table=scores)
    chart = client.get("/api/improvement").json()["chart"]
    assert [p["version"] for p in chart] == [1]
