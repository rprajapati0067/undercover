import threading
import time

import pytest
from langchain_core.exceptions import ModelRateLimitError
from langchain_core.runnables import RunnableConfig
from sqlalchemy import update

from agent import checkpoint, dispatcher, main
from backend.db import claims, engine
from conftest import DANA, ask, create_run


@pytest.fixture
def no_waits(agent_backend, monkeypatch):
    monkeypatch.setattr(dispatcher, "RETRY_DELAY", 0)
    return agent_backend


def queue_order(client):
    return [c["claim_id"] for c in client.get("/api/claims").json()]


def only(client, count):
    """Leave the first count claims of the queue waiting and decide the rest."""
    kept = queue_order(client)[:count]
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id.not_in(kept))
            .values(status="decided")
        )
    return kept


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def decline():
    return ask(
        "record_decision", decision="decline", payout=0, reason="No.", section="9"
    )


def declined():
    return [ask("get_claim"), decline(), "Declined."]


def rate_limited(times):
    """Rate-limit errors from the model, a new one each time as from a provider."""
    return [ModelRateLimitError("429 Too Many Requests") for _ in range(times)]


def test_never_more_than_n_claims_at_once(no_waits, monkeypatch):
    lock = threading.Lock()
    running, most = [0], [0]

    def stand_in(claim_id, run_id, llm):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.02)
        with lock:
            running[0] -= 1
        return f"{claim_id}: done"

    monkeypatch.setattr(main, "work_claim", stand_in)
    monkeypatch.setattr(
        dispatcher,
        "call",
        lambda method, path: (
            no_waits.post(path).json()
            if method == "POST"
            else {"go": True}  # each claim may start, without a database round trip
            if path.endswith("/next")
            else {"status": "decided"}
        ),
    )
    for n in (1, 3, 25):
        most[0] = 0
        lines = dispatcher.dispatch(create_run(no_waits, concurrency=n), n)
        assert len(lines) == 26
        assert most[0] == n


def test_a_rate_limited_claim_carries_on_as_the_same_attempt(no_waits, stub):
    [claim_id] = only(no_waits, 1)
    llm = stub(ask("get_claim"), *rate_limited(3), decline(), "Declined.")
    run_id = create_run(no_waits)
    assert dispatcher.dispatch(run_id, 1, llm) == [f"{claim_id}: decline"]
    worked = claim(no_waits, claim_id)
    assert (worked["status"], worked["decision"], worked["attempts"]) == (
        "decided",
        "decline",
        0,
    )
    texts = [s["text"] for s in no_waits.get(f"/api/claims/{claim_id}/steps").json()]
    assert sum(t.startswith("get_claim") for t in texts) == 1
    assert sum(t.startswith("record_decision") for t in texts) == 1
    run = no_waits.get("/api/runs/current").json()
    assert run["status"] == "finished"
    assert [c["claim_id"] for c in run["claims"]] == [claim_id]


def test_a_claim_still_rate_limited_stays_in_progress_for_the_next_dispatch(
    no_waits, stub
):
    first, second = only(no_waits, 2)
    tries = 3 * dispatcher.RETRY_ATTEMPTS
    llm = stub(ask("get_claim"), *rate_limited(tries), *declined())
    lines = dispatcher.dispatch(create_run(no_waits), 1, llm)
    assert lines[0].startswith(f"{first}: Still in progress after 4 tries")
    assert lines[1] == f"{second}: decline"
    held = claim(no_waits, first)
    assert (held["status"], held["attempts"]) == ("in_progress", 0)
    thread_id = held["thread_id"]
    steps = no_waits.get(f"/api/claims/{first}/steps").json()
    assert steps[-1]["kind"] == "error"
    assert no_waits.get("/api/runs/current").json()["status"] == "finished"

    next_run = create_run(no_waits)
    lines = dispatcher.dispatch(next_run, 3, stub(decline(), "Declined."))
    assert lines == [f"{first}: decline"]
    carried = claim(no_waits, first)
    assert (carried["status"], carried["attempts"], carried["thread_id"]) == (
        "decided",
        0,
        thread_id,
    )


