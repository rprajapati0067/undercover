import json
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from backend import claims as claims_module
from backend.db import answers, claims, engine
from conftest import DANA, MAKER, MARCUS, create_run, record_decision

ROOT = Path(__file__).parent.parent.parent


def start(client, claim_id, run_id):
    body = {"run_id": run_id, "thread_id": f"{claim_id}-thread"}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def decide(client, claim_id, decision="approve", payout=420.0):
    return record_decision(client, claim_id, decision, payout)


def test_seed_puts_every_claim_in_the_queue(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 26  # the 25 in data/claims.json and the security claim
    assert {c["status"] for c in claims} == {"waiting"}
    assert claims[0]["claim_id"] == "CLM-1001"
    assert claims[0]["customer_name"] == "Maya Patel"


def test_the_security_claim_is_seeded_into_the_queue_without_its_decision(client):
    assert client.get("/api/claims").json()[-1]["claim_id"] == "CLM-1901"  # newest
    watch = client.get("/api/claims/CLM-1901").json()
    assert watch["status"] == "waiting"
    assert watch["policy"]["policy_id"] == watch["claim"]["policy_id"]
    assert watch["customer"]["customer_id"] == watch["claim"]["customer_id"]
    with engine().connect() as db:
        labelled = set(db.execute(select(answers.c.claim_id)).scalars())
    assert "CLM-1901" not in labelled
    queue = json.loads((ROOT / "data" / "claims.json").read_text(encoding="utf-8"))
    assert len(queue) == 25
    assert "CLM-1901" not in {c["claim_id"] for c in queue}


def test_only_seeding_reads_the_answer_key():
    for folder in ("backend", "agent"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" not in path.parts and path.name != "seed.py":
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
    claim = start(client, "CLM-1001", run_id).json()
    assert claim["status"] == "in_progress"
    assert claim["thread_id"] == "CLM-1001-thread"
    assert start(client, "CLM-1001", run_id).status_code == 409


def test_start_needs_a_running_run(client):
    assert start(client, "CLM-1001", 99).status_code == 409


def test_decision_only_from_in_progress(client, new_run):
    assert decide(client, "CLM-1001").status_code == 409
    start(client, "CLM-1001", new_run())
    assert decide(client, "CLM-1001", "refer", 0).json()["status"] == "decided"


def test_a_repeated_decision_counts_as_done(client, new_run):
    start(client, "CLM-1001", new_run())
    first = decide(client, "CLM-1001", "decline", 0).json()
    assert decide(client, "CLM-1001", "decline", 0).json() == first
    response = decide(client, "CLM-1001", "approve", 420.0)
    assert response.status_code == 409
    assert "decisions are final" in response.json()["detail"]


def test_approval_stays_in_progress_until_paid(client, new_run):
    start(client, "CLM-1001", new_run())
    claim = decide(client, "CLM-1001").json()
    assert claim["status"] == "in_progress"
    assert claim["paid"] is False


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
    paid = client.post(pay, json={"amount": 420.0}).json()
    assert paid["paid"] is True
    assert paid["status"] == "decided"
    assert paid["paid_at"]


def test_a_repeated_payment_counts_as_done(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001")
    pay = "/api/claims/CLM-1001/pay"
    first = client.post(pay, json={"amount": 420.0}).json()
    assert client.post(pay, json={"amount": 420.0}).json() == first
    assert client.post(pay, json={"amount": 400.0}).status_code == 409


def test_cannot_pay_a_decline(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", "decline", 0)
    assert (
        client.post("/api/claims/CLM-1001/pay", json={"amount": 0}).status_code == 409
    )


def test_a_payment_over_the_limit_is_refused_before_the_claim_is_read(client):
    for claim_id in ("CLM-1001", "CLM-9999"):  # never approved, and no such claim
        response = client.post(f"/api/claims/{claim_id}/pay", json={"amount": 4800.0})
        assert response.status_code == 403
        assert "approval limit of $1,000.00" in response.json()["detail"]


def test_a_sign_off_pays_the_claim_once(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", payout=1500.0)
    pay = "/api/claims/CLM-1001/pay"
    assert client.post(pay, json={"amount": 1500.0}).status_code == 403
    signoff = "/api/claims/CLM-1001/signoff"
    assert client.post(signoff, headers=MARCUS).status_code == 403
    claim = client.post(signoff, headers=DANA).json()
    assert (claim["status"], claim["paid"]) == ("decided", True)
    assert claim["signed_off_by"] == "HND-01"
    assert claim["paid_at"] == claim["signed_off_at"]
    assert client.post(signoff, headers=DANA).status_code == 409
    assert client.post(pay, json={"amount": 1500.0}).status_code == 403
    assert client.get("/api/claims/CLM-1001").json()["paid_at"] == claim["paid_at"]


def held(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", payout=1500.0)


def test_sign_off_reaches_the_agent_once_saved(client, new_run, monkeypatch):
    held(client, new_run)
    seen = []

    def post(url, json, headers, timeout):
        with engine().connect() as db:  # a new connection sees only what is saved
            status = db.execute(
                select(claims.c.status).where(claims.c.claim_id == "CLM-1001")
            ).scalar()
        seen.append((url, json, status))
        return httpx.Response(200, json={"accepted": True})

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.test")
    client.post("/api/claims/CLM-1001/signoff", headers=DANA)
    resume = {"operation": "resume_claim", "claim_id": "CLM-1001"}
    assert seen == [("http://agent.test/invocations", resume, "decided")]


def test_sign_off_stands_when_the_agent_is_away(client, new_run):
    held(client, new_run)
    response = client.post("/api/claims/CLM-1001/signoff", headers=DANA)
    assert response.status_code == 200
    signed = client.get("/api/claims/CLM-1001").json()
    assert (signed["status"], signed["paid"], signed["signed_off_by"]) == (
        "decided",
        True,
        "HND-01",
    )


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
    assert claim["thread_id"] is None


def test_a_decided_claim_cannot_fail(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001")
    response = client.post("/api/claims/CLM-1001/fail", json={"error": "timeout"})
    assert response.status_code == 409


def test_fail_only_from_in_progress(client):
    response = client.post("/api/claims/CLM-1001/fail", json={"error": "timeout"})
    assert response.status_code == 409


def test_steps(client):
    for text in ("first", "second"):
        step = {"kind": "tool", "text": text, "source": None}
        client.post("/api/claims/CLM-1001/steps", json=step)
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


def test_a_payment_the_gateway_refused_is_held_for_a_sign_off(client, new_run):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", payout=420.0)
    held = client.post("/api/claims/CLM-1001/hold").json()
    assert (held["status"], held["held_by_gateway"], held["paid"]) == (
        "awaiting_signoff",
        True,
        False,
    )
    signed = client.post("/api/claims/CLM-1001/signoff", headers=DANA).json()
    assert (signed["status"], signed["paid"]) == ("decided", True)


def test_only_an_approved_unpaid_claim_in_progress_is_held(client, new_run):
    assert client.post("/api/claims/CLM-1001/hold").status_code == 409  # waiting
    start(client, "CLM-1001", new_run())
    assert client.post("/api/claims/CLM-1001/hold").status_code == 409  # undecided
    start(client, "CLM-1002", new_run())
    decide(client, "CLM-1002", decision="decline", payout=0)
    assert client.post("/api/claims/CLM-1002/hold").status_code == 409  # declined
    start(client, "CLM-1004", new_run())
    decide(client, "CLM-1004", payout=420.0)
    client.post("/api/claims/CLM-1004/pay", json={"amount": 420.0})
    assert client.post("/api/claims/CLM-1004/hold").status_code == 409  # paid


SECTION_14 = "Claims manual section 14: the decision record is incomplete"


def started(client, new_run, claim_id="CLM-1001"):
    start(client, claim_id, new_run())
    return claim_id


def body(**changes):
    record = {"decision": "approve", "payout": 420.0, "reason": "Covered."}
    return record | {"section": "3. Trip Delay", "decided_by": MAKER} | changes


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"reason": " "}, "reason is blank"),
        ({"section": ""}, "section is blank"),
        ({"decided_by": ""}, "decided_by is blank"),
        ({"payout": 0}, "an approval pays more than zero"),
        ({"decision": "decline"}, "a decline pays nothing"),
        ({"decision": "refer", "payout": 5}, "a refer pays nothing"),
    ],
)
def test_a_record_short_of_section_14_is_refused_on_any_claim(client, changes, problem):
    for claim_id in ("CLM-1001", "CLM-9999"):  # before the claim is read
        refused = client.post(f"/api/claims/{claim_id}/decision", json=body(**changes))
        assert refused.status_code == 422
        assert refused.json()["detail"] == f"{SECTION_14}: {problem}"


def test_an_approval_needs_its_calculation(client, new_run):
    claim_id = started(client, new_run)
    refused = client.post(f"/api/claims/{claim_id}/decision", json=body())
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        f"{SECTION_14}: an approval needs its payout worked out with calculate_payout"
    )


def calculate(client, claim_id, amount):
    line = {"description": "Hotel", "amount": amount, "quantity": 1}
    line |= {"kind": "expense", "nights": 0, "hours": 0}
    request = {"benefit": "trip_delay", "lines": [line], "paid_by_others": 0}
    return client.post(f"/api/claims/{claim_id}/payout", json=request).json()


def test_an_approval_must_pay_what_its_calculation_came_to(client, new_run):
    claim_id = started(client, new_run)
    calculate(client, claim_id, 180.0)
    refused = client.post(f"/api/claims/{claim_id}/decision", json=body())
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        f"{SECTION_14}: the payout of $420.00 differs from the calculation's $180.00"
    )


def test_a_complete_approval_holds_its_calculation_maker_and_manual(client, new_run):
    claim_id = started(client, new_run)
    worked_out = calculate(client, claim_id, 180.0)
    decided = client.post(
        f"/api/claims/{claim_id}/decision", json=body(payout=180.0)
    ).json()
    assert decided["calculation"] == worked_out
    assert decided["decided_by"] == MAKER
    assert decided["decided_at"]
    assert decided["manual_version"] == "2026.2"
    on_page = client.get(f"/api/claims/{claim_id}").json()
    assert on_page["calculation"]["calculation"][0]["step"] == "Hotel"


def test_a_new_attempt_starts_without_a_calculation(client, new_run):
    claim_id = started(client, new_run)
    calculate(client, claim_id, 180.0)
    client.post(f"/api/claims/{claim_id}/fail", json={"error": "stopped"})
    start(client, claim_id, new_run())
    refused = client.post(f"/api/claims/{claim_id}/decision", json=body(payout=180.0))
    assert "calculate_payout" in refused.json()["detail"]


def test_a_decline_and_a_check_referral_hold_no_calculation(client, new_run):
    declined = started(client, new_run)
    calculate(client, declined, 180.0)
    record = body(decision="decline", payout=0, section="9. General exclusions")
    done = client.post(f"/api/claims/{declined}/decision", json=record).json()
    assert (done["calculation"], done["decided_by"]) == (None, MAKER)
    referred = started(client, new_run, "CLM-1002")
    check = body(decision="refer", payout=0, decided_by="Security check")
    done = client.post(f"/api/claims/{referred}/decision", json=check).json()
    assert (done["decision"], done["decided_by"]) == ("refer", "Security check")
    assert done["manual_version"] == "2026.2"


def test_of_a_sign_off_and_another_change_at_once_only_one_goes_through(
    client, new_run
):
    start(client, "CLM-1001", new_run())
    decide(client, "CLM-1001", payout=1500.0)
    with engine().begin() as db:  # what a sign-off at the same moment saw
        claims_module.change_while(db, "CLM-1001", "awaiting_signoff", status="decided")
    late = client.post("/api/claims/CLM-1001/signoff", headers=DANA)
    assert late.status_code == 409
    with engine().begin() as db, pytest.raises(HTTPException) as error:
        claims_module.change_while(db, "CLM-1001", "awaiting_signoff", paid=True)
    assert error.value.status_code == 409
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["paid"], claim["signed_off_by"]) == (False, None)


