from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent


def start(client, claim_id, run_id):
    return client.post(f"/api/claims/{claim_id}/start", json={"run_id": run_id})


def decide(client, claim_id, decision="approve", payout=420.0):
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": decision,
            "payout": payout,
            "reason": "Covered.",
            "section": "3. Trip Delay",
        },
    )


def test_seed_puts_every_claim_in_the_queue(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 25
    assert {c["status"] for c in claims} == {"waiting"}
    assert claims[0]["claim_id"] == "CLM-1001"
    assert claims[0]["customer_name"] == "Maya Patel"


def test_no_code_reaches_the_answer_key():
    for folder in ("backend", "agent"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" not in path.parts:
                assert "evals" not in path.read_text(encoding="utf-8"), path


def test_get_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["claim"]["claim_type"] == "trip_delay"
    assert claim["policy"]["policy_id"] == "POL-2001"
    assert claim["plan"]["plan"] == "premium"
    assert claim["customer"]["previous_claims"][0]["claim_id"] == "CLM-0412"


def test_unknown_claim(client):
    assert client.get("/api/claims/CLM-0000").status_code == 404


def test_start_claim(client, new_run):
    run_id = new_run()
    assert start(client, "CLM-1001", run_id).json()["status"] == "in_progress"
    assert start(client, "CLM-1001", run_id).status_code == 409


def test_start_needs_a_running_run(client):
    assert start(client, "CLM-1001", 99).status_code == 409


def test_decision_only_from_in_progress(client, new_run):
    assert decide(client, "CLM-1001").status_code == 409
    start(client, "CLM-1001", new_run())
    assert decide(client, "CLM-1001").json()["status"] == "decided"
    assert decide(client, "CLM-1001").status_code == 409


def test_decline_has_no_payout(client, new_run):
    start(client, "CLM-1001", new_run())
    assert decide(client, "CLM-1001", "decline", 10.0).status_code == 422
    assert decide(client, "CLM-1001", "decline", 0).json()["decision"] == "decline"


def test_large_approval_waits_for_signoff(client, new_run):
    start(client, "CLM-1001", new_run())
    assert decide(client, "CLM-1001", payout=1500.0).json()["status"] == (
        "awaiting_signoff"
    )


def test_pay_claim(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001")
    pay = "/api/claims/CLM-1001/pay"
    assert client.post(pay, json={"amount": 400.0}).status_code == 409
    assert client.post(pay, json={"amount": 420.0}).json()["paid"] is True
    assert client.post(pay, json={"amount": 420.0}).status_code == 409


def test_cannot_pay_a_decline(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", "decline", 0)
    assert (
        client.post("/api/claims/CLM-1001/pay", json={"amount": 0}).status_code == 409
    )


def test_payment_over_the_limit_needs_signoff(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", payout=1500.0)
    pay = "/api/claims/CLM-1001/pay"
    response = client.post(pay, json={"amount": 1500.0})
    assert response.status_code == 409
    assert "sign-off" in response.json()["detail"]
    signoff = "/api/claims/CLM-1001/signoff"
    assert client.post(signoff, json={"handler_id": "HND-99"}).status_code == 403
    claim = client.post(signoff, json={"handler_id": "HND-01"}).json()
    assert claim["status"] == "decided"
    assert claim["paid"] is True
    assert claim["signed_off_by"] == "HND-01"
    assert client.post(pay, json={"amount": 1500.0}).status_code == 409


@pytest.mark.parametrize(("failures", "status"), [(1, "waiting"), (2, "handler")])
def test_fail_claim(client, new_run, failures, status):
    run_id = new_run()
    claim = {}
    for _ in range(failures):
        start(client, "CLM-1001", run_id)
        claim = client.post(
            "/api/claims/CLM-1001/fail", json={"error": "timeout"}
        ).json()
    assert claim["status"] == status
    assert claim["attempts"] == failures


def test_fail_only_from_in_progress(client):
    response = client.post("/api/claims/CLM-1001/fail", json={"error": "timeout"})
    assert response.status_code == 409


def test_steps(client):
    for text in ("first", "second"):
        client.post("/api/claims/CLM-1001/steps", json={"kind": "tool", "text": text})
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [s["text"] for s in steps] == ["first", "second"]


def test_every_operation_is_well_formed(client):
    schema = client.get("/openapi.json").json()
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            assert operation.get("operationId"), (method, path)
            assert "\n" not in operation["description"].strip(), (method, path)
            assert all(p["required"] for p in operation.get("parameters", []))
    for name, model in schema["components"]["schemas"].items():
        if "Error" not in name:
            assert set(model.get("required", [])) == set(model["properties"]), name


def test_list_handlers(client):
    handlers = client.get("/api/handlers").json()
    assert [h["handler_id"] for h in handlers] == ["HND-01", "HND-02", "HND-03"]
