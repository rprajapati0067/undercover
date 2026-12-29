"""The Copilot's graph on a stub model, against the test app and the context layer:
the app sends a turn as it would to the Copilot, and the test works it."""

import itertools
import json
import logging

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select

from agent import backend_api
from agent.copilot import graph as copilot_graph
from agent.copilot.graph import (
    AT_THE_LIMIT,
    CANCELLED,
    NOT_RUN,
    answer_turn,
    build,
    work_turn,
)
from agent.copilot.tools import Context
from backend import agent_service
from backend.db import copilot_steps, copilot_turns, engine
from backend.main import app
from conftest import DANA, MARCUS, USAGE, StubModel, ask, create_run, record_decision

TOKEN = DANA["Authorization"].removeprefix("Bearer ")


class Recording(TestClient):
    """The test app, recording the headers of each request the Copilot makes."""

    headers_seen: list[dict[str, str]] = []

    def request(self, method, url, **kwargs):
        Recording.headers_seen.append(dict(kwargs.get("headers") or {}))
        return super().request(method, url, **kwargs)


class Copilot:
    """The Copilot as the app reaches it: each payload the app sends is worked by a
    graph built on the stub model given, on one saved state."""

    def __init__(self, client, monkeypatch):
        self.client, self.sent = client, []
        self.saver = InMemorySaver()
        monkeypatch.setattr(agent_service, "invoke", self.invoke)
        monkeypatch.setattr(backend_api, "backend", lambda: Recording(app))
        Recording.headers_seen = []

    def invoke(self, payload, target=agent_service.AGENT, session=None):
        self.sent.append(payload)
        return {"accepted": True}

    def work(self, model, payload=None):
        payload = payload or self.sent[-1]
        context = Context(sign_in=payload["sign_in"], turn_id=payload["turn_id"])
        graph = build(model, self.saver)  # freshly built for each payload
        if payload["operation"] == "turn":
            work_turn(graph, payload["conversation_id"], payload["question"], context)
        else:
            answer_turn(graph, payload["conversation_id"], payload["answer"], context)
        return payload

    def ask(self, model, question, conversation_id=None, who=DANA):
        if conversation_id is None:
            path = "/api/copilot/conversations"
        else:
            path = f"/api/copilot/conversations/{conversation_id}/messages"
        response = self.client.post(path, json={"question": question}, headers=who)
        assert response.status_code == 202, response.text
        return self.work(model)

    def answer(self, model, conversation_id, answer, who=DANA):
        path = f"/api/copilot/conversations/{conversation_id}/confirmation"
        response = self.client.post(path, json={"answer": answer}, headers=who)
        assert response.status_code == 202, response.text
        return self.work(model)

    def turns(self, conversation_id, who=DANA):
        path = f"/api/copilot/conversations/{conversation_id}"
        return self.client.get(path, headers=who).json()["turns"]


@pytest.fixture
def copilot(agent_backend, monkeypatch):
    return Copilot(agent_backend, monkeypatch)


def model(*replies):
    return StubModel(messages=iter(replies))


def held(client, claim_id="CLM-1001", payout=1500.0):
    """A claim the agent approved over the limit, waiting for a sign-off."""
    run_id = create_run(client)
    body = {"run_id": run_id, "thread_id": f"{claim_id}-thread"}
    client.post(f"/api/claims/{claim_id}/start", json=body)
    record_decision(client, claim_id, "approve", payout, reason="Covered in full.")


def last_tool_answer(messages):
    return next(m for m in reversed(messages) if isinstance(m, ToolMessage))


def test_a_lookup_turn_records_its_steps_and_ends_with_the_answer(copilot):
    stub = model(
        ask("get_claim", claim_id="CLM-1001"),
        ask("search_documents", query="baggage"),
        "CLM-1001 is waiting to be worked.",
    )
    payload = copilot.ask(stub, "Where is CLM-1001?")
    [turn] = copilot.turns(payload["conversation_id"])
    assert (turn["status"], turn["answer"]) == (
        "done",
        "CLM-1001 is waiting to be worked.",
    )
    assert (turn["model_calls"], turn["cost"]) == (3, pytest.approx(3 * USAGE["cost"]))
    claim, lookup = turn["steps"]
    assert (claim["tool"], claim["kind"], claim["main_input"], claim["state"]) == (
        "get_claim",
        "claims",
        "CLM-1001",
        "done",
    )
    assert claim["answer"].startswith('{"claim_id": "CLM-1001"')  # trimmed
    assert (lookup["kind"], lookup["state"]) == ("context", "done")
    assert lookup["source"]["files"]
    assert claim["seconds"] >= 0


