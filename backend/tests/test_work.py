import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from backend import work
from backend.db import engine, rounds, runs, work_lock
from backend.main import app
from conftest import (
    API_KEY,
    DANA,
    MARCUS,
    open_a_round,
    record_decision,
    stop_everything,
)

BUSY = "A dispatch, evaluation or round is already running: "
EVALUATE = {"concurrency": 5, "set_name": "held_out", "tiny": True}
SIX_MINUTES_AGO = (datetime.now(UTC) - timedelta(minutes=6)).isoformat()


class Agent:
    """A stand-in for the agent on the laptop: it records each payload and gives
    the answer it's told, which may be an error raised."""

    def __init__(self, monkeypatch, answer=None):
        self.answer = answer or {"accepted": True}
        self.sent = []
        self.headers = []
        monkeypatch.setattr(httpx, "post", self.post)
        monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.test")

    def post(self, url, json, headers, timeout):
        self.sent.append(json)
        self.headers.append(headers)
        if isinstance(self.answer, Exception):
            raise self.answer
        request = httpx.Request("POST", url)
        status = self.answer.get("status", 200)
        body = {k: v for k, v in self.answer.items() if k != "status"}
        return httpx.Response(status, json=body, request=request)


def dispatch(client, n=3):
    return client.post("/api/dispatches", json={"concurrency": n}, headers=DANA)


def run(client, run_id):
    return client.get(f"/api/runs/{run_id}").json()


def a_round(client, round_id):
    return client.get(f"/api/improver/rounds/{round_id}").json()


def waiting_round(client):
    round_id = open_a_round(client)["round_id"]
    client.post(
        f"/api/improver/rounds/{round_id}/proposal",
        json={"kind": "recipe", "args": {"recipe": "# New"}},
    )
    return round_id


def review(client, round_id):
    body = {"decision": "approve", "reason": ""}
    return client.post(f"/api/rounds/{round_id}/review", json=body, headers=DANA)


def test_the_app_creates_a_dispatch_then_asks_the_agent_with_its_key(
    client, monkeypatch
):
    agent = Agent(monkeypatch)
    started = dispatch(client, 7)
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    assert started.json() == {"accepted": True, "run_id": run_id}
    assert agent.sent == [{"operation": "work_run", "run_id": run_id}]
    assert agent.headers == [{"Authorization": f"Bearer {API_KEY}"}]
    shown = run(client, run_id)
    assert (shown["kind"], shown["concurrency"], shown["status"]) == (
        "dispatch",
        7,
        "running",
    )
    assert dispatch(client, 0).status_code == 422


def test_the_app_creates_an_evaluation_with_its_copies(client, monkeypatch):
    Agent(monkeypatch)
    started = client.post("/api/evaluations", json=EVALUATE, headers=DANA)
    [evaluation] = client.get("/api/evaluations").json()
    assert evaluation["run_id"] == started.json()["run_id"]
    assert (evaluation["set_name"], evaluation["tiny"], evaluation["claims"]) == (
        "held_out",
        True,
        5,
    )
    wrong = EVALUATE | {"set_name": "queue"}
    assert client.post("/api/evaluations", json=wrong, headers=DANA).status_code == 422


def test_a_second_start_is_refused_with_a_409_that_names_the_work(client, monkeypatch):
    agent = Agent(monkeypatch)
    first = dispatch(client).json()["run_id"]
    for second in (
        dispatch(client),
        client.post("/api/evaluations", json=EVALUATE, headers=DANA),
        client.post("/api/rounds", headers=DANA),
    ):
        assert (second.status_code, second.json()["detail"]) == (
            409,
            f"{BUSY}dispatch {first}",
        )
    stop_everything()
    evaluation = client.post("/api/evaluations", json=EVALUATE, headers=DANA)
    refused = dispatch(client)
    assert refused.json()["detail"] == f"{BUSY}evaluation {evaluation.json()['run_id']}"
    stop_everything()
    round_id = client.post("/api/rounds", headers=DANA).json()["round_id"]
    assert dispatch(client).json()["detail"] == f"{BUSY}round {round_id}"
    assert agent.sent[-1] == {"operation": "work_round", "round_id": round_id}
    assert len(agent.sent) == 3  # one ask for each start that went through


