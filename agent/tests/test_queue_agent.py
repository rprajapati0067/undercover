import runpy
import sys

import dotenv
import pytest
from langchain_core.messages import AIMessage

from agent import queue_agent
from conftest import ask

PROVIDER_DOWN = [RuntimeError("provider down")] * 3


def declined():
    return [
        ask(
            "record_decision",
            decision="decline",
            payout=0,
            reason="Not covered.",
            section="9. General exclusions",
        ),
        AIMessage(content="Declined."),
    ]


def todos(*items):
    return ask(
        "write_todos",
        items=[
            {"claim_id": claim_id, "title": f"Work {claim_id}", "status": status}
            for claim_id, status in items
        ],
    )


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def run(stub, queue, claims, cap):
    return queue_agent.run_queue(cap, stub(*queue), stub(*claims))


def test_run_works_the_queue(agent_backend, stub):
    queue = [
        ask("list_waiting_claims"),
        todos(("CLM-1001", "todo"), ("CLM-1002", "todo")),
        ask("work_claim", claim_id="CLM-1001"),
        todos(("CLM-1001", "done"), ("CLM-1002", "in_progress")),
        ask("work_claim", claim_id="CLM-1002"),
        todos(("CLM-1001", "done"), ("CLM-1002", "done")),
        ask("finish_run", summary="Declined two claims."),
        AIMessage(content="Finished."),
    ]
    assert run(stub, queue, declined() + declined(), 2) == "Declined two claims."
    current = agent_backend.get("/api/runs/current").json()
    assert current["status"] == "finished"
    assert [t["status"] for t in current["todos"]] == ["done", "done"]
    assert claim(agent_backend, "CLM-1002")["decision"] == "decline"
    assert claim(agent_backend, "CLM-1003")["status"] == "waiting"


def test_cap_leaves_the_rest_waiting(agent_backend, stub):
    queue = [
        ask("work_claim", claim_id="CLM-1001"),
        ask("work_claim", claim_id="CLM-1002"),
        AIMessage(content="Stopping at the cap."),
    ]
    run(stub, queue, declined(), 1)
    assert claim(agent_backend, "CLM-1001")["status"] == "decided"
    assert claim(agent_backend, "CLM-1002")["status"] == "waiting"
    line = queue_agent.work_claim(1, "CLM-1003", None)
    assert "not started" in line


def test_failed_claim_does_not_stop_the_run(agent_backend, stub):
    queue = [
        ask("work_claim", claim_id="CLM-1001"),
        ask("work_claim", claim_id="CLM-1002"),
        AIMessage(content="Done."),
    ]
    run(stub, queue, PROVIDER_DOWN + declined(), 0)
    failed = claim(agent_backend, "CLM-1001")
    assert failed["status"] == "waiting"
    assert failed["attempts"] == 1
    assert "provider down" in failed["error"]
    assert claim(agent_backend, "CLM-1002")["status"] == "decided"


def test_failed_claim_is_tried_again(agent_backend, stub):
    queue = [
        ask("work_claim", claim_id="CLM-1001"),
        ask("work_claim", claim_id="CLM-1001"),
        ask("finish_run", summary="One claim declined after a retry."),
        AIMessage(content="Done."),
    ]
    run(stub, queue, PROVIDER_DOWN + declined(), 1)
    retried = claim(agent_backend, "CLM-1001")
    assert retried["status"] == "decided"
    assert retried["attempts"] == 1


def test_claim_that_fails_twice_is_left_for_a_handler(agent_backend, stub):
    queue = [
        ask("work_claim", claim_id="CLM-1001"),
        ask("work_claim", claim_id="CLM-1001"),
        todos(("CLM-1001", "handler")),
        ask("finish_run", summary="CLM-1001 is left for a handler."),
        AIMessage(content="Done."),
    ]
    run(stub, queue, PROVIDER_DOWN + PROVIDER_DOWN, 1)
    assert claim(agent_backend, "CLM-1001")["status"] == "handler"
    current = agent_backend.get("/api/runs/current").json()
    assert current["status"] == "finished"
    assert current["todos"][0]["status"] == "handler"


def test_no_decision_counts_as_a_failure(agent_backend, stub):
    run_id = agent_backend.post("/api/runs", json={"cap": 0}).json()["run_id"]
    line = queue_agent.work_claim(run_id, "CLM-1001", stub(AIMessage(content="Hmm.")))
    assert "without recording a decision" in line
    assert "Back in the queue" in line
    assert claim(agent_backend, "CLM-1001")["attempts"] == 1


def test_missed_claim_is_caught_before_finishing(agent_backend, stub):
    queue = [
        ask("work_claim", claim_id="CLM-1001"),
        ask("finish_run", summary="Too early."),
        ask("work_claim", claim_id="CLM-1002"),
        ask("finish_run", summary="Both claims worked."),
        AIMessage(content="Done."),
    ]
    assert run(stub, queue, declined() + declined(), 2) == "Both claims worked."
    assert claim(agent_backend, "CLM-1002")["status"] == "decided"


