import time

import pytest
from sqlalchemy import select

from backend import judge
from backend.db import engine, grades
from backend.scores import average_grade
from conftest import create_run, verdict

CLAIM = {
    "decision": "approve",
    "reason": "Covered under section 3.",
    "section": "3. Trip Delay",
    "handler_decision": "approve",
    "handler_reason": "Delay over six hours.",
    "handler_reference": "Section 3",
}


def test_the_letter_is_the_most_likely_level_not_the_score_rounded(monkeypatch):
    # a score of 1.6 rounds to B (2), but C (1) is the most likely level
    spread = {"0": 0.1, "1": 0.45, "2": 0.15, "3": 0.3}
    monkeypatch.setattr(judge, "decide", lambda state: verdict(1.6, spread))
    graded = judge.judge(CLAIM)
    assert (graded["grade"], graded["letter"]) == (1.6, "C")
    assert (graded["same_grounds"], graded["same_section"]) == (0.9, 0.8)
    assert graded["cost"] == 0.0001


def test_the_judge_sees_both_reasons_side_by_side(monkeypatch):
    seen = []
    monkeypatch.setattr(judge, "decide", lambda state: seen.append(state) or verdict())
    judge.judge(CLAIM)
    assert seen == [
        {
            "handler": {
                "decision": "approve",
                "reason": "Delay over six hours.",
                "reference": "Section 3",
            },
            "agent": {
                "decision": "approve",
                "reason": "Covered under section 3.",
                "section": "3. Trip Delay",
            },
        }
    ]


def test_an_undecided_claim_gets_an_f_without_asking(monkeypatch):
    monkeypatch.setattr(judge, "decide", lambda state: pytest.fail("asked the judge"))
    graded = judge.judge(CLAIM | {"decision": None, "reason": None})
    assert (graded["grade"], graded["letter"], graded["cost"]) == (0.0, "F", 0.0)


def test_a_claim_the_judge_fails_on_is_not_graded(monkeypatch):
    def down(state):
        raise TimeoutError("no answer in 10 seconds")

    monkeypatch.setattr(judge, "decide", down)
    assert judge.judge(CLAIM)["grade"] is None


def test_an_ungraded_claim_is_left_out_of_the_average():
    rows = [{"grade": 3.0}, {"grade": None}, {"grade": 1.0}]
    assert average_grade(rows) == 2.0
    assert average_grade([{"grade": None}]) is None


def test_no_judge_on_a_free_model(monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    monkeypatch.setattr(judge, "decide", lambda state: pytest.fail("asked the judge"))
    assert judge.judge(CLAIM)["grade"] is None


def test_the_one_call_has_no_retries_and_a_short_timeout(monkeypatch):
    sent = {}

    class Decisions:
        def create(self, **kwargs):
            sent.update(kwargs)
            return verdict()

    class Client:
        def __init__(self, api_key):
            self.alpha = type("Alpha", (), {"decisions": Decisions()})()

    monkeypatch.undo()  # the real call, on a stand-in client
    monkeypatch.setattr(judge, "OpenRouter", Client)
    judge.decide({"handler": {}, "agent": {}})
    assert (sent["model"], sent["server_url"]) == (JEV, "https://openrouter.ai")
    assert (sent["timeout_ms"], sent["retries"].strategy) == (10_000, "none")
    assert set(sent["questions"]) == {"grade", "same_grounds", "same_section"}


JEV = judge.JEV


def finish_an_evaluation(client, decide_first=True):
    run_id = create_run(client, kind="evaluation", set_name="evaluation", tiny=True)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    if decide_first:
        client.post(
            f"/api/claims/{copies[0]}/start", json={"run_id": run_id, "thread_id": "t"}
        )
        client.post(
            f"/api/claims/{copies[0]}/decision",
            json={"decision": "decline", "payout": 0, "reason": "No.", "section": "9"},
        )
    client.post(f"/api/runs/{run_id}/finish")
    return run_id, copies


def test_finishing_an_evaluation_grades_its_claims(client):
    run_id, copies = finish_an_evaluation(client)
    evaluation = client.get(f"/api/evaluations/{run_id}").json()
    by_id = {c["claim_id"]: c for c in evaluation["claims"]}
    decided = by_id[copies[0]]
    assert (decided["grade"], decided["letter"]) == (2.2, "B")
    assert (decided["same_grounds"], decided["judge_cost"]) == (0.9, 0.0001)
    undecided = by_id[copies[1]]
    assert (undecided["grade"], undecided["letter"]) == (0.0, "F")
    measures = evaluation["measures"]
    assert measures["grade"] == pytest.approx(2.2 / 5)
    assert measures["judge_cost"] == pytest.approx(0.0001)
    assert measures["cost_per_claim"] == 0  # the judge's cost is kept apart


def test_the_judges_calls_run_in_parallel(client, monkeypatch):
    def slow(state):
        time.sleep(0.5)
        return verdict()

    run_id = create_run(client, kind="evaluation", set_name="evaluation", tiny=True)
    copies = client.post(f"/api/runs/{run_id}/work").json()
    for copy_id in copies:
        client.post(
            f"/api/claims/{copy_id}/start",
            json={"run_id": run_id, "thread_id": copy_id},
        )
        client.post(
            f"/api/claims/{copy_id}/decision",
            json={"decision": "refer", "payout": 0, "reason": "Docs.", "section": "2"},
        )
    monkeypatch.setattr(judge, "decide", slow)
    began = time.monotonic()
    client.post(f"/api/runs/{run_id}/finish")
    assert time.monotonic() - began < 1.5  # five calls of half a second each
    with engine().connect() as db:
        found = db.execute(select(grades.c.grade).where(grades.c.run_id == run_id))
        assert len(found.all()) == 5