def test_a_round_waiting_for_review_doesnt_block_a_dispatch(client, monkeypatch):
    agent = Agent(monkeypatch)
    round_id = waiting_round(client)
    run_id = dispatch(client).json()["run_id"]
    refused = review(client, round_id)  # the dispatch is going
    assert refused.json()["detail"] == f"{BUSY}dispatch {run_id}"
    assert a_round(client, round_id)["stage"] == "recipe_waiting"
    stop_everything()
    round_id = waiting_round(client)
    reviewed = review(client, round_id)
    assert reviewed.status_code == 202
    assert agent.sent[-1] == {
        "operation": "carry_round_on",
        "round_id": round_id,
        "proposal_id": 1,
    }
    shown = a_round(client, round_id)
    assert (shown["stage"], len(shown["reviews"])) == ("improver_working", 1)
    assert shown["reviews"][0]["handler_id"] == "HND-01"
    assert review(client, round_id).status_code == 409  # waiting no longer


def test_of_two_starts_at_the_same_moment_one_goes_through(client, monkeypatch):
    agent = Agent(monkeypatch)
    taken = []
    real = work.take_the_lock

    def take_the_lock(db):
        real(db)
        taken.append(db.execute(select(work_lock.c.taken_at)).scalar_one())
        time.sleep(0.2)  # long enough for the other start to arrive

    monkeypatch.setattr(work, "take_the_lock", take_the_lock)
    answers = []

    def start():
        with TestClient(app, headers=DANA) as other:
            answers.append(other.post("/api/dispatches", json={"concurrency": 2}))

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(a.status_code for a in answers) == [202, 409]
    assert len(taken) == 2
    assert len(agent.sent) == 1
    running = select(runs.c.run_id).where(runs.c.status == "running")
    with engine().connect() as db:
        assert len(db.execute(running).all()) == 1


def test_work_quiet_for_five_minutes_is_stopped_and_the_start_goes_ahead(
    client, monkeypatch
):
    Agent(monkeypatch)
    first = dispatch(client).json()["run_id"]
    with engine().begin() as db:
        db.execute(update(runs).values(started_at=SIX_MINUTES_AGO))
    client.post(f"/api/runs/{first}/heard")  # heard from just now: still going
    assert dispatch(client).status_code == 409
    with engine().begin() as db:
        db.execute(update(runs).values(heard_at=SIX_MINUTES_AGO))
    second = dispatch(client)
    assert second.status_code == 202
    stopped = run(client, first)
    assert (stopped["status"], stopped["stop_reason"]) == (
        "stopped",
        "The agent stopped answering",
    )
    assert stopped["finished_at"]


def test_a_quiet_round_is_stopped_with_its_evaluation(client, monkeypatch):
    Agent(monkeypatch)
    round_id = client.post("/api/rounds", headers=DANA).json()["round_id"]
    evaluation = client.post(
        "/api/runs",
        json={
            "kind": "evaluation",
            "concurrency": 5,
            "set_name": "held_out",
            "tiny": True,
            "version": None,
            "round_id": round_id,  # a round's own evaluation goes ahead
        },
    )
    assert evaluation.status_code == 200
    run_id = evaluation.json()["run_id"]
    client.post(f"/api/improver/rounds/{round_id}/heard")
    assert dispatch(client).json()["detail"] == f"{BUSY}round {round_id}"
    with engine().begin() as db:
        db.execute(
            update(rounds).values(started_at=SIX_MINUTES_AGO, heard_at=SIX_MINUTES_AGO)
        )
    assert dispatch(client).status_code == 202
    shown = a_round(client, round_id)
    assert (shown["status"], shown["stop_reason"]) == (
        "stopped",
        "The agent stopped answering",
    )
    assert run(client, run_id)["stop_reason"] == "The agent stopped answering"


