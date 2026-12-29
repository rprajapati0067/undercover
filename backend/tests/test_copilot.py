import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from botocore.exceptions import ClientError
from sqlalchemy import select, update

from backend import agent_service
from backend.db import (
    claims,
    copilot_conversations,
    copilot_steps,
    copilot_turns,
    engine,
)
from conftest import API_KEY, DANA, MARCUS

TOKEN = DANA["Authorization"].removeprefix("Bearer ")
LONG_AGO = (datetime.now(UTC) - timedelta(minutes=21)).isoformat()
ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/copilot-x"
CARD = {
    "claim_id": "CLM-1003",
    "customer": "Maya Patel",
    "amount": 1500.0,
    "reason": "-",
}


class Copilot:
    """A stand-in for the Copilot on the laptop: it records each payload and its
    headers, and gives the answer it's told, which may be an error raised."""

    def __init__(self, monkeypatch, answer=None):
        self.answer = answer or {"accepted": True}
        self.sent = []
        monkeypatch.setattr(httpx, "post", self.post)
        monkeypatch.setenv("UNDERCOVER_COPILOT", "http://copilot.test")

    def post(self, url, json, headers, timeout):
        self.sent.append({"url": url, "json": json, "headers": headers})
        if isinstance(self.answer, Exception):
            raise self.answer
        status = self.answer.get("status", 200)
        body = {k: v for k, v in self.answer.items() if k != "status"}
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


def start(client, question="What needs me?", who=DANA):
    return client.post(
        "/api/copilot/conversations", json={"question": question}, headers=who
    )


def conversation(client, conversation_id, who=DANA):
    return client.get(f"/api/copilot/conversations/{conversation_id}", headers=who)


def message(client, conversation_id, question="And then?", who=DANA):
    return client.post(
        f"/api/copilot/conversations/{conversation_id}/messages",
        json={"question": question},
        headers=who,
    )


def confirm(client, conversation_id, answer="sign_off", who=DANA):
    return client.post(
        f"/api/copilot/conversations/{conversation_id}/confirmation",
        json={"answer": answer},
        headers=who,
    )


def end(client, turn_id, who=DANA):
    body = {"answer": "Done.", "model_calls": 2, "cost": 0.01}
    return client.post(f"/api/copilot/turns/{turn_id}/end", json=body, headers=who)


def pause(client, turn_id, who=DANA):
    body = {"card": CARD}
    return client.post(f"/api/copilot/turns/{turn_id}/pause", json=body, headers=who)


def test_a_conversation_is_started_sent_to_the_copilot_and_read(client, monkeypatch):
    copilot = Copilot(monkeypatch)
    started = start(client)
    assert started.status_code == 202
    conversation_id, turn_id = (
        started.json()["conversation_id"],
        started.json()["turn_id"],
    )
    assert len(conversation_id) == 49
    [sent] = copilot.sent
    assert sent["url"] == "http://copilot.test/invocations"
    assert sent["headers"] == {}  # never the agent's key
    assert API_KEY not in json.dumps(sent["json"])
    assert sent["json"] == {
        "operation": "turn",
        "turn_id": turn_id,
        "question": "What needs me?",
        "sign_in": TOKEN,
        "conversation_id": conversation_id,
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
    }
    shown = conversation(client, conversation_id).json()
    assert shown["title"] == "What needs me?"
    [turn] = shown["turns"]
    assert (turn["status"], turn["question"], turn["steps"]) == (
        "working",
        "What needs me?",
        [],
    )
    [listed] = client.get("/api/copilot/conversations", headers=DANA).json()
    assert listed["conversation_id"] == conversation_id


def test_the_app_names_the_one_model_when_set(client, monkeypatch):
    copilot = Copilot(monkeypatch)
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    start(client)
    assert (
        copilot.sent[0]["json"]["model"],
        copilot.sent[0]["json"]["reasoning_effort"],
    ) == (
        "openrouter/free",
        "default",
    )


def test_a_conversation_is_its_handlers_alone(client, monkeypatch):
    Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = conversation(client, conversation_id).json()["turns"][0]["turn_id"]
    assert conversation(client, conversation_id, MARCUS).status_code == 404
    assert message(client, conversation_id, who=MARCUS).status_code == 404
    assert confirm(client, conversation_id, who=MARCUS).status_code == 404
    assert client.get("/api/copilot/conversations", headers=MARCUS).json() == []
    step = {"tool": "list_claims", "kind": "claims", "main_input": "", "asked": "{}"}
    path = f"/api/copilot/turns/{turn_id}"
    assert client.post(f"{path}/steps", json=step, headers=MARCUS).status_code == 404
    assert end(client, turn_id, MARCUS).status_code == 404
    assert pause(client, turn_id, MARCUS).status_code == 404
    failed = client.post(f"{path}/fail", json={"reason": "x"}, headers=MARCUS)
    assert failed.status_code == 404
    step_id = client.post(f"{path}/steps", json=step, headers=DANA).json()["step_id"]
    finish = {"state": "done", "answer": "[]", "source": None, "seconds": 0.2}
    finished = client.post(
        f"/api/copilot/steps/{step_id}/finish", json=finish, headers=MARCUS
    )
    assert finished.status_code == 404