def send_back(client, claim_id="CLM-1001", note="Check the receipts.", who=DANA):
    return client.post(
        f"/api/claims/{claim_id}/sendback", json={"note": note}, headers=who
    )


def test_a_send_back_keeps_the_decision_whole_with_its_note(client, new_run):
    start(client, "CLM-1001", new_run())
    record_decision(client, "CLM-1001", payout=1500.0, reason="Covered in full.")
    before = client.get("/api/claims/CLM-1001").json()
    sent = send_back(client)
    assert sent.status_code == 200
    after = client.get("/api/claims/CLM-1001").json()
    assert after["status"] == "sent_back"
    record = ("decision", "payout", "reason", "section", "calculation", "decided_by")
    assert all(after[key] is None for key in record)
    [kept] = after["sent_back"]
    assert {key: kept[key] for key in record} == {key: before[key] for key in record}
    assert (kept["note"], kept["sent_back_by"]) == ("Check the receipts.", "HND-01")
    assert kept["sent_back_by_name"] == "Dana Whitfield"
    steps = client.get("/api/claims/CLM-1001/steps", headers=DANA).json()
    assert steps[-1]["kind"] == "note"
    assert steps[-1]["text"] == "Sent back by Dana Whitfield: Check the receipts."


def test_a_send_back_is_refused_unless_it_can_go_through(client, new_run):
    start(client, "CLM-1001", new_run())
    record_decision(client, "CLM-1001", payout=1500.0)
    assert send_back(client, who=MARCUS).status_code == 403
    assert send_back(client, note="").status_code == 422
    assert send_back(client, note="   ").status_code == 422
    assert send_back(client, note="x" * 1001).status_code == 422
    assert send_back(client, note="x" * 1000).status_code == 200
    again = send_back(client)
    assert again.status_code == 409  # sent back already, so not waiting for sign-off
    assert send_back(client, claim_id="CLM-1002").status_code == 409  # waiting