def test_a_failed_claim_is_tried_once_more_in_the_same_dispatch(no_waits, stub):
    [claim_id] = only(no_waits, 1)
    down = [RuntimeError("provider down")] * 3
    lines = dispatcher.dispatch(create_run(no_waits), 1, stub(*down, *declined()))
    assert lines == [f"{claim_id}: decline"]
    assert claim(no_waits, claim_id)["attempts"] == 1


def test_a_claim_that_fails_twice_is_left_for_a_handler(no_waits, stub):
    first, second = only(no_waits, 2)
    down = [RuntimeError("provider down")] * 6
    lines = dispatcher.dispatch(create_run(no_waits), 1, stub(*down, *declined()))
    assert lines[0].endswith("Left for a handler.")
    assert lines[1] == f"{second}: decline"
    assert claim(no_waits, first)["status"] == "handler"
    run = no_waits.get("/api/runs/current").json()
    assert run["status"] == "finished"
    assert run["summary"]["handler"] == [first]


def test_a_dispatch_skips_a_claim_the_service_is_resuming(no_waits, stub, monkeypatch):
    first, second = only(no_waits, 2)
    monkeypatch.setattr(dispatcher, "resuming", {first})
    lines = dispatcher.dispatch(create_run(no_waits), 3, stub(*declined()))
    assert lines == [f"{second}: decline"]
    assert claim(no_waits, first)["status"] == "waiting"


def test_a_claim_held_in_a_dispatch_is_paid_after_its_sign_off(no_waits, stub):
    [claim_id] = only(no_waits, 1)
    approve = ask(
        "record_decision", decision="approve", payout=1500, reason="Yes.", section="6"
    )
    lines = dispatcher.dispatch(create_run(no_waits), 3, stub(approve, "Approved."))
    assert lines == [
        f"{claim_id}: approve, payout $1,500.00, waiting for a handler's sign-off"
    ]
    run = no_waits.get("/api/runs/current").json()
    assert run["summary"]["awaiting_signoff"] == [
        {"claim_id": claim_id, "payout": 1500}
    ]
    no_waits.post(f"/api/claims/{claim_id}/signoff", headers=DANA)
    line = main.carry_on(claim_id, None, stub())
    assert line == f"{claim_id}: approve, payout $1,500.00, paid"


def test_the_graph():
    mermaid = dispatcher.dispatcher().get_graph().draw_mermaid()
    assert "list_claims" in mermaid
    assert "work_claim" in mermaid


def test_an_evaluation_works_its_copies_and_leaves_the_queue_alone(no_waits, stub):
    queue = no_waits.get("/api/claims").json()
    run_id = create_run(
        no_waits, kind="evaluation", set_name="evaluation", tiny=True, concurrency=1
    )
    approve = ask(
        "record_decision", decision="approve", payout=1500, reason="Yes.", section="6"
    )
    llm = stub(approve, "Approved.", *[r for _ in range(4) for r in declined()])
    lines = dispatcher.dispatch(run_id, 1, llm)
    assert len(lines) == 5
    scored = no_waits.get(f"/api/evaluations/{run_id}").json()
    assert scored["status"] == "finished"
    held = scored["claims"][0]
    assert (held["decision"], held["status"]) == ("approve", "awaiting_signoff")
    copy = claim(no_waits, held["claim_id"])
    config = RunnableConfig(configurable={"thread_id": copy["thread_id"]})
    assert checkpoint.checkpointer().get_tuple(config) is None
    signoff = no_waits.post(f"/api/claims/{held['claim_id']}/signoff", headers=DANA)
    assert signoff.status_code == 409
    assert [c["decision"] for c in scored["claims"][1:]] == ["decline"] * 4
    assert all(c["cost"] > 0 for c in scored["claims"])
    assert no_waits.get("/api/claims").json() == queue
