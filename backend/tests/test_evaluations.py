import json
from pathlib import Path

import pytest

from backend.scores import measures, score
from conftest import DANA, create_run, record_decision, stop_everything

EVALS = Path(__file__).parents[2] / "data" / "evals"


def answer_key(name):
    return {a["claim_id"]: a for a in json.loads((EVALS / name).read_text())}


def evaluation(client, set_name="evaluation", tiny=False, concurrency=4):
    return create_run(
        client,
        kind="evaluation",
        set_name=set_name,
        tiny=tiny,
        concurrency=concurrency,
    )


def decide(client, run_id, claim_id, decision, payout):
    client.post(
        f"/api/claims/{claim_id}/start",
        json={"run_id": run_id, "thread_id": f"{claim_id}-t"},
    )
    record_decision(client, claim_id, decision, payout, reason="Why.", section="3")


def test_an_evaluation_copies_the_whole_set_with_new_ids(client):
    queue = client.get("/api/claims").json()
    labelled = [c for c in queue if c["claim_id"] != "CLM-1901"]  # no decision
    run_id = evaluation(client)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    assert len(copies) == 25
    assert copies == [f"{c['claim_id']}-E{run_id}" for c in labelled]
    copy = client.get(f"/api/claims/{copies[0]}").json()
    assert copy["claim"]["claim_id"] == copies[0]
    assert (copy["copy_of"], copy["evaluation_id"]) == (queue[0]["claim_id"], run_id)
    assert client.get("/api/claims").json() == queue


def test_the_tiny_held_out_claims(client):
    run_id = evaluation(client, set_name="held_out", tiny=True)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    tiny = {c for c, a in answer_key("held_out_decisions.json").items() if a["tiny"]}
    assert {c.removesuffix(f"-E{run_id}") for c in copies} == tiny
    assert len(copies) == 5


def test_a_dispatch_never_works_a_copy(client):
    run_id = evaluation(client, tiny=True)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    dispatch = create_run(client)
    taken = client.post(f"/api/runs/{dispatch}/work").json()
    assert not set(taken) & set(copies)
    assert len(taken) == 26


def test_a_copy_holds_nothing_from_the_handlers_decisions(client):
    for set_name, name in (
        ("evaluation", "decisions.json"),
        ("held_out", "held_out_decisions.json"),
    ):
        run_id = evaluation(client, set_name=set_name)
        key = answer_key(name)
        for copy_id in client.post(f"/api/runs/{run_id}/work").json():
            response = client.get(f"/api/claims/{copy_id}")
            text = response.text
            handler = key[copy_id.removesuffix(f"-E{run_id}")]
            assert handler["reason"] not in text
            # the copy's own calculation, from the decision record, is empty
            assert response.json()["calculation"] is None
            if handler["calculation"]:
                worked_out = json.dumps(handler["calculation"], separators=(",", ":"))
                assert worked_out not in text
            for field in ("difficulty", "failure_class", "handler_id"):
                assert f'"{field}"' not in text


def test_a_copy_cannot_be_signed_off(client):
    run_id = evaluation(client, tiny=True)
    copy_id = client.post(f"/api/runs/{run_id}/work").json()[0]
    decide(client, run_id, copy_id, "approve", 1500)
    response = client.post(f"/api/claims/{copy_id}/signoff", headers=DANA)
    assert response.status_code == 409
    assert "copy" in response.json()["detail"]


def test_an_evaluation_needs_a_set_and_a_dispatch_has_none(client):
    body = {"concurrency": 3, "tiny": False, "version": None, "round_id": None}
    evaluation = body | {"kind": "evaluation", "set_name": None}
    dispatch = body | {"kind": "dispatch", "set_name": "held_out"}
    assert client.post("/api/runs", json=evaluation).status_code == 422
    assert client.post("/api/runs", json=dispatch).status_code == 422