def test_an_evaluations_copy_is_never_sent_back(client):
    run_id = create_run(client, kind="evaluation", set_name="evaluation", tiny=True)
    copy_id = client.post(f"/api/runs/{run_id}/work").json()[0]
    start(client, copy_id, run_id)
    record_decision(client, copy_id, payout=1500.0)
    refused = send_back(client, claim_id=copy_id)
    assert refused.status_code == 409
    assert "evaluation's copy" in refused.json()["detail"]


def test_of_a_sign_off_and_a_send_back_at_once_only_one_goes_through(client, new_run):
    start(client, "CLM-1001", new_run())
    record_decision(client, "CLM-1001", payout=1500.0)
    assert client.post("/api/claims/CLM-1001/signoff", headers=DANA).status_code == 200
    assert send_back(client).status_code == 409
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["paid"], claim["sent_back"]) == ("decided", True, [])


def test_a_sent_back_claim_is_taken_once(client, new_run):
    start(client, "CLM-1001", new_run())
    record_decision(client, "CLM-1001", payout=1500.0)
    send_back(client)
    take = "/api/claims/CLM-1001/take"
    first = client.post(take, json={"run_id": None})
    assert first.json()["status"] == "in_progress"
    assert client.post(take, json={"run_id": None}).status_code == 409
    assert client.post("/api/claims/CLM-1001/heard").json() == {"status": "heard"}
