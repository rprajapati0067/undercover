import json

from sqlalchemy import select

from backend.db import documents, engine, records
from backend.seed import DATA
from conftest import RUN


def start(client, claim_id, run_id):
    body = {"run_id": run_id, "thread_id": f"{claim_id}-thread"}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def finish(client, run_id):
    return client.post(f"/api/runs/{run_id}/finish")


def decline(client, claim_id):
    client.post(
        f"/api/claims/{claim_id}/decision",
        json={"decision": "decline", "payout": 0, "reason": "-", "section": "-"},
    )


def test_seeding_reads_the_plans_and_documents_from_the_context_layer(client):
    with engine().connect() as db:
        rows = {r.document: r for r in db.execute(select(documents))}
        plans = json.loads(
            db.execute(
                select(records.c.data).where(records.c.kind == "plans")
            ).scalar_one()
        )
    assert {name: r.version for name, r in rows.items()} == {
        "wording": "2026.1",
        "manual": "2026.2",
    }
    assert json.loads(rows["manual"].source)["owner"] == "Head of claims operations"
    assert rows["manual"].text.startswith("# UnderCover Claims Handling Manual")
    assert "reviewed:" not in rows["wording"].text
    assert plans == json.loads((DATA / "plans.json").read_text(encoding="utf-8"))


def test_the_app_no_longer_serves_the_documents(client):
    assert client.get("/api/documents/manual/sections/9").status_code == 404
    assert client.get("/api/documents/search?query=watch").status_code == 404


def test_create_run(client):
    assert client.get("/api/runs/current").json() is None
    run = client.post("/api/runs", json=RUN | {"concurrency": 5}).json()
    assert (run["kind"], run["concurrency"], run["status"]) == (
        "dispatch",
        5,
        "running",
    )
    assert (run["version"], run["model"], run["reasoning_effort"]) == (
        1,
        "openai/gpt-6-luna",
        "low",
    )
    assert run["claims"] == []
    assert client.post("/api/runs", json=RUN | {"concurrency": 26}).status_code == 422


def test_only_one_run_at_a_time(client, new_run):
    run_id = new_run()
    second = client.post("/api/runs", json=RUN)
    assert second.status_code == 409
    finish(client, run_id)
    assert client.post("/api/runs", json=RUN).status_code == 200


def test_stop_runs(client, new_run):
    new_run()
    client.post("/api/runs/stop")
    assert client.get("/api/runs/current").json()["status"] == "stopped"


def test_a_run_takes_claims_in_progress_then_waiting_oldest_first(client, new_run):
    order = [c["claim_id"] for c in client.get("/api/claims").json()]
    submitted = [
        client.get(f"/api/claims/{c}").json()["claim"]["submitted_on"] for c in order
    ]
    assert submitted == sorted(submitted)
    first = new_run()
    start(client, order[5], first)
    decline(client, order[0])
    client.post("/api/runs/stop")
    run_id = new_run()
    taken = client.post(f"/api/runs/{run_id}/work").json()
    assert taken[0] == order[5]
    assert taken[1:] == [c for c in order if c != order[5]]
    shown = client.get("/api/runs/current").json()["claims"]
    assert [c["claim_id"] for c in shown] == taken
    assert client.post(f"/api/runs/{run_id}/work").json() == taken
    assert len(client.get("/api/runs/current").json()["claims"]) == 26


def test_a_stopped_run_takes_no_claims(client, new_run):
    run_id = new_run()
    client.post("/api/runs/stop")
    assert client.post(f"/api/runs/{run_id}/work").status_code == 409
    assert client.post("/api/runs/99/work").status_code == 404


def decide(client, claim_id, decision, payout=0):
    body = {"decision": decision, "payout": payout, "reason": "-", "section": "-"}
    client.post(f"/api/claims/{claim_id}/decision", json=body)


def spend(client, claim_id, run_id, cost, seconds):
    body = {
        "run_id": run_id,
        "input_tokens": 10,
        "output_tokens": 1,
        "cost": cost,
        "seconds": seconds,
    }
    client.post(f"/api/claims/{claim_id}/usage", json=body)


def test_the_summary_is_built_from_the_records(client, new_run):
    run_id = new_run()
    claim_ids = client.post(f"/api/runs/{run_id}/work").json()
    paid, held, declined, referred, handler, working = claim_ids[:6]
    for claim_id in claim_ids[:6]:
        start(client, claim_id, run_id)
    decide(client, paid, "approve", 420)
    client.post(f"/api/claims/{paid}/pay", json={"amount": 420})
    decide(client, held, "approve", 1500)
    decide(client, declined, "decline")
    decide(client, referred, "refer")
    for _ in range(2):
        client.post(f"/api/claims/{handler}/fail", json={"error": "down"})
        start(client, handler, run_id)
    spend(client, paid, run_id, 0.25, 30)
    spend(client, paid, run_id, 0.5, 0)
    spend(client, held, run_id, 0.25, 10)
    spend(client, held, None, 1.0, 99)
    run = finish(client, run_id).json()
    assert run["status"] == "finished"
    assert run["finished_at"]
    assert run["summary"] == {
        "approved": 2,
        "declined": 1,
        "referred": 1,
        "awaiting_signoff": [{"claim_id": held, "payout": 1500}],
        "handler": [handler],
        "in_progress": [working, *claim_ids[6:]],
    }
    assert run["cost"] == 1.0
    assert run["work_seconds"] == 40
    assert 0 <= run["seconds"] < 60
    first = run["claims"][0]
    assert (first["claim_id"], first["paid"], first["cost"], first["seconds"]) == (
        paid,
        True,
        0.75,
        30,
    )
