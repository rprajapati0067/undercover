import pytest
from fastapi.testclient import TestClient

from agent import main, queue_agent, service
from conftest import ask


def approve(payout):
    return ask(
        "record_decision",
        decision="approve",
        payout=payout,
        reason="Covered.",
        section="6. Emergency Medical",
    )


def held(client, claim_id, stub):
    run_id = client.post("/api/runs", json={"cap": 0}).json()["run_id"]
    body = {"run_id": run_id, "thread_id": f"{claim_id}-t"}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    main.run(claim_id, f"{claim_id}-t", stub(approve(1500.0), "Approved."))
    client.post(f"/api/claims/{claim_id}/signoff", json={"handler_id": "HND-01"})


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def test_the_service_picks_a_signed_off_claim_back_up(agent_backend, stub, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    held(agent_backend, "CLM-1003", stub)
    assert claim(agent_backend, "CLM-1003")["status"] == "in_progress"
    with TestClient(service.app) as agent:
        assert agent.get("/api/health").json() == {"status": "ok"}
        response = agent.post("/api/claims/CLM-1003/resume")
    assert (response.status_code, response.json()) == (202, {"status": "accepted"})
    paid = claim(agent_backend, "CLM-1003")
    assert (paid["status"], paid["paid"]) == ("decided", True)


def test_a_run_first_carries_on_stopped_and_signed_off_claims(agent_backend, stub):
    held(agent_backend, "CLM-1003", stub)
    run_id = agent_backend.post("/api/runs", json={"cap": 0}).json()["run_id"]
    llm = stub(ask("get_claim"), KeyboardInterrupt(), approve(300.0), "Approved.")
    with pytest.raises(KeyboardInterrupt):
        queue_agent.work_claim(run_id, "CLM-1001", llm)
    lines = queue_agent.carry_on_stopped(llm)
    assert lines == [
        "CLM-1001: approve, payout $300.00, paid",
        "CLM-1003: approve, payout $1,500.00, paid",
    ]
    assert claim(agent_backend, "CLM-1001")["attempts"] == 0