def test_a_start_the_agent_didnt_take_is_undone(client, monkeypatch):
    agent = Agent(monkeypatch, httpx.ConnectError("away"))
    refused = dispatch(client)
    assert refused.status_code == 503
    stopped = client.get("/api/runs/current").json()
    assert stopped["status"] == "stopped"
    assert stopped["stop_reason"] == refused.json()["detail"]
    agent.answer = {"refused": "Run 1 isn't running"}
    round_start = client.post("/api/rounds", headers=DANA)
    assert (round_start.status_code, round_start.json()["detail"]) == (
        409,
        "Run 1 isn't running",
    )
    [shown] = client.get("/api/improvement").json()["rounds"]
    assert (shown["status"], shown["stop_reason"]) == ("stopped", "Run 1 isn't running")
    round_id = waiting_round(client)
    agent.answer = {"status": 500, "error": "failed"}
    assert review(client, round_id).status_code == 503
    again = a_round(client, round_id)
    assert (again["stage"], again["reviews"], again["status"]) == (
        "recipe_waiting",
        [],
        "open",
    )
    assert again["proposal"]["kind"] == "recipe"  # the proposal waits again


def test_a_timeout_leaves_the_work_going(client, monkeypatch):
    Agent(monkeypatch, httpx.ReadTimeout("slow"))
    started = dispatch(client)
    assert started.status_code == 504
    assert "Reload the page" in started.json()["detail"]
    assert client.get("/api/runs/current").json()["status"] == "running"
    stop_everything()
    round_id = waiting_round(client)
    assert review(client, round_id).status_code == 504
    assert a_round(client, round_id)["stage"] == "improver_working"


def test_a_failed_run_stops_only_itself(client, monkeypatch):
    Agent(monkeypatch)
    run_id = dispatch(client).json()["run_id"]
    round_id = waiting_round(client)
    failed = client.post(f"/api/runs/{run_id}/fail", json={"reason": "It broke"})
    assert (failed.json()["status"], failed.json()["stop_reason"]) == (
        "stopped",
        "It broke",
    )
    assert a_round(client, round_id)["status"] == "open"
    blank = client.post(f"/api/runs/{run_id}/fail", json={"reason": ""})
    assert blank.status_code == 422


def test_a_failed_round_stops_itself_and_its_evaluation(client, monkeypatch):
    Agent(monkeypatch)
    round_id = client.post("/api/rounds", headers=DANA).json()["round_id"]
    body = {
        "kind": "evaluation",
        "concurrency": 5,
        "set_name": "held_out",
        "tiny": True,
        "version": None,
        "round_id": round_id,
    }
    run_id = client.post("/api/runs", json=body).json()["run_id"]
    path = f"/api/improver/rounds/{round_id}"
    failed = client.post(f"{path}/fail", json={"reason": "It broke"}).json()
    assert (failed["status"], failed["stage"], failed["stop_reason"]) == (
        "stopped",
        "stopped",
        "It broke",
    )
    assert run(client, run_id)["stop_reason"] == "It broke"


def test_a_handler_who_stops_a_round_is_named(client, monkeypatch):
    Agent(monkeypatch)
    round_id = client.post("/api/rounds", headers=DANA).json()["round_id"]
    path = f"/api/rounds/{round_id}/stop"
    assert client.post(path, headers=MARCUS).status_code == 403
    stopped = client.post(path, headers=DANA).json()
    assert stopped["stop_reason"] == "Stopped by Dana Whitfield"


def test_a_resume_runs_beside_a_dispatch(client, monkeypatch):
    agent = Agent(monkeypatch)
    run_id = dispatch(client).json()["run_id"]
    client.post("/api/claims/CLM-1001/start", json={"run_id": run_id, "thread_id": "t"})
    record_decision(client, "CLM-1001", payout=1500.0)
    assert client.post("/api/claims/CLM-1001/signoff", headers=DANA).status_code == 200
    assert agent.sent[-1] == {"operation": "resume_claim", "claim_id": "CLM-1001"}
    assert run(client, run_id)["status"] == "running"


def test_the_agent_reads_a_run_by_id(client, monkeypatch):
    Agent(monkeypatch)
    run_id = dispatch(client).json()["run_id"]
    shown = run(client, run_id)
    assert (shown["run_id"], shown["tiny"], shown["heard_at"]) == (run_id, False, None)
    assert client.get("/api/runs/99").status_code == 404


@pytest.mark.parametrize("started", [SIX_MINUTES_AGO, None])
def test_heard_lately_counts_from_the_later_time(started):
    now = datetime.now(UTC).isoformat()
    assert work.heard_lately(started or now, None) is (started is None)
    assert work.heard_lately(SIX_MINUTES_AGO, now)
