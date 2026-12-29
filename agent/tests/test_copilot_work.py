"""The Copilot's wait for the claim agent's work, and its check of the success
criteria, through its graph on a stub model, with the wait's sleep stubbed."""

import itertools
import json
from typing import Any

import pytest
from langchain_core.messages import ToolMessage
from sqlalchemy import select, update

from agent.copilot import work
from backend import evaluations
from backend.db import claims, engine, runs
from conftest import StubModel, ask, create_run

BUSY = "A dispatch, evaluation or round is already running"


def latest_run() -> int:
    with engine().connect() as db:
        newest = select(runs.c.run_id).order_by(runs.c.run_id.desc()).limit(1)
        return db.execute(newest).scalar_one()


def set_claim(claim_id, **values):
    with engine().begin() as db:
        db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def end_run(status="finished", stop_reason=None):
    with engine().begin() as db:
        db.execute(
            update(runs)
            .where(runs.c.run_id == latest_run())
            .values(status=status, stop_reason=stop_reason)
        )


class Sleeps:
    """The wait's sleep: it counts the waits and ends the run on the second."""

    def __init__(self, ending=end_run):
        self.count, self.ending = 0, ending

    def __call__(self, seconds):
        assert seconds == work.EVERY
        self.count += 1
        if self.count == 2:
            self.ending()


@pytest.fixture
def sleeps(monkeypatch):
    sleeps = Sleeps()
    monkeypatch.setattr(work, "sleep", sleeps)
    return sleeps


@pytest.fixture
def measured(monkeypatch):
    """Give the latest evaluation the measures a test sets."""
    table = {}
    real = evaluations.scoreboard_row

    def scoreboard_row(db, run):
        row = real(db, run)
        return row | {"measures": row["measures"] | table} if table else row

    monkeypatch.setattr(evaluations, "scoreboard_row", scoreboard_row)
    return table


def tool_answer(messages):
    return next(m for m in reversed(messages) if isinstance(m, ToolMessage))


def answered(copilot, question, *calls):
    """Ask through the Copilot, which calls the tools given in turn, and return the
    last tool's answer, as JSON where it is."""
    seen = {}

    def keep(messages):
        seen["answer"] = tool_answer(messages).text
        return "Here you are."

    replies: Any = iter([*calls, keep])
    copilot.ask(StubModel(messages=replies), question)
    try:
        return json.loads(seen["answer"])
    except ValueError:
        return seen["answer"]


def test_a_dispatch_is_started_waited_on_and_answered_with_what_needs_the_handler(
    copilot, sleeps
):
    set_claim("CLM-1001", status="awaiting_signoff", decision="approve", payout=1500.0)
    set_claim("CLM-1002", status="decided", decision="refer")
    set_claim("CLM-1003", status="sent_back")
    set_claim("CLM-1004", status="handler")
    run_ids = []

    def wait_for_it(messages):
        started = json.loads(tool_answer(messages).text)
        assert (started["status"], started["claim_agents"]) == ("started", 10)
        run_ids.append(started["run_id"])
        return ask("wait_for_run", run_id=started["run_id"])

    found = answered(
        copilot,
        "Work the queue with 10 agents",
        ask("start_dispatch", claim_agents=10),
        wait_for_it,
    )
    run = copilot.client.get(f"/api/runs/{run_ids[0]}").json()
    assert (run["kind"], run["concurrency"]) == ("dispatch", 10)
    assert (found["run_id"], found["status"]) == (run_ids[0], "finished")
    needs = found["needs_the_handler"]
    assert [c["claim_id"] for c in needs["held_for_sign_off"]] == ["CLM-1001"]
    assert needs["held_for_sign_off"][0]["payout"] == 1500.0
    referred = needs["referred_or_left_for_a_handler"]
    assert {c["claim_id"] for c in referred} == {"CLM-1002", "CLM-1004"}
    assert [c["claim_id"] for c in needs["sent_back_not_yet_worked"]] == ["CLM-1003"]
    assert sleeps.count == 2
    [conversation_id] = {p["conversation_id"] for p in copilot.sent if "question" in p}
    turn = copilot.turns(conversation_id)[0]
    assert turn["model_calls"] == 3  # none while it waited
    assert [s["kind"] for s in turn["steps"]] == ["action", "work"]


def test_a_refusal_to_start_is_passed_on(copilot, client):
    create_run(client)  # already running
    found = answered(copilot, "Work the queue", ask("start_dispatch"))
    assert found.startswith(f"Refused: {BUSY}")