def test_an_evaluation_records_its_set_n_model_and_each_claim(client):
    run_id = evaluation(client, tiny=True, concurrency=5)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    decide(client, run_id, copies[0], "decline", 0)
    client.post(
        f"/api/claims/{copies[0]}/usage",
        json={
            "run_id": run_id,
            "input_tokens": 5,
            "output_tokens": 1,
            "cost": 0.01,
            "seconds": 12,
        },
    )
    client.post(f"/api/runs/{run_id}/finish")
    scored = client.get(f"/api/evaluations/{run_id}").json()
    assert (scored["set_name"], scored["tiny"], scored["concurrency"]) == (
        "evaluation",
        True,
        5,
    )
    assert (scored["version"], scored["model"]) == (1, "openai/gpt-6-luna")
    first = scored["claims"][0]
    assert (first["decision"], first["payout"], first["reason"]) == (
        "decline",
        0,
        "Why.",
    )
    assert (first["cost"], first["seconds"]) == (0.01, 12)
    assert first["handler_decision"] in ("approve", "decline", "refer")


def test_the_scoreboard_lists_evaluations_newest_first(client):
    first = evaluation(client, tiny=True)
    stop_everything()
    second = evaluation(client, set_name="held_out", tiny=True)
    client.post(f"/api/runs/{second}/finish")
    board = client.get("/api/evaluations").json()
    assert [(e["run_id"], e["status"], e["claims"]) for e in board] == [
        (second, "finished", 5),
        (first, "stopped", 5),
    ]
    assert set(board[0]["measures"]) == {
        "decision_accuracy",
        "accuracy",
        "cost_of_mistakes",
        "straight_through",
        "cost_per_claim",
        "seconds_per_claim",
        "grade",
        "seconds",
        "judge_cost",
    }
    assert client.get(f"/api/evaluations/{create_run(client)}").status_code == 404


def test_deciding_as_the_handlers_did_scores_full_marks(client):
    run_id = evaluation(client, tiny=True)
    key = answer_key("decisions.json")
    for copy_id in client.post(f"/api/runs/{run_id}/work").json():
        handler = key[copy_id.removesuffix(f"-E{run_id}")]
        decide(client, run_id, copy_id, handler["decision"], handler["payout"])
    scores = client.get(f"/api/evaluations/{run_id}").json()["measures"]
    assert (scores["decision_accuracy"], scores["accuracy"]) == (1, 1)
    assert scores["cost_of_mistakes"] == 0


def row(decision, payout, handler_decision, handler_payout):
    return score(
        {
            "decision": decision,
            "payout": payout,
            "handler_decision": handler_decision,
            "handler_payout": handler_payout,
            "cost": 0.02,
            "seconds": 30.0,
        }
    )


def test_the_measures_match_ones_worked_out_by_hand():
    rows = [
        row("approve", 420.0, "approve", 420.5),  # right, within a dollar
        row("approve", 300.0, "approve", 420.0),  # wrong amount: $120
        row("decline", 0.0, "approve", 800.0),  # wrongful decline: $1,500
        row("approve", 950.0, "decline", 0.0),  # wrongful approval: $950
        row("refer", 0.0, "decline", 0.0),  # needless referral: $50
        row(None, None, "refer", 0.0),  # undecided counts as a referral
    ]
    assert [r["mistake_cost"] for r in rows] == [0.5, 120, 1500, 950, 50, 0]
    assert [r["right"] for r in rows] == [True, False, False, False, False, True]
    assert measures(rows, 95.0) == {
        "decision_accuracy": pytest.approx(3 / 6),
        "accuracy": pytest.approx(2 / 6),
        "cost_of_mistakes": 2620.5,
        "straight_through": pytest.approx(4 / 6),
        "cost_per_claim": pytest.approx(0.02),
        "seconds_per_claim": 30,
        "grade": None,  # these rows have no grades
        "seconds": 95.0,
        "judge_cost": 0.0,
    }