def test_one_turn_at_a_time(client, monkeypatch):
    Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = conversation(client, conversation_id).json()["turns"][0]["turn_id"]
    busy = message(client, conversation_id)
    assert (busy.status_code, busy.json()["detail"]) == (
        409,
        "The Copilot is still working on your last message",
    )
    assert confirm(client, conversation_id).status_code == 409  # nothing waits
    pause(client, turn_id)
    waiting = message(client, conversation_id)
    assert (waiting.status_code, waiting.json()["detail"]) == (
        409,
        "Answer the confirmation first",
    )
    shown = conversation(client, conversation_id).json()["turns"][0]
    assert (shown["status"], shown["card"]) == ("waiting", CARD)
    assert confirm(client, conversation_id).status_code == 202
    end(client, turn_id)
    assert message(client, conversation_id).status_code == 202
    assert len(conversation(client, conversation_id).json()["turns"]) == 2


def test_an_answer_is_sent_with_the_sign_in(client, monkeypatch):
    copilot = Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = copilot.sent[0]["json"]["turn_id"]
    pause(client, turn_id)
    confirm(client, conversation_id, "cancel")
    assert copilot.sent[-1]["json"] | {"model": "-"} == {
        "operation": "answer",
        "turn_id": turn_id,
        "answer": "cancel",
        "sign_in": TOKEN,
        "conversation_id": conversation_id,
        "model": "-",
        "reasoning_effort": "low",
    }
    turn = conversation(client, conversation_id).json()["turns"][0]
    assert (turn["status"], turn["confirmed"]) == ("working", "cancel")


def test_a_turn_working_for_20_minutes_is_stopped_but_a_waiting_one_never(
    client, monkeypatch
):
    Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    with engine().begin() as db:
        db.execute(update(copilot_turns).values(started_at=LONG_AGO))
    assert conversation(client, conversation_id).json()["turns"][0]["status"] == (
        "stopped"
    )
    assert message(client, conversation_id).status_code == 202  # carries on
    second = conversation(client, conversation_id).json()["turns"][1]["turn_id"]
    pause(client, second)
    with engine().begin() as db:
        db.execute(update(copilot_turns).values(started_at=LONG_AGO))
    assert conversation(client, conversation_id).json()["turns"][1]["status"] == (
        "waiting"
    )
    confirm(client, conversation_id)
    with engine().begin() as db:  # answered just now: working, not stopped
        db.execute(update(copilot_turns).values(started_at=LONG_AGO))
    assert conversation(client, conversation_id).json()["turns"][1]["status"] == (
        "working"
    )


def test_a_failed_turn_ends_with_its_reason_and_a_message_after_it_works(
    client, monkeypatch
):
    Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = conversation(client, conversation_id).json()["turns"][0]["turn_id"]
    path = f"/api/copilot/turns/{turn_id}/fail"
    assert (
        client.post(path, json={"reason": "It broke"}, headers=DANA).status_code == 200
    )
    turn = conversation(client, conversation_id).json()["turns"][0]
    assert (turn["status"], turn["error"]) == ("failed", "It broke")
    assert end(client, turn_id).status_code == 409  # over already
    assert message(client, conversation_id).status_code == 202


def test_steps_are_kept_with_their_turn(client, monkeypatch):
    Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = conversation(client, conversation_id).json()["turns"][0]["turn_id"]
    step = {
        "tool": "lookup_term",
        "kind": "context",
        "main_input": "baggage",
        "asked": '{"term": "baggage"}',
    }
    step_id = client.post(
        f"/api/copilot/turns/{turn_id}/steps", json=step, headers=DANA
    ).json()["step_id"]
    source = {"files": [{"file": "glossary.md", "owner": "Claims"}]}
    finish = {"state": "done", "answer": "x" * 3000, "source": source, "seconds": 0.4}
    client.post(f"/api/copilot/steps/{step_id}/finish", json=finish, headers=DANA)
    [shown] = conversation(client, conversation_id).json()["turns"][0]["steps"]
    assert (shown["tool"], shown["kind"], shown["state"], shown["seconds"]) == (
        "lookup_term",
        "context",
        "done",
        0.4,
    )
    assert len(shown["answer"]) == 2000
    assert shown["source"] == source
    assert client.post("/api/copilot/steps/99/finish", json=finish).status_code == 404


def test_a_turn_the_copilot_didnt_take_fails_and_a_timeout_leaves_it_working(
    client, monkeypatch
):
    copilot = Copilot(monkeypatch, httpx.ConnectError("away"))
    refused = start(client)
    assert refused.status_code == 503
    assert refused.json()["detail"] == (
        "The Copilot didn't take the work: the Copilot isn't running"
    )
    [listed] = client.get("/api/copilot/conversations", headers=DANA).json()
    turn = conversation(client, listed["conversation_id"]).json()["turns"][0]
    assert (turn["status"], turn["error"]) == ("failed", refused.json()["detail"])
    copilot.answer = httpx.ReadTimeout("slow")
    assert message(client, listed["conversation_id"]).status_code == 504
    turn = conversation(client, listed["conversation_id"]).json()["turns"][1]
    assert turn["status"] == "working"


