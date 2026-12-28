import subprocess
import sys
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from starlette.testclient import TestClient

from agent import backend_api, entrypoint, heartbeat, main
from conftest import API_KEY, DANA, approval, create_run, idle
from conftest import BEARER as KEY

REFUSED = {"refused": "A dispatch, evaluation or round is already running"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """A process that hasn't got ready, with nothing running."""
    entrypoint.ready.clear()
    yield
    idle()
    entrypoint.ready.clear()


def invoke(agent, payload, headers=KEY):
    return agent.post("/invocations", json=payload, headers=headers)


def held(client, claim_id, stub, sign_off=True):
    run_id = create_run(client)
    body = {"run_id": run_id, "thread_id": f"{claim_id}-t"}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    main.run(claim_id, f"{claim_id}-t", None, stub(*approval(1500.0), "Approved."))
    if sign_off:
        client.post(f"/api/claims/{claim_id}/signoff", headers=DANA)


def send_back(client, claim_id, note="Check what the airline paid."):
    sent = client.post(
        f"/api/claims/{claim_id}/sendback", json={"note": note}, headers=DANA
    )
    assert sent.status_code == 200, sent.text


def claim(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()


def test_importing_the_agent_opens_nothing_and_fetches_nothing():
    code = (
        "import agent.entrypoint as e, agent.checkpoint as c;"
        "assert not e.ready.is_set();"
        "assert c.pool.cache_info().currsize == 0;"
        "assert e.app.get_async_task_info()['active_count'] == 0"
    )
    env = {
        "PATH": "",
        "AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME": "openrouter",
        "DATABASE_URL": "postgresql://nobody@127.0.0.1:9/none",
        "UNDERCOVER_BACKEND": "http://127.0.0.1:9",
    }
    done = subprocess.run(  # noqa: S603 - this interpreter, with code of our own
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()


def test_the_health_check_needs_no_key_and_gets_ready(agent_backend):
    run_id = create_run(agent_backend)
    with TestClient(entrypoint.app) as agent:
        answer = invoke(agent, {"operation": "health"}, headers={})
    assert (answer.status_code, answer.json()) == (200, {"healthy": True})
    assert entrypoint.ready.is_set()
    run = agent_backend.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "running"  # getting ready stops nothing


def test_off_runtime_a_request_needs_the_agents_key(agent_backend):
    payload = {"operation": "work_run", "run_id": 1}
    with TestClient(entrypoint.app) as agent:
        missing = invoke(agent, payload, headers={})
        wrong = invoke(agent, payload, headers={"Authorization": "Bearer wrong"})
    assert missing.status_code == wrong.status_code == 401
    assert missing.json() == {"error": "The agent's key is missing or wrong"}
    assert not entrypoint.ready.is_set()


def test_on_runtime_the_credentials_are_fetched_once_and_no_key_is_asked(
    agent_backend, monkeypatch
):
    fetched = []

    def fetch(provider):
        fetched.append(provider)
        return f"{provider}-value"

    monkeypatch.setenv("AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME", "openrouter")
    monkeypatch.setenv("AGENTCORE_CREDENTIAL_UNDERCOVER_API_KEY_NAME", "undercover")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setattr(entrypoint, "fetch", fetch)
    monkeypatch.setattr(entrypoint, "dispatch", lambda run_id, n: [])
    run_id = create_run(agent_backend)
    with TestClient(entrypoint.app) as agent:
        first = invoke(agent, {"operation": "health"}, headers={})
        started = invoke(agent, {"operation": "work_run", "run_id": run_id}, headers={})
        idle()
    assert first.json() == {"healthy": True}
    assert started.json() == {"accepted": True}
    assert sorted(fetched) == ["openrouter", "undercover"]  # once each
    assert entrypoint.os.environ["OPENROUTER_API_KEY"] == "openrouter-value"
    assert entrypoint.os.environ["UNDERCOVER_API_KEY"] == "undercover-value"


def test_getting_ready_that_fails_answers_the_error_and_tries_again(
    agent_backend, monkeypatch
):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with TestClient(entrypoint.app) as agent:
        failed = invoke(agent, {"operation": "health"}, headers={})
        assert failed.status_code == 500
        assert "UNDERCOVER_API_KEY is missing" in failed.json()["error"]
        monkeypatch.setenv("UNDERCOVER_API_KEY", API_KEY)
        again = invoke(agent, {"operation": "health"}, headers={})
    assert again.json() == {"healthy": True}


@pytest.mark.parametrize(
    "payload",
    [
        {"operation": "work_run"},
        {"operation": "work_run", "run_id": "one"},
        {"operation": "carry_round_on", "round_id": 1},
        {"operation": "resume_claim", "claim_id": "CLM-1001", "extra": 1},
        {"operation": "start_dispatch", "concurrency": 5},
        {"run_id": 5},
        ["work_run"],
    ],
)
def test_a_payload_thats_wrong_gets_a_400_saying_why(agent_backend, payload):
    with TestClient(entrypoint.app) as agent:
        answer = invoke(agent, payload)
    assert answer.status_code == 400
    assert answer.json()["error"]


def test_the_agent_works_the_run_it_is_given_and_tells_the_app(
    agent_backend, monkeypatch
):
    worked = []
    told = []
    monkeypatch.setattr(entrypoint, "heartbeat", lambda path: heard(told, path))

    def stand_in(run_id, n):
        worked.append((run_id, n))
        agent_backend.post(f"/api/runs/{run_id}/finish")
        return [f"run {run_id} worked"]

    monkeypatch.setattr(entrypoint, "dispatch", stand_in)
    run_id = create_run(agent_backend, concurrency=5)
    payload = {"operation": "work_run", "run_id": run_id}
    with TestClient(entrypoint.app) as agent:
        assert invoke(agent, payload).json() == {"accepted": True}
        idle()
        finished = invoke(agent, payload)
        missing = invoke(agent, {"operation": "work_run", "run_id": 99})
    assert worked == [(run_id, 5)]
    assert told == [f"/api/runs/{run_id}/heard"]
    assert finished.json() == {"refused": f"Run {run_id} isn't running"}
    assert "No run 99" in missing.json()["refused"]


def test_a_run_whose_work_fails_stops_only_itself(agent_backend, monkeypatch):
    def fails(run_id, n):
        raise RuntimeError("the dispatcher broke")

    monkeypatch.setattr(entrypoint, "dispatch", fails)
    run_id = create_run(agent_backend)
    with TestClient(entrypoint.app) as agent:
        invoke(agent, {"operation": "work_run", "run_id": run_id})
        idle()
    run = agent_backend.get(f"/api/runs/{run_id}").json()
    assert (run["status"], run["stop_reason"]) == (
        "stopped",
        "The agent's work failed: RuntimeError: the dispatcher broke",
    )


def test_ping_is_busy_while_work_goes_and_healthy_once_it_ends(
    agent_backend, monkeypatch
):
    go_on = threading.Event()

    def stand_in(run_id, n):
        go_on.wait(5)
        if n == 2:
            raise RuntimeError("the work failed")
        return []

    monkeypatch.setattr(entrypoint, "dispatch", stand_in)
    with TestClient(entrypoint.app) as agent:
        assert agent.get("/ping").json()["status"] == "Healthy"
        for n in (1, 2):  # work that finishes, then work that fails
            run_id = create_run(agent_backend, concurrency=n)
            invoke(agent, {"operation": "work_run", "run_id": run_id})
            assert agent.get("/ping").json()["status"] == "HealthyBusy"
            go_on.set()
            idle()
            assert agent.get("/ping").json()["status"] == "Healthy"
            go_on.clear()


def test_a_signed_off_claim_is_picked_back_up(agent_backend, stub, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    held(agent_backend, "CLM-1003", stub)
    signed = claim(agent_backend, "CLM-1003")
    assert (signed["status"], signed["paid"]) == ("decided", True)
    with TestClient(entrypoint.app) as agent:
        answer = invoke(agent, {"operation": "resume_claim", "claim_id": "CLM-1003"})
        assert answer.json() == {"accepted": True}
        idle()
    texts = [s["text"] for s in agent_backend.get("/api/claims/CLM-1003/steps").json()]
    assert any(t.startswith("Signed off by HND-01") for t in texts)
    assert not main.paused("CLM-1003")  # the agent carried the thread on


def test_a_claim_that_isnt_paused_isnt_resumed(agent_backend, stub, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    payload = {"operation": "resume_claim", "claim_id": "CLM-1003"}
    with TestClient(entrypoint.app) as agent:
        waiting = invoke(agent, payload)  # never worked
        held(agent_backend, "CLM-1003", stub)
        invoke(agent, payload)
        idle()
        finished = invoke(agent, payload)  # already resumed
    expected = {"refused": "CLM-1003 isn't paused for a handler's answer"}
    assert waiting.json() == finished.json() == expected


def test_a_resume_takes_a_sent_back_claim_and_tells_the_app_it_works(
    agent_backend, stub, monkeypatch
):
    held(agent_backend, "CLM-1004", stub, sign_off=False)
    send_back(agent_backend, "CLM-1004")
    heard = []

    def carry_on(claim_id, run_id, current):
        heard.append(claim(agent_backend, claim_id))
        return f"{claim_id}: done"

    monkeypatch.setattr(entrypoint, "carry_on", carry_on)
    entrypoint.resume("CLM-1004")
    [taken] = heard
    assert taken["status"] == "in_progress"
    entrypoint.resume("CLM-1004")  # taken already: only the first caller takes it
    assert len(heard) == 2  # an in-progress claim is carried on, not taken again


def test_a_resume_that_cant_take_the_claim_stops(agent_backend, monkeypatch):
    monkeypatch.setattr(
        entrypoint, "call", lambda method, path: {"status": "sent_back"}
    )
    monkeypatch.setattr(entrypoint, "take", lambda claim_id, run_id: "not taken")
    assert entrypoint.resume("CLM-1004") == "not taken"


@contextmanager
def heard(told, path):
    told.append(path)
    yield


def test_the_heartbeat_tells_the_app_while_the_work_goes_on(monkeypatch):
    told = []
    monkeypatch.setattr(heartbeat, "call", lambda method, path: told.append(path))
    with heartbeat.heartbeat("/api/claims/CLM-1004/heard", every=0.01):
        time.sleep(0.1)
    count = len(told)
    time.sleep(0.05)
    assert count >= 3
    assert len(told) == count  # stops once the work has ended
    assert set(told) == {"/api/claims/CLM-1004/heard"}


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