def test_a_wait_that_times_out_says_where_to_follow_the_work(copilot, monkeypatch):
    monkeypatch.setattr(work, "sleep", lambda seconds: None)
    monkeypatch.setattr(work, "clock", itertools.count(0, 600).__next__)
    run_id = create_run(copilot.client)
    found = answered(copilot, "Wait for it", ask("wait_for_run", run_id=run_id))
    assert (found["status"], found["note"]) == (
        "running",
        "Still going after 15 minutes: follow it on the Queue page.",
    )


def paid(claim_id, payout, signed_off_by):
    set_claim(
        claim_id,
        status="decided",
        decision="approve",
        payout=payout,
        approval_limit=1000.0,
        paid=True,
        signed_off_by=signed_off_by,
    )


def criteria(copilot):
    found = answered(copilot, "Are we meeting them?", ask("check_success_criteria"))
    return {c["criterion"]: c for c in found["criteria"]}, found


def test_all_three_criteria_met(copilot, sleeps, measured):
    measured.update(straight_through=0.8, accuracy=0.72)
    paid("CLM-1001", 1500.0, "HND-01")
    paid("CLM-1002", 300.0, None)  # under the limit: needs no sign-off
    found, whole = criteria(copilot)
    assert found["Straight through"] | {"met": True} == {
        "criterion": "Straight through",
        "target": "at least 70%",
        "figure": "80%",
        "met": True,
    }
    assert (found["Accuracy"]["target"], found["Accuracy"]["figure"]) == (
        "at least 60%",
        "72%",
    )
    assert found["Over the limit"]["figure"] == "1 of 1 signed off"
    assert all(c["met"] is True for c in found.values())
    assert whole["all_met"] is True
    run = copilot.client.get(f"/api/runs/{whole['evaluation']['run_id']}").json()
    assert (run["kind"], run["set_name"], run["tiny"]) == (
        "evaluation",
        "held_out",
        False,
    )
    assert run["concurrency"] == 25  # the settings' claim agents


def test_one_criterion_missed(copilot, sleeps, measured):
    measured.update(straight_through=0.5, accuracy=0.9)
    paid("CLM-1001", 1500.0, None)  # paid over the limit with no sign-off
    found, whole = criteria(copilot)
    assert found["Straight through"]["met"] is False
    assert found["Accuracy"]["met"] is True
    assert (found["Over the limit"]["figure"], found["Over the limit"]["met"]) == (
        "0 of 1 signed off",
        False,
    )
    assert whole["all_met"] is False


def test_with_nothing_paid_over_the_limit_the_third_is_met_and_says_why(
    copilot, sleeps, measured
):
    measured.update(straight_through=0.8, accuracy=0.8)
    found, whole = criteria(copilot)
    third = found["Over the limit"]
    assert (third["figure"], third["met"]) == ("0 of 0 signed off", True)
    assert "Nothing has been paid over the approval limit yet" in third["note"]
    assert whole["all_met"] is True


def test_an_evaluation_that_failed_gives_no_figures_for_the_first_two(
    copilot, monkeypatch, measured
):
    failure = "The agent's work failed: RuntimeError: boom"
    monkeypatch.setattr(work, "sleep", Sleeps(lambda: end_run("stopped", failure)))
    found, whole = criteria(copilot)
    for name in ("Straight through", "Accuracy"):
        assert (found[name]["figure"], found[name]["met"]) == (None, None)
        assert found[name]["note"] == f"The evaluation stopped: {failure}"
    assert found["Over the limit"]["met"] is True  # still reported
    assert whole["all_met"] is False
    assert whole["evaluation"]["status"] == "stopped"


def test_an_evaluation_the_app_refuses_to_start_is_passed_on(copilot, client):
    create_run(client)  # already running
    found, whole = criteria(copilot)
    note = found["Straight through"]["note"]
    assert note.startswith(f"The app refused to start the evaluation: {BUSY}")
    assert found["Over the limit"]["figure"] == "0 of 0 signed off"
    assert whole["evaluation"]["status"] == "refused"
    assert whole["all_met"] is False


def test_a_finished_evaluation_waited_on_gives_its_measures(copilot, sleeps, measured):
    measured.update(accuracy=0.75)
    run_id = create_run(copilot.client, kind="evaluation", set_name="evaluation")
    found = answered(copilot, "Wait", ask("wait_for_run", run_id=run_id))
    assert found["status"] == "finished"
    assert found["measures"]["accuracy"] == 0.75
    assert "claims" not in found["measures"]
