import io
import json

import httpx
import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    ReadTimeoutError,
    ResponseStreamingError,
)
from fastapi import HTTPException

from backend import agent_service
from conftest import API_KEY, DANA

ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/undercover_agent-x"
DISPATCH = {"operation": "start_dispatch", "concurrency": 7}


class Body:
    def __init__(self, text=b"", error=None):
        self.text, self.error = text, error

    def read(self):
        if self.error:
            raise self.error
        return self.text


class Runtime:
    """A stand-in for boto3's bedrock-agentcore client, answering as it's told."""

    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def invoke_agent_runtime(self, **call):
        self.calls.append(call)
        if self.error:
            raise self.error
        return {"response": self.answer}


def on_runtime(monkeypatch, runtime):
    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", ARN)
    monkeypatch.setattr(agent_service, "runtime_client", lambda: runtime)
    return runtime


def answered(monkeypatch, answer):
    """Stand in for the laptop's agent, recording each post."""
    sent = []

    def post(url, json, headers, timeout):
        sent.append((url, json, headers, timeout))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://agent.test")
    return sent


def reply(status, body):
    request = httpx.Request("POST", "http://agent.test/invocations")
    if isinstance(body, bytes):
        return httpx.Response(status, content=body, request=request)
    return httpx.Response(status, json=body, request=request)


def detail(call):
    with pytest.raises(HTTPException) as raised:
        call()
    return raised.value.status_code, raised.value.detail


def test_a_dispatch_is_posted_to_the_agent_with_its_key(client, monkeypatch):
    sent = answered(monkeypatch, reply(200, {"accepted": True}))
    answer = client.post("/api/dispatches", json={"concurrency": 7}, headers=DANA)
    assert (answer.status_code, answer.json()) == (202, {"accepted": True})
    url, payload, headers, timeout = sent[0]
    assert (url, payload, timeout) == ("http://agent.test/invocations", DISPATCH, 10)
    assert headers == {"Authorization": f"Bearer {API_KEY}"}
    assert client.get("/api/runs/current").json() is None  # the app wrote nothing


def test_an_evaluation_is_posted_with_its_set(client, monkeypatch):
    sent = answered(monkeypatch, reply(200, {"accepted": True}))
    body = {"concurrency": 25, "set_name": "evaluation", "tiny": False}
    assert client.post("/api/evaluations", json=body, headers=DANA).status_code == 202
    assert sent[0][1] == {"operation": "start_evaluation"} | body
    wrong = body | {"set_name": "queue"}
    assert client.post("/api/evaluations", json=wrong, headers=DANA).status_code == 422


def test_the_agents_refusal_is_a_409(client, monkeypatch):
    answered(monkeypatch, reply(200, {"refused": "A dispatch is already running"}))
    answer = client.post("/api/dispatches", json={"concurrency": 3}, headers=DANA)
    assert answer.status_code == 409
    assert answer.json()["detail"] == "A dispatch is already running"


def test_the_start_says_when_the_agent_is_not_running(client):
    answer = client.post("/api/dispatches", json={"concurrency": 3}, headers=DANA)
    assert answer.status_code == 503
    assert answer.json()["detail"] == (
        "The agent didn't take the work: the agent isn't running"
    )
    assert (
        client.post("/api/dispatches", json={"concurrency": 0}, headers=DANA)
    ).status_code == 422


@pytest.mark.parametrize(
    ("answer", "status", "says"),
    [
        (reply(401, {"error": "wrong key"}), 503, "it answered 401"),
        (reply(500, {"error": "failed"}), 503, "it answered 500"),
        (httpx.ConnectTimeout("slow"), 503, "isn't running"),
        (httpx.ReadTimeout("slow"), 504, "ReadTimeout"),
        (httpx.RemoteProtocolError("cut"), 504, "RemoteProtocolError"),
        (reply(200, b'{"accep'), 504, "cut off"),
    ],
)
def test_on_the_laptop_a_failure_is_not_taken_or_maybe_taken(
    monkeypatch, answer, status, says
):
    answered(monkeypatch, answer)
    code, text = detail(lambda: agent_service.invoke(DISPATCH))
    assert code == status
    assert says in text
    if status == 504:
        assert text.endswith("Reload the page to see whether it went through")


def test_on_runtime_each_call_is_a_new_session_in_the_apps_region(monkeypatch):
    runtime = on_runtime(monkeypatch, Runtime(Body(b'{"accepted": true}')))
    assert agent_service.invoke(DISPATCH) == {"accepted": True}
    assert agent_service.invoke(DISPATCH) == {"accepted": True}
    first, second = runtime.calls
    assert first["agentRuntimeArn"] == ARN
    assert json.loads(first["payload"]) == DISPATCH
    assert len(first["runtimeSessionId"]) >= 33
    assert first["runtimeSessionId"] != second["runtimeSessionId"]


def test_on_runtime_a_refusal_is_a_409(monkeypatch):
    on_runtime(monkeypatch, Runtime(Body(b'{"refused": "busy"}')))
    assert detail(lambda: agent_service.invoke(DISPATCH)) == (409, "busy")


@pytest.mark.parametrize(
    ("runtime", "status", "says"),
    [
        (Runtime(error=EndpointConnectionError(endpoint_url="x")), 503, "reached"),
        (
            Runtime(
                error=ClientError(
                    {"Error": {"Code": "ValidationException", "Message": "bad arn"}},
                    "InvokeAgentRuntime",
                )
            ),
            503,
            "bad arn",
        ),
        (Runtime(error=ReadTimeoutError(endpoint_url="x")), 504, "ReadTimeoutError"),
        (Runtime(Body(error=ResponseStreamingError(error="cut"))), 504, "cut off"),
        (Runtime(Body(b"not json")), 504, "cut off"),
    ],
)
def test_on_runtime_a_failure_is_not_taken_or_maybe_taken(
    monkeypatch, runtime, status, says
):
    on_runtime(monkeypatch, runtime)
    code, text = detail(lambda: agent_service.invoke(DISPATCH))
    assert code == status
    assert says in text


def test_the_runtime_client_tries_once_with_its_timeouts(monkeypatch):
    made = {}

    def client(service, config):
        made.update(service=service, config=config)
        return io.BytesIO()

    monkeypatch.setattr(agent_service.boto3, "client", client)
    agent_service.runtime_client()
    config = made["config"]
    assert made["service"] == "bedrock-agentcore"
    assert (config.connect_timeout, config.read_timeout) == (5, 20)
    assert config.retries["max_attempts"] == 1


def test_a_resume_that_fails_leaves_the_answer_standing(monkeypatch, caplog):
    answered(monkeypatch, httpx.ConnectError("away"))
    agent_service.resume("CLM-1001")
    assert "The agent didn't resume CLM-1001" in caplog.text


def test_the_agents_address(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_AGENT")
    assert agent_service.agent_url() == "http://127.0.0.1:8080"