def test_a_refusal_from_the_app_is_passed_on_and_recorded(copilot, client):
    held(client)

    def explains(messages):
        assert last_tool_answer(messages).text.startswith("Refused:")
        return "You can't send that back."

    stub = model(ask("send_back", claim_id="CLM-1001", note="Look again"), explains)
    payload = copilot.ask(stub, "Send CLM-1001 back", who=MARCUS)
    [turn] = copilot.turns(payload["conversation_id"], MARCUS)
    [step] = turn["steps"]
    assert (step["tool"], step["kind"], step["state"]) == (
        "send_back",
        "action",
        "refused",
    )
    assert turn["status"] == "done"
    assert client.get("/api/claims/CLM-1001").json()["status"] == "awaiting_signoff"


def test_a_turn_stops_at_25_model_calls(copilot):
    stub = StubModel(messages=itertools.repeat(ask("get_settings")))
    payload = copilot.ask(stub, "Keep looking")
    [turn] = copilot.turns(payload["conversation_id"])
    assert (turn["status"], turn["answer"], turn["model_calls"]) == (
        "done",
        AT_THE_LIMIT,
        25,
    )
    assert len(turn["steps"]) == 25


def test_a_handler_who_cant_sign_off_gets_the_refusal_and_no_card(copilot, client):
    held(client)

    def explains(messages):
        assert "can't sign off" in last_tool_answer(messages).text
        return "A senior handler must sign this off."

    stub = model(ask("sign_off_claim", claim_id="CLM-1001"), explains)
    payload = copilot.ask(stub, "Sign off CLM-1001", who=MARCUS)
    [turn] = copilot.turns(payload["conversation_id"], MARCUS)
    assert (turn["status"], turn["card"]) == ("done", None)
    [step] = turn["steps"]
    assert (step["tool"], step["state"]) == ("sign_off_claim", "refused")
    assert client.get("/api/claims/CLM-1001").json()["status"] == "awaiting_signoff"


def test_a_claim_not_waiting_for_a_sign_off_is_refused(copilot):
    def explains(messages):
        assert "isn't waiting for a sign-off" in last_tool_answer(messages).text
        return "It isn't waiting for you."

    stub = model(ask("sign_off_claim", claim_id="CLM-1001"), explains)
    payload = copilot.ask(stub, "Sign off CLM-1001")
    assert copilot.turns(payload["conversation_id"])[0]["status"] == "done"


def test_a_sign_off_pauses_and_a_fresh_copilot_signs_off_once(copilot, client):
    held(client)
    first = model(
        ask("get_claim", claim_id="CLM-1001"),
        ask("sign_off_claim", claim_id="CLM-1001"),
    )
    payload = copilot.ask(first, "Sign off CLM-1001")
    conversation_id = payload["conversation_id"]
    [turn] = copilot.turns(conversation_id)
    assert turn["status"] == "waiting"
    assert turn["card"] == {
        "claim_id": "CLM-1001",
        "customer": "Maya Patel",
        "amount": 1500.0,
        "reason": "Covered in full.",
    }
    assert client.get("/api/claims/CLM-1001").json()["paid"] is False

    def done(messages):
        assert last_tool_answer(messages).text.startswith("Signed off and paid")
        return "Signed off and paid $1,500.00."

    copilot.answer(model(done), conversation_id, "sign_off")  # only the last reply
    [turn] = copilot.turns(conversation_id)
    assert (turn["status"], turn["answer"]) == (
        "done",
        "Signed off and paid $1,500.00.",
    )
    assert [s["tool"] for s in turn["steps"]] == [
        "get_claim",
        "sign_off_claim",
        "sign_off_claim",
    ]
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["paid"], claim["signed_off_by"]) == (
        "decided",
        True,
        "HND-01",
    )


