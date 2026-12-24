from fastapi.testclient import TestClient

from agent import dispatcher, main, service
from conftest import ask, create_run


def approve(payout):
    return ask(
        "record_decision",
        decision="approve",
        payout=payout,
        reason="Covered.",
        section="6. Emergency Medical",
    )


def held(client, claim_id, stub):
    run_id = create_run(client)
    body = {"run_id": run_id, "thread_id": f"{claim_id}-t"}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    main.run(claim_id, f"{claim_id}-t", None, stub(approve(1500.0), "Approved."))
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


def test_a_claim_is_marked_as_resuming_while_the_service_carries_it_on(monkeypatch):
    seen = []

    def carry_on(claim_id, run_id):
        seen.append(set(dispatcher.resuming))
        return f"{claim_id}: done"

    monkeypatch.setattr(service, "carry_on", carry_on)
    service.carry_on_traced("CLM-1003")
    assert seen == [{"CLM-1003"}]
    assert dispatcher.resuming == set()
