from sqlalchemy import insert, update

from backend.db import configurations, current, engine
from backend.diff import diff
from conftest import DANA, KEY_ONLY, MARCUS, create_run


def add_version(
    version=2, instructions="Decide the claim carefully.", make_current=True
):
    with engine().begin() as db:
        db.execute(
            insert(configurations).values(
                version=version,
                instructions=instructions,
                model="deepseek/deepseek-v4.1-flash",
                reasoning_effort="low",
                reason="Clearer rules",
                proposed_by="improver",
                approved_by="HND-01",
            )
        )
        if make_current:
            db.execute(update(current).values(version=version))


def decide(client, claim_id, run_id, payout):
    client.post(
        f"/api/claims/{claim_id}/start", json={"run_id": run_id, "thread_id": "t"}
    )
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={"decision": "approve", "payout": payout, "reason": "Ok.", "section": "3"},
    ).json()


def test_seeding_makes_version_1(client):
    listing = client.get("/api/configurations").json()
    assert listing["current"] == 1
    [first] = listing["versions"]
    assert (first["model"], first["reasoning_effort"]) == ("openai/gpt-6-luna", "low")
    assert first["proposed_by"] == "seed"
    assert {line["kind"] for line in first["diff"]} == {"added"}


def test_each_version_shows_what_it_changed(client):
    add_version()
    newest, oldest = client.get("/api/configurations").json()["versions"]
    assert (newest["version"], oldest["version"]) == (2, 1)
    assert newest["model_before"] == "openai/gpt-6-luna"
    assert {"kind": "added", "text": "Decide the claim carefully."} in newest["diff"]
    assert any(line["kind"] == "removed" for line in newest["diff"])


def test_the_diff_marks_each_line():
    assert diff("a\nb", "a\nc") == [
        {"kind": "same", "text": "a"},
        {"kind": "removed", "text": "b"},
        {"kind": "added", "text": "c"},
    ]


def test_a_dispatch_and_an_evaluation_record_their_version(client):
    assert client.post("/api/runs/stop").status_code == 200
    first = client.post(
        "/api/runs",
        json={
            "kind": "dispatch",
            "concurrency": 3,
            "set_name": None,
            "tiny": False,
            "version": None,
            "round_id": None,
        },
    ).json()
    assert first["version"] == 1
    add_version()
    evaluation = create_run(client, kind="evaluation", set_name="evaluation", tiny=True)
    run = client.get(f"/api/evaluations/{evaluation}").json()
    assert (run["version"], run["model"]) == (2, "deepseek/deepseek-v4.1-flash")
    tested = create_run(client, version=1)
    claim = client.post(f"/api/runs/{tested}/work").json()[0]
    client.post(f"/api/claims/{claim}/start", json={"run_id": tested, "thread_id": "t"})
    config = client.get(f"/api/claims/{claim}/configuration").json()
    assert config["version"] == 1


def test_a_claim_is_worked_with_its_runs_version_or_the_current(client):
    add_version()
    config = client.get("/api/claims/CLM-1001/configuration").json()
    assert config == {
        "version": 2,
        "instructions": "Decide the claim carefully.",
        "model": "deepseek/deepseek-v4.1-flash",
        "reasoning_effort": "low",
    }
    assert client.get("/api/claims/CLM-0000/configuration").status_code == 404


def test_a_new_approval_limit_applies_to_the_next_decision(client):
    run_id = create_run(client)
    held = decide(client, "CLM-1001", run_id, 1500)
    assert held["status"] == "awaiting_signoff"
    limit = client.get("/api/settings").json() | {"approval_limit": 2000}
    assert client.put("/api/settings", json=limit, headers=DANA).status_code == 200
    assert decide(client, "CLM-1002", run_id, 1500)["status"] == "in_progress"
    assert client.get("/api/claims/CLM-1001").json()["status"] == "awaiting_signoff"
    payment = client.post("/api/claims/CLM-1001/pay", json={"amount": 1500})
    assert payment.status_code == 409


def test_only_a_senior_handler_changes_the_settings(client):
    settings = client.get("/api/settings").json()
    assert settings["approval_limit"] == 1000
    assert settings["spending_limit"] == 0.5
    assert settings["claim_agents"] == 25
    assert settings["objectives"] == {"accuracy": 0.6, "grade": 1.0}
    assert settings["changed_by"] == "seed"
    changed = settings | {"claim_agents": 5}
    assert (
        client.put("/api/settings", json=changed, headers=KEY_ONLY).status_code == 401
    )
    assert client.put("/api/settings", json=changed, headers=MARCUS).status_code == 403
    assert client.get("/api/settings").json()["claim_agents"] == 25
    saved = client.put("/api/settings", json=changed, headers=DANA).json()
    assert (saved["claim_agents"], saved["changed_by"]) == (5, "HND-01")
    assert saved["changed_at"]
    wrong = changed | {"claim_agents": 26}
    assert client.put("/api/settings", json=wrong, headers=DANA).status_code == 422


def test_the_models_allowed(client):
    models = client.get("/api/settings").json()["models_allowed"]
    assert [m["model"] for m in models] == [
        "openai/gpt-6-luna",
        "google/gemini-3.5-flash-lite",
        "deepseek/deepseek-v4.1-flash",
    ]
    assert (models[0]["input_price"], models[0]["output_price"]) == (0.1, 0.5)


def test_model_name_is_the_one_model_allowed(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    models = client.get("/api/settings").json()["models_allowed"]
    assert models == [
        {
            "model": "openrouter/free",
            "reasoning_efforts": ["default"],
            "input_price": 0.0,
            "output_price": 0.0,
        }
    ]
    config = client.get("/api/claims/CLM-1001/configuration").json()
    assert (config["model"], config["reasoning_effort"]) == (
        "openrouter/free",
        "default",
    )
    run_id = create_run(client, kind="evaluation", set_name="evaluation", tiny=True)
    run = client.get(f"/api/evaluations/{run_id}").json()
    assert (run["model"], run["reasoning_effort"]) == ("openrouter/free", "default")
