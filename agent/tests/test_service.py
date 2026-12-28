import httpx
import pytest
from fastapi.testclient import TestClient

from agent import backend_api, dispatcher, main, service
from conftest import DANA, approval, create_run


def held(client, claim_id, stub):
    run_id = create_run(client)
    body = {"run_id": run_id, "thread_id": f"{claim_id}-t"}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    main.run(claim_id, f"{claim_id}-t", None, stub(*approval(1500.0), "Approved."))
    client.post(f"/api/claims/{claim_id}/signoff", headers=DANA)


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def test_the_service_picks_a_signed_off_claim_back_up(agent_backend, stub, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    held(agent_backend, "CLM-1003", stub)
    signed = claim(agent_backend, "CLM-1003")
    assert (signed["status"], signed["paid"]) == ("decided", True)
    with TestClient(service.app) as agent:
        assert agent.get("/api/health").json() == {"status": "ok"}
        response = agent.post("/api/claims/CLM-1003/resume")
    assert (response.status_code, response.json()) == (202, {"status": "accepted"})
    texts = [s["text"] for s in agent_backend.get("/api/claims/CLM-1003/steps").json()]
    assert any(t.startswith("Signed off by HND-01") for t in texts)
    assert not any(t.startswith("Paid") for t in texts)


def test_the_service_refuses_to_resume_a_claim_that_isnt_paused(
    agent_backend, stub, monkeypatch
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    with TestClient(service.app) as agent:
        waiting = agent.post("/api/claims/CLM-1003/resume")  # never worked
        held(agent_backend, "CLM-1003", stub)
        agent.post("/api/claims/CLM-1003/resume")
        finished = agent.post("/api/claims/CLM-1003/resume")  # already resumed
    assert waiting.status_code == finished.status_code == 409
    assert waiting.json()["detail"] == "CLM-1003 isn't paused for a handler's answer"


def test_a_claim_is_marked_as_resuming_while_the_service_carries_it_on(monkeypatch):
    seen = []

    def carry_on(claim_id, run_id, current):
        seen.append(set(dispatcher.resuming))
        return f"{claim_id}: done"

    monkeypatch.setattr(service, "carry_on", carry_on)
    service.carry_on_traced("CLM-1003")
    assert seen == [{"CLM-1003"}]
    assert dispatcher.resuming == set()


def test_a_dispatch_is_started_with_n_and_the_model(agent_backend, monkeypatch):
    worked = []

    def stand_in(run_id, n):
        worked.append((run_id, n))
        agent_backend.post(f"/api/runs/{run_id}/finish")
        return [f"run {run_id} worked"]

    monkeypatch.setattr(service, "dispatch", stand_in)
    with TestClient(service.app) as agent:
        response = agent.post("/api/dispatches", json={"concurrency": 5})
        assert (response.status_code, response.json()) == (202, {"status": "accepted"})
        assert (
            agent.post("/api/dispatches", json={"concurrency": 26}).status_code == 422
        )
    run = agent_backend.get("/api/runs/current").json()
    assert worked == [(run["run_id"], 5)]
    assert (run["kind"], run["concurrency"], run["status"]) == (
        "dispatch",
        5,
        "finished",
    )
    assert (run["model"], run["reasoning_effort"]) == ("openai/gpt-6-luna", "low")
    assert not service.busy.locked()


def test_a_second_start_is_refused_while_a_run_is_going(agent_backend):
    with TestClient(service.app) as agent:
        service.busy.acquire()
        try:
            response = agent.post("/api/dispatches", json={"concurrency": 3})
        finally:
            service.busy.release()
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "A dispatch, evaluation or round is already running"
    )


def test_starting_the_service_marks_a_run_left_running_as_stopped(agent_backend):
    create_run(agent_backend)
    with TestClient(service.app):
        pass
    assert agent_backend.get("/api/runs/current").json()["status"] == "stopped"


def test_the_service_waits_for_the_backend_to_start(monkeypatch):
    answers = [httpx.ConnectError("not yet"), httpx.ConnectError("not yet"), {}]

    def call(method, path):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(service, "call", call)
    monkeypatch.setattr(service.time, "sleep", lambda seconds: None)
    service.stop_runs()
    assert answers == []


def test_an_evaluation_is_started_with_its_set(agent_backend, monkeypatch):
    monkeypatch.setattr(service, "dispatch", lambda run_id, n: [])
    body = {"concurrency": 5, "set_name": "held_out", "tiny": True}
    with TestClient(service.app) as agent:
        assert agent.post("/api/evaluations", json=body).status_code == 202
    [evaluation] = agent_backend.get("/api/evaluations").json()
    assert (evaluation["set_name"], evaluation["tiny"], evaluation["claims"]) == (
        "held_out",
        True,
        5,
    )
    assert evaluation["concurrency"] == 5


def test_the_service_wont_start_without_the_api_key(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with (
        pytest.raises(RuntimeError, match="UNDERCOVER_API_KEY is missing"),
        TestClient(service.app),
    ):
        pass


def test_the_key_is_read_as_each_request_is_sent(monkeypatch):
    sent = []

    def answer(request):
        sent.append(request.headers.get("X-API-Key"))
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(
        backend_api,
        "backend",
        lambda: httpx.Client(transport=transport, base_url="http://test"),
    )
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    backend_api.call("GET", "/api/settings")
    monkeypatch.setenv("UNDERCOVER_API_KEY", "loaded-after-start")  # as .env is, later
    backend_api.call("GET", "/api/settings")
    assert sent == ["", "loaded-after-start"]
