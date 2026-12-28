from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from agent import dispatcher, main
from backend.db import claims, engine
from conftest import DANA, approval, ask, create_run

NOTE = "The airline already paid $350 for the bag. Take it off."


@pytest.fixture
def no_waits(agent_backend, monkeypatch):
    monkeypatch.setattr(dispatcher, "RETRY_DELAY", 0)
    return agent_backend


def only(client, kept):
    """Leave only the given claims of the queue waiting, deciding the rest."""
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id.not_in(kept), claims.c.evaluation_id.is_(None))
            .values(status="decided")
        )


def claim(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}").json()


def kinds(client, claim_id="CLM-1001"):
    steps = client.get(f"/api/claims/{claim_id}/steps").json()
    return [s["kind"] for s in steps]


def held(client, stub, payout=1500.0):
    """Work CLM-1001 in a dispatch to an approval that waits for a sign-off."""
    only(client, ["CLM-1001"])
    run_id = create_run(client)
    dispatcher.dispatch(run_id, 1, stub(*approval(payout), "Approved."))
    assert claim(client)["status"] == "awaiting_signoff"
    client.post(f"/api/runs/{run_id}/finish")


def send_back(client, note=NOTE, claim_id="CLM-1001"):
    sent = client.post(
        f"/api/claims/{claim_id}/sendback", json={"note": note}, headers=DANA
    )
    assert sent.status_code == 200, sent.text
    return sent.json()


def reads_the_note(seen):
    """A model reply that keeps the note the model was given, then declines."""

    def reply(messages):
        seen.append(messages[-1].text)
        return ask(
            "record_decision",
            decision="decline",
            payout=0,
            reason="The airline paid for it.",
            section="9",
        )

    return reply


def test_a_send_back_the_agent_never_received_is_worked_by_the_next_dispatch(
    no_waits, stub
):
    held(no_waits, stub)
    sent = send_back(no_waits)  # the agent can't be reached in the tests
    assert (sent["status"], sent["decision"]) == ("sent_back", None)
    seen = []
    lines = dispatcher.dispatch(
        create_run(no_waits), 1, stub(reads_the_note(seen), "Declined.")
    )
    assert lines == ["CLM-1001: decline"]
    assert "Dana Whitfield, a senior handler" in seen[0]
    assert NOTE in seen[0]
    decided = claim(no_waits)
    assert (decided["status"], decided["decision"], decided["paid"]) == (
        "decided",
        "decline",
        False,
    )
    [kept] = decided["sent_back"]
    assert (kept["decision"], kept["payout"], kept["note"]) == ("approve", 1500, NOTE)
    assert kept["calculation"]["payout"] == 1500
    assert "note" in kinds(no_waits)


def test_a_new_decision_within_the_limit_is_paid(no_waits, stub):
    held(no_waits, stub)
    send_back(no_waits)
    llm = stub(*approval(850.0), "Approved $850.00.")
    dispatcher.dispatch(create_run(no_waits), 1, llm)
    paid = claim(no_waits)
    assert (paid["status"], paid["decision"], paid["payout"], paid["paid"]) == (
        "decided",
        "approve",
        850.0,
        True,
    )


def test_a_new_decision_over_the_limit_waits_again_and_can_be_sent_back_again(
    no_waits, stub
):
    held(no_waits, stub)
    send_back(no_waits, "Look at the hotel receipts again.")
    dispatcher.dispatch(
        create_run(no_waits), 1, stub(*approval(1200.0), "Approved $1,200.00.")
    )
    again = claim(no_waits)
    assert (again["status"], again["payout"]) == ("awaiting_signoff", 1200.0)
    assert main.paused("CLM-1001", stub()) is True
    send_back(no_waits, "Now check the deductible.")
    assert [d["payout"] for d in claim(no_waits)["sent_back"]] == [1500, 1200]
    dispatcher.dispatch(create_run(no_waits), 1, stub(*approval(400.0), "Approved."))
    assert claim(no_waits)["paid"] is True


def test_the_model_has_its_full_allowance_of_calls_after_a_send_back(no_waits, stub):
    held(no_waits, stub)
    send_back(no_waits)
    calls = []

    def counted(messages):
        calls.append(len(messages))
        return ask(
            "record_decision", decision="decline", payout=0, reason="No.", section="9"
        )

    dispatcher.dispatch(create_run(no_waits), 1, stub(counted, "Declined."))
    state = main.build("CLM-1001", None, stub()).get_state(
        {"configurable": {"thread_id": claim(no_waits)["thread_id"]}}
    )
    assert state.values["model_calls"] == 2  # counted again from the send back


def test_a_sent_back_claim_is_taken_once(no_waits, stub):
    held(no_waits, stub)
    send_back(no_waits)
    assert main.take("CLM-1001", None) is None
    refused = main.take("CLM-1001", create_run(no_waits))
    assert refused == "CLM-1001: not taken. CLM-1001 is no longer sent_back"


def test_a_dispatch_leaves_alone_a_claim_a_resume_is_working(no_waits, stub):
    held(no_waits, stub)
    send_back(no_waits)
    main.take("CLM-1001", None)  # a resume has it, and the app has just heard
    run_id = create_run(no_waits)
    assert no_waits.post(f"/api/runs/{run_id}/work").json() == []
    no_waits.post(f"/api/runs/{run_id}/finish")
    quiet = (datetime.now(UTC) - timedelta(minutes=6)).isoformat()
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id == "CLM-1001")
            .values(resume_heard_at=quiet)
        )
    run_id = create_run(no_waits)
    assert no_waits.post(f"/api/runs/{run_id}/work").json() == ["CLM-1001"]
