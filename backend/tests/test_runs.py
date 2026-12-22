def start(client, claim_id, run_id):
    body = {"run_id": run_id, "thread_id": f"{claim_id}-thread"}
    return client.post(f"/api/claims/{claim_id}/start", json=body)


def finish(client, run_id):
    return client.post(f"/api/runs/{run_id}/finish", json={"summary": "Done."})


def decline(client, claim_id):
    client.post(
        f"/api/claims/{claim_id}/decision",
        json={"decision": "decline", "payout": 0, "reason": "-", "section": "-"},
    )


def test_list_sections(client):
    manual = client.get("/api/documents/manual/sections").json()
    wording = client.get("/api/documents/wording/sections").json()
    assert len(manual) == 14
    assert len(wording) == 12
    assert manual[8] == {"number": "9", "title": "Repeat claims"}


def test_read_section(client):
    section = client.get("/api/documents/manual/sections/9").json()
    assert section["title"] == "Repeat claims"
    assert "## " not in section["text"]
    assert "Meals without receipts" not in section["text"]
    assert client.get("/api/documents/manual/sections/99").status_code == 404
    assert client.get("/api/documents/other/sections/1").status_code == 422


def test_get_instructions(client):
    instructions = client.get("/api/instructions").json()
    assert set(instructions) == {"queue", "claim"}


def test_start_run_leaves_claims_in_progress_alone(client, new_run):
    start(client, "CLM-1001", new_run())
    run = client.post("/api/runs", json={"cap": 5}).json()
    assert run["cap"] == 5
    assert run["status"] == "running"
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["attempts"]) == ("in_progress", 0)


def test_cap(client, new_run):
    run_id = new_run(2)
    start(client, "CLM-1001", run_id)
    start(client, "CLM-1002", run_id)
    response = start(client, "CLM-1003", run_id)
    assert response.status_code == 409
    assert "cap" in response.json()["detail"]
    client.post("/api/claims/CLM-1001/fail", json={"error": "timeout"})
    assert start(client, "CLM-1001", run_id).status_code == 200


def test_todos(client, new_run):
    assert client.get("/api/runs/current").json() is None
    run_id = new_run()
    items = [
        {"claim_id": "CLM-1001", "title": "Work CLM-1001", "status": "done"},
        {"claim_id": "CLM-1002", "title": "Work CLM-1002", "status": "in_progress"},
    ]
    client.put(f"/api/runs/{run_id}/todos", json={"items": items})
    items[1]["status"] = "handler"
    client.put(f"/api/runs/{run_id}/todos", json={"items": items})
    run = client.get("/api/runs/current").json()
    assert run["todos"] == items
    assert client.put("/api/runs/99/todos", json={"items": []}).status_code == 404


def test_finish_names_missed_claims(client, new_run):
    run_id = new_run(1)
    response = finish(client, run_id)
    assert response.status_code == 409
    assert "CLM-1001" in response.json()["detail"]
    start(client, "CLM-1001", run_id)
    decline(client, "CLM-1001")
    run = finish(client, run_id).json()
    assert run["status"] == "finished"
    assert run["summary"] == "Done."


def test_finish_names_a_claim_back_in_the_queue(client, new_run):
    run_id = new_run(1)
    start(client, "CLM-1001", run_id)
    client.post("/api/claims/CLM-1001/fail", json={"error": "timeout"})
    response = finish(client, run_id)
    assert response.status_code == 409
    assert response.json()["detail"].endswith("CLM-1001")