def test_a_cancel_pays_nothing_and_asks_what_instead(copilot, client):
    held(client)
    payload = copilot.ask(
        model(ask("sign_off_claim", claim_id="CLM-1001")), "Sign off CLM-1001"
    )

    def asks(messages):
        assert last_tool_answer(messages).text == CANCELLED
        return "I haven't signed it off. What would you like instead?"

    copilot.answer(model(asks), payload["conversation_id"], "cancel")
    [turn] = copilot.turns(payload["conversation_id"])
    assert turn["status"] == "done"
    assert len(turn["steps"]) == 1  # the check, and no sign-off
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["paid"]) == ("awaiting_signoff", False)


def test_a_sign_in_the_app_refuses_ends_the_turn_before_any_model_call(
    copilot, monkeypatch
):
    failed = []
    monkeypatch.setattr(copilot_graph, "fail", lambda *args: failed.append(args))
    copilot.client.post(
        "/api/copilot/conversations", json={"question": "Hi"}, headers=DANA
    )
    payload = copilot.sent[-1] | {"sign_in": "not-a-sign-in"}
    copilot.work(model(), payload)  # no replies: a model call would fail the turn
    assert failed == []
    [turn] = copilot.turns(payload["conversation_id"])
    assert (turn["status"], turn["steps"]) == ("working", [])


def test_the_sign_in_is_never_saved_or_logged_and_no_key_is_sent(copilot, caplog):
    caplog.set_level(logging.DEBUG)
    stub = model(ask("get_claim", claim_id="CLM-1001"), "Waiting.")
    payload = copilot.ask(stub, "Where is CLM-1001?")
    assert payload["sign_in"] == TOKEN
    assert TOKEN not in str(list(copilot.saver.list(None)))
    with engine().connect() as db:
        for table in (copilot_turns, copilot_steps):
            rows = [dict(r) for r in db.execute(select(table)).mappings()]
            assert TOKEN not in json.dumps(rows, default=str)
    assert TOKEN not in caplog.text
    assert Recording.headers_seen
    assert all("X-API-Key" not in h for h in Recording.headers_seen)
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in Recording.headers_seen)


def test_a_turn_that_raises_fails_with_its_reason_and_a_message_after_it_works(
    copilot, monkeypatch
):
    payload = copilot.ask(model(RuntimeError("the model broke")), "Hi")
    conversation_id = payload["conversation_id"]
    [turn] = copilot.turns(conversation_id)
    assert (turn["status"], turn["error"]) == (
        "failed",
        "The Copilot's work failed: RuntimeError: the model broke",
    )
    copilot.ask(model("Hello again."), "Hi again", conversation_id)
    assert copilot.turns(conversation_id)[1]["status"] == "done"


def test_a_call_left_unanswered_by_a_failed_turn_is_answered_before_the_next(
    copilot, monkeypatch
):
    real = copilot_graph.start_step
    monkeypatch.setattr(
        copilot_graph,
        "start_step",
        lambda *args: (_ for _ in ()).throw(RuntimeError("the app went away")),
    )
    payload = copilot.ask(model(ask("get_settings")), "Settings?")
    conversation_id = payload["conversation_id"]
    assert copilot.turns(conversation_id)[0]["status"] == "failed"
    monkeypatch.setattr(copilot_graph, "start_step", real)

    def reads_in_order(messages):
        assert isinstance(messages[-1], HumanMessage)
        assert messages[-1].content == "Try again"
        assert messages[-2].content == NOT_RUN
        return "Here they are."

    copilot.ask(model(reads_in_order), "Try again", conversation_id)
    assert copilot.turns(conversation_id)[1]["status"] == "done"


def test_an_answer_with_nothing_waiting_fails_the_turn(copilot):
    payload = copilot.ask(model("Hello."), "Hi")
    answer = payload | {"operation": "answer", "answer": "sign_off"}
    with engine().begin() as db:  # as if the app saw a card
        db.execute(copilot_turns.update().values(status="working"))
    copilot.work(model(), answer)
    turn = copilot.turns(payload["conversation_id"])[0]
    assert turn["status"] == "failed"
    assert "Nothing in this conversation waits for an answer" in turn["error"]