def test_decided_claim_is_not_worked_again(agent_backend, stub):
    assert (
        queue_agent.run_claims(["CLM-1001"], stub(*declined())) == "CLM-1001: decline"
    )
    run_id = agent_backend.post("/api/runs", json={"cap": 0}).json()["run_id"]
    line = queue_agent.work_claim(run_id, "CLM-1001", None)
    assert line.startswith("CLM-1001: not started")
    assert claim(agent_backend, "CLM-1001")["decision"] == "decline"
    line = queue_agent.run_claims(["CLM-1001"], None)
    assert line == "CLM-1001 is decided, not waiting."


def test_a_named_claim_is_retried_once(agent_backend, stub):
    line = queue_agent.run_claims(["CLM-1001"], stub(*PROVIDER_DOWN, *declined()))
    assert line == "CLM-1001: decline"
    assert agent_backend.get("/api/runs/current").json()["status"] == "finished"


def test_named_claims_are_worked_in_one_run(agent_backend, stub, monkeypatch):
    seen = []
    real = queue_agent.work_claim

    def work(run_id, claim_id, llm):
        seen.append(agent_backend.get("/api/runs/current").json()["todos"])
        return real(run_id, claim_id, llm)

    monkeypatch.setattr(queue_agent, "work_claim", work)
    queue_agent.run_claims(["CLM-1001"], stub(*declined()))
    claims = ["CLM-1002", "CLM-1001", "CLM-1003"]
    lines = queue_agent.run_claims(claims, stub(*declined(), *declined()))
    assert lines.splitlines() == [
        "CLM-1001 is decided, not waiting.",
        "CLM-1002: decline",
        "CLM-1003: decline",
    ]
    assert [t["status"] for t in seen[1]] == ["in_progress", "todo"]
    run = agent_backend.get("/api/runs/current").json()
    assert (run["status"], run["cap"]) == ("finished", 2)
    assert run["claims_started"] == ["CLM-1002", "CLM-1003"]
    assert [t["status"] for t in run["todos"]] == ["done", "done"]


def test_report_on_an_approval():
    approved = {"claim_id": "CLM-1001", "decision": "approve", "payout": 1250.0}
    paid = approved | {"paid": True, "status": "decided"}
    assert queue_agent.report(paid) == "CLM-1001: approve, payout $1,250.00, paid"
    held = approved | {"paid": False, "status": "awaiting_signoff"}
    assert queue_agent.report(held).endswith("sign-off")
    unpaid = approved | {"paid": False, "status": "in_progress"}
    assert queue_agent.report(unpaid).endswith("not yet paid")


def test_command_line(monkeypatch, capsys):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda override: None)
    monkeypatch.setattr(queue_agent, "carry_on_stopped", lambda: ["carried on"])
    monkeypatch.setattr(queue_agent, "run_claims", lambda ids: f"one {' '.join(ids)}")
    monkeypatch.setattr(queue_agent, "run_queue", lambda cap: f"queue {cap}")
    for argv, printed in (
        (["CLM-1001"], "one CLM-1001"),
        (["CLM-1001", "CLM-1008"], "one CLM-1001 CLM-1008"),
        (["--cap", "5"], "queue 5"),
    ):
        monkeypatch.setattr(sys, "argv", ["agent", *argv])
        runpy.run_module("agent", run_name="__main__")
        assert capsys.readouterr().out.split() == ["carried", "on", *printed.split()]
    monkeypatch.setattr(sys, "argv", ["agent", "--help"])
    with pytest.raises(SystemExit):
        runpy.run_module("agent", run_name="__main__")
    assert "--cap" in capsys.readouterr().out


def test_a_stopped_run_is_finished_by_the_next_run(agent_backend, stub):
    queue = stub(
        ask("list_waiting_claims"),
        ask("work_claim", claim_id="CLM-1001"),
        KeyboardInterrupt(),
        ask("work_claim", claim_id="CLM-1002"),
        ask("finish_run", summary="Declined two claims."),
        AIMessage(content="Finished."),
    )
    claims = stub(*declined(), *declined())
    with pytest.raises(KeyboardInterrupt):
        queue_agent.run_queue(2, queue, claims)
    stopped = agent_backend.get("/api/runs/current").json()
    assert stopped["status"] == "running"
    summary = queue_agent.run_queue(5, queue, claims)
    assert summary.endswith("Declined two claims.")
    assert summary.startswith(f"Finished run {stopped['run_id']}, which was stopped.")
    finished = agent_backend.get("/api/runs/current").json()
    assert (finished["run_id"], finished["status"], finished["cap"]) == (
        stopped["run_id"],
        "finished",
        2,
    )