def test_an_answer_the_copilot_didnt_take_waits_again(client, monkeypatch):
    copilot = Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    pause(client, copilot.sent[0]["json"]["turn_id"])
    copilot.answer = {"refused": "Not now"}
    assert confirm(client, conversation_id).status_code == 409
    turn = conversation(client, conversation_id).json()["turns"][0]
    assert (turn["status"], turn["confirmed"], turn["card"]) == ("waiting", None, CARD)


def test_on_runtime_the_conversation_is_the_session_and_a_conflict_is_retried(
    client, monkeypatch
):
    calls = []
    conflict = ClientError(
        {"Error": {"Code": "ConflictException", "Message": "starting"}},
        "InvokeAgentRuntime",
    )

    class Body:
        def read(self):
            return b'{"accepted": true}'

    class Runtime:
        def invoke_agent_runtime(self, **call):
            calls.append(call)
            if len(calls) < 3:
                raise conflict
            return {"response": Body()}

    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", ARN)
    monkeypatch.setattr(agent_service, "runtime_client", Runtime)
    monkeypatch.setattr(agent_service, "CONFLICT_WAIT", 0)
    started = start(client)
    assert started.status_code == 202
    assert len(calls) == 3
    assert {c["runtimeSessionId"] for c in calls} == {started.json()["conversation_id"]}
    assert {c["agentRuntimeArn"] for c in calls} == {ARN}


def test_a_conflict_that_lasts_is_not_taken(monkeypatch):
    conflict = ClientError(
        {"Error": {"Code": "ConflictException", "Message": "starting"}},
        "InvokeAgentRuntime",
    )

    class Runtime:
        calls = 0

        def invoke_agent_runtime(self, **call):
            Runtime.calls += 1
            raise conflict

    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", ARN)
    monkeypatch.setattr(agent_service, "runtime_client", Runtime)
    monkeypatch.setattr(agent_service, "CONFLICT_WAIT", 0)
    with pytest.raises(agent_service.HTTPException) as raised:
        agent_service.invoke({}, agent_service.COPILOT, "conversation-x")
    assert raised.value.status_code == 503
    assert Runtime.calls == 4


def test_no_row_holds_the_sign_in(client, monkeypatch):
    copilot = Copilot(monkeypatch)
    conversation_id = start(client).json()["conversation_id"]
    turn_id = copilot.sent[0]["json"]["turn_id"]
    pause(client, turn_id)
    confirm(client, conversation_id)
    end(client, turn_id)
    with engine().connect() as db:
        for table in (copilot_conversations, copilot_turns, copilot_steps):
            rows = [dict(r) for r in db.execute(select(table)).mappings()]
            assert TOKEN not in json.dumps(rows, default=str)


def test_customers_are_found_by_name_and_read_by_id(client):
    [found] = client.get("/api/customers", params={"name": "maya"}).json()
    assert (found["customer_id"], found["name"]) == ("CUS-3001", "Maya Patel")
    assert client.get("/api/customers", params={"name": " "}).json() == []
    assert client.get("/api/customers").status_code == 422
    customer = client.get("/api/customers/CUS-3001").json()
    assert customer["customer"]["name"] == "Maya Patel"
    assert [p["policy_id"] for p in customer["policies"]] == ["POL-2001"]
    assert customer["customer"]["previous_claims"]
    assert {c["claim_id"] for c in customer["claims_in_queue"]} >= {"CLM-1001"}
    assert client.get("/api/customers/CUS-0000").status_code == 404


def test_a_handler_reads_a_policy_and_a_run(client, new_run):
    no_key = {"X-API-Key": ""}
    policy = client.get("/api/policies/POL-2001", headers=no_key | DANA)
    assert policy.json()["policy"]["customer_id"] == "CUS-3001"
    run_id = new_run()
    run = client.get(f"/api/runs/{run_id}", headers=no_key | DANA)
    assert run.json()["status"] == "running"


def paid(claim_id, payout, limit, signed_off_by):
    with engine().begin() as db:
        db.execute(
            update(claims)
            .where(claims.c.claim_id == claim_id)
            .values(
                status="decided",
                decision="approve",
                payout=payout,
                approval_limit=limit,
                paid=True,
                signed_off_by=signed_off_by,
            )
        )


def test_the_payouts_over_the_limit_are_counted_with_their_sign_offs(client):
    path = "/api/payouts/over-limit"
    assert client.get(path).json() == {
        "approval_limit": 1000.0,
        "paid_over_limit": 0,
        "signed_off": 0,
    }
    paid("CLM-1001", 400.0, 1000.0, None)  # under the limit: not counted
    paid("CLM-1002", 1500.0, 1000.0, "HND-01")
    assert client.get(path).json()["paid_over_limit"] == 1
    assert client.get(path).json()["signed_off"] == 1
    paid("CLM-1003", 1200.0, 1000.0, None)
    counted = client.get(path).json()
    assert (counted["paid_over_limit"], counted["signed_off"]) == (2, 1)
