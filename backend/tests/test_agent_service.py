import httpx

from backend import agent_service
from conftest import DANA


def answer(status, body):
    request = httpx.Request("POST", "http://agent.test")
    return httpx.Response(status, json=body, request=request)


def test_a_dispatch_is_passed_to_the_agent_with_n(client, monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append((url, json))
        return answer(202, {"status": "accepted"})

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.test")
    response = client.post("/api/dispatches", json={"concurrency": 7}, headers=DANA)
    assert (response.status_code, response.json()) == (202, {"status": "accepted"})
    assert sent == [("http://agent.test/api/dispatches", {"concurrency": 7})]
    assert client.get("/api/runs/current").json() is None  # the backend wrote nothing


def test_the_agent_refuses_while_a_run_is_going(client, monkeypatch):
    busy = answer(409, {"detail": "A dispatch or evaluation is already running"})
    monkeypatch.setattr(httpx, "post", lambda url, json, timeout: busy)
    response = client.post("/api/dispatches", json={"concurrency": 3}, headers=DANA)
    assert response.status_code == 409
    assert response.json()["detail"] == "A dispatch or evaluation is already running"


def test_the_start_says_when_the_agent_is_not_running(client):
    response = client.post("/api/dispatches", json={"concurrency": 3}, headers=DANA)
    assert response.status_code == 503
    assert response.json()["detail"] == "The agent's service is not running"
    assert (
        client.post(
            "/api/dispatches", json={"concurrency": 0}, headers=DANA
        ).status_code
        == 422
    )


def test_the_agents_url(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_AGENT")
    assert agent_service.agent_url() == "http://127.0.0.1:8002"


def test_an_evaluation_is_passed_to_the_agent_with_its_set(client, monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append((url, json))
        return answer(202, {"status": "accepted"})

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.test")
    body = {"concurrency": 25, "set_name": "evaluation", "tiny": False}
    assert client.post("/api/evaluations", json=body, headers=DANA).status_code == 202
    assert sent == [("http://agent.test/api/evaluations", body)]
    wrong = body | {"set_name": "queue"}
    assert client.post("/api/evaluations", json=wrong, headers=DANA).status_code == 422


def test_an_evaluation_says_when_the_agent_is_not_running(client):
    body = {"concurrency": 5, "set_name": "held_out", "tiny": True}
    response = client.post("/api/evaluations", json=body, headers=DANA)
    assert response.status_code == 503
