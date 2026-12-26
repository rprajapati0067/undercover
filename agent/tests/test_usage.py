from itertools import count

from agent import main
from backend.db import engine, usage
from conftest import DANA, USAGE, ask, create_run


def rows(claim_id="CLM-1001"):
    with engine().connect() as db:
        query = usage.select().where(usage.c.claim_id == claim_id)
        return [dict(row) for row in db.execute(query).mappings()]


def new_run(client):
    return create_run(client)


def approve(payout):
    return ask(
        "record_decision",
        decision="approve",
        payout=payout,
        reason="Covered.",
        section="3. Trip Delay",
    )


def test_each_model_call_records_its_tokens_and_cost_with_its_run(agent_backend, stub):
    run_id = new_run(agent_backend)
    main.work_claim("CLM-1001", run_id, stub(ask("get_claim"), approve(420), "Done."))
    calls = [row for row in rows() if row["cost"]]
    assert len(calls) == 4  # the security check's, then the claim agent's three
    assert {row["run_id"] for row in calls} == {run_id}
    first = calls[0]
    assert (first["input_tokens"], first["output_tokens"], first["cost"]) == (
        USAGE["prompt_tokens"],
        USAGE["completion_tokens"],
        USAGE["cost"],
    )


def test_usage_without_a_run(agent_backend):
    body = {
        "run_id": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost": 0.0,
        "seconds": 2.5,
    }
    response = agent_backend.post("/api/claims/CLM-1001/usage", json=body)
    assert response.json() == {"status": "recorded"}
    assert rows()[0]["run_id"] is None
    missing = agent_backend.post("/api/claims/CLM-9999/usage", json=body)
    assert missing.status_code == 404


def test_work_time_leaves_out_the_wait_for_a_sign_off(agent_backend, stub, monkeypatch):
    ticks = count()
    monkeypatch.setattr(main, "clock", lambda: next(ticks))
    run_id = new_run(agent_backend)
    main.work_claim("CLM-1001", run_id, stub(approve(1500), "Approved."))
    for _ in range(3600):  # an hour passes before the handler signs off
        next(ticks)
    agent_backend.post("/api/claims/CLM-1001/signoff", headers=DANA)
    main.carry_on("CLM-1001", None, stub())
    worked = [row for row in rows() if row["seconds"]]
    assert [(row["run_id"], row["seconds"]) for row in worked] == [
        (run_id, 1),
        (None, 1),
    ]


def test_a_failed_attempt_keeps_its_usage_with_its_run(agent_backend, stub):
    run_id = new_run(agent_backend)
    failing = stub(ask("get_claim"), *[RuntimeError("provider down")] * 3)
    assert "Back in the queue" in main.work_claim("CLM-1001", run_id, failing)
    recorded = rows()
    assert sum(row["cost"] for row in recorded) == 2 * USAGE["cost"]  # with the check
    assert any(row["seconds"] for row in recorded)
    assert {row["run_id"] for row in recorded} == {run_id}
