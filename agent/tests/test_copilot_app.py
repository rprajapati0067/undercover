"""The Copilot as an AgentCore app, through Starlette's TestClient."""

import os
import subprocess
import sys
import threading
import time
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from starlette.testclient import TestClient

from agent.copilot import app as copilot_app
from conftest import DANA, StubModel, ask, create_run, record_decision

CONVERSATION = "conversation-00000000-0000-0000-0000-000000000000"
WORK = {
    "conversation_id": CONVERSATION,
    "turn_id": 1,
    "sign_in": "a-sign-in",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "low",
}


@pytest.fixture(autouse=True)
def fresh():
    """A process that hasn't got ready, with nothing running."""
    copilot_app.ready.clear()
    yield
    idle()
    copilot_app.ready.clear()


def idle(seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while copilot_app.app.get_async_task_info()["active_count"]:
        if time.monotonic() > deadline:
            pytest.fail("The Copilot's work never finished")
        time.sleep(0.01)


def invoke(copilot, payload):
    return copilot.post("/invocations", json=payload)  # never a key


def test_importing_the_copilot_opens_nothing_and_fetches_nothing():
    code = (
        "import agent.copilot.app as a, agent.checkpoint as c;"
        "assert not a.ready.is_set();"
        "assert c.pool.cache_info().currsize == 0;"
        "assert a.app.get_async_task_info()['active_count'] == 0"
    )
    env = {
        "PATH": "",
        "AGENTCORE_CREDENTIAL_OPENROUTER_API_KEY_NAME": "openrouter",
        "DATABASE_URL": "postgresql://nobody@127.0.0.1:9/none",
        "UNDERCOVER_COPILOT_MEMORY_ID": "undercover_copilot_memory-abc",
    }
    done = subprocess.run(  # noqa: S603 - this interpreter, with code of our own
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()


def test_the_health_check_answers_and_gets_ready():
    with TestClient(copilot_app.app) as copilot:
        answer = invoke(copilot, {"operation": "health"})
    assert (answer.status_code, answer.json()) == (200, {"healthy": True})
    assert copilot_app.ready.is_set()


def test_on_runtime_only_the_two_credentials_are_fetched_once(monkeypatch):
    fetched = []

    def fetch(provider):
        fetched.append(provider)
        return f"{provider}-value"

    for name, provider in (
        ("OPENROUTER_API_KEY", "openrouter"),
        ("DATABASE_URL", "database"),
        ("UNDERCOVER_API_KEY", "undercover"),
    ):
        monkeypatch.setenv(f"AGENTCORE_CREDENTIAL_{name}_NAME", provider)
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(copilot_app, "fetch", fetch)
    monkeypatch.setattr(copilot_app, "checkpointer", InMemorySaver)
    with TestClient(copilot_app.app) as copilot:
        first = invoke(copilot, {"operation": "health"})
        second = invoke(copilot, {"operation": "health"})
    assert first.json() == second.json() == {"healthy": True}
    assert sorted(fetched) == ["database", "openrouter"]  # once each, never the key
    assert os.environ["OPENROUTER_API_KEY"] == "openrouter-value"
    assert os.environ["UNDERCOVER_API_KEY"] == ""


@pytest.mark.parametrize(
    "payload",
    [
        {"operation": "turn"},
        WORK | {"operation": "turn"},  # no question
        WORK | {"operation": "turn", "question": "Hi", "extra": 1},
        WORK | {"operation": "turn", "question": "Hi", "conversation_id": "short"},
        WORK | {"operation": "turn", "question": "Hi", "turn_id": "one"},
        WORK | {"operation": "answer", "answer": "maybe"},
        WORK | {"operation": "turn", "question": "Hi", "sign_in": ""},
        {"operation": "start_dispatch"},
        "health",
    ],
)
def test_a_wrong_payload_gets_a_400(payload):
    with TestClient(copilot_app.app) as copilot:
        answer = invoke(copilot, payload)
    assert answer.status_code == 400
    assert "a-sign-in" not in answer.text
    assert not copilot_app.ready.is_set()


class Held:
    """A model that waits for the test to let it answer."""

    def __init__(self, *replies):
        self.go = threading.Event()
        self.replies = iter(replies)

    def reply(self, messages):
        self.go.wait(5)
        return next(self.replies)


def test_a_turn_and_an_answer_are_worked_as_async_tasks(copilot, monkeypatch):
    run_id = create_run(copilot.client)
    copilot.client.post(
        "/api/claims/CLM-1001/start", json={"run_id": run_id, "thread_id": "t"}
    )
    record_decision(copilot.client, "CLM-1001", "approve", 1500.0)
    copilot.client.post(f"/api/runs/{run_id}/finish")
    held = Held(ask("sign_off_claim", claim_id="CLM-1001"), "Signed off.")
    replies: Any = iter([held.reply, held.reply])
    stub = StubModel(messages=replies)
    monkeypatch.setattr(copilot_app, "model_for", lambda request: stub)
    copilot.client.post(
        "/api/copilot/conversations",
        json={"question": "Sign off CLM-1001"},
        headers=DANA,
    )
    turn = copilot.sent[-1]
    with TestClient(copilot_app.app) as runtime:
        assert runtime.get("/ping").json()["status"] == "Healthy"
        assert invoke(runtime, turn).json() == {"accepted": True}
        assert runtime.get("/ping").json()["status"] == "HealthyBusy"
        held.go.set()
        idle()
        assert runtime.get("/ping").json()["status"] == "Healthy"
        conversation = turn["conversation_id"]
        assert copilot.turns(conversation)[0]["status"] == "waiting"
        copilot.client.post(
            f"/api/copilot/conversations/{conversation}/confirmation",
            json={"answer": "sign_off"},
            headers=DANA,
        )
        answer = copilot.sent[-1]
        assert answer["operation"] == "answer"
        assert invoke(runtime, answer).json() == {"accepted": True}
        idle()
    [done] = copilot.turns(conversation)
    assert (done["status"], done["answer"]) == ("done", "Signed off.")
    assert copilot.client.get("/api/claims/CLM-1001").json()["paid"] is True


def test_a_copilot_that_cant_be_built_fails_the_turn(copilot, monkeypatch):
    def no_model(request):
        raise RuntimeError("OPENROUTER_API_KEY is missing")

    monkeypatch.setattr(copilot_app, "model_for", no_model)
    copilot.client.post(
        "/api/copilot/conversations",
        json={"question": "Hi"},
        headers=DANA,
    )
    turn = copilot.sent[-1]
    with TestClient(copilot_app.app) as runtime:
        assert invoke(runtime, turn).json() == {"accepted": True}
        idle()
    [failed] = copilot.turns(turn["conversation_id"])
    assert failed["status"] == "failed"
    assert "OPENROUTER_API_KEY is missing" in failed["error"]
