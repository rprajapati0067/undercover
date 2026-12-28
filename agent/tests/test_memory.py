import logging
from datetime import UTC, datetime
from typing import cast

import pytest
from botocore.exceptions import EndpointConnectionError
from langchain_core.messages import AIMessage
from langgraph.store.base import BaseStore, SearchItem

from agent import direct, main, memory, tools
from conftest import DANA, StubModel, approval, ask, create_run, screening

CUSTOMER = "CUS-3001"
OFFLINE = EndpointConnectionError(endpoint_url="https://bedrock-agentcore.example")


class StandinStore:
    """A stand-in for AgentCore Memory that keeps what it's given."""

    def __init__(self, found=(), offline=False):
        self.events = []
        self.searches = []
        self.found = list(found)
        self.offline = offline

    def put(self, namespace, key, value):
        if self.offline:
            raise OFFLINE
        self.events.append((namespace, key, value["message"]))

    def search(self, prefix, query, limit):
        if self.offline:
            raise OFFLINE
        self.searches.append((prefix, query, limit))
        return self.found


def remembered(text, namespace):
    now = datetime.now(UTC)
    value = {"content": text, "namespaces": [namespace]}
    return SearchItem(("customers", CUSTOMER), text, value, now, now)


@pytest.fixture
def standin(monkeypatch):
    store = StandinStore()
    monkeypatch.setattr(memory, "store", lambda: store)
    return store


def start(client, claim_id="CLM-1001", run_id=None):
    body = {"run_id": run_id or create_run(client), "thread_id": f"{claim_id}-t"}
    client.post(f"/api/claims/{claim_id}/start", json=body)


def steps(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}/steps").json()


def test_a_decision_saves_the_claim_and_the_decision(agent_backend, standin, stub):
    start(agent_backend)
    main.run("CLM-1001", "CLM-1001-t", None, stub(*approval(420.0), "Approved."))
    claim, decision = standin.events
    assert (claim[0], claim[1], claim[2].type) == (
        (CUSTOMER, "CLM-1001"),
        "claim",
        "human",
    )
    assert (decision[1], decision[2].type) == ("decision", "ai")
    worked = agent_backend.get("/api/claims/CLM-1001").json()["claim"]
    assert worked["summary"] in claim[2].content
    assert worked["incident_location"] in claim[2].content
    assert worked["story"] not in claim[2].content
    assert "approve, payout $420.00" in decision[2].content
    assert steps(agent_backend)[-1]["kind"] == "memory_save"  # last, after the payment


def test_nothing_is_saved_for_a_claim_the_check_referred(
    agent_backend, standin, monkeypatch
):
    flagged = StubModel(messages=iter([screening(found=True, reason="An order.")]))
    monkeypatch.setattr(main, "check_model", lambda: flagged)
    assert main.work_claim("CLM-1901", None, StubModel(messages=iter([]))).endswith(
        "refer"
    )
    assert standin.events == []


def test_an_evaluations_copy_has_no_memory(agent_backend, standin, stub):
    run_id = create_run(agent_backend, kind="evaluation", set_name="evaluation")
    copy_id = agent_backend.post(f"/api/runs/{run_id}/work").json()[0]
    start(agent_backend, copy_id, run_id)
    llm = stub(ask("search_memory", query="earlier"), *approval(300.0), "Done.")
    main.run(copy_id, f"{copy_id}-t", run_id, llm)
    assert standin.events == []
    assert standin.searches == []
    texts = [s["text"] for s in steps(agent_backend, copy_id)]
    assert any("there is no tool called search_memory" in t for t in texts)


def test_a_search_stays_with_the_claims_customer(agent_backend, standin, stub):
    standin.found = [
        remembered("Lost a bag in Lisbon.", f"/customers/{CUSTOMER}/facts/"),
        remembered("This claim.", f"/customers/{CUSTOMER}/claims/CLM-1001/"),
    ]
    start(agent_backend)
    main.run(
        "CLM-1001",
        "CLM-1001-t",
        None,
        stub(ask("search_memory", query="bags"), "Done."),
    )
    assert standin.searches == [(("customers", CUSTOMER), "bags", memory.FOUND)]
    [search] = [s for s in steps(agent_backend) if s["kind"] == "memory_search"]
    assert "Lost a bag in Lisbon." in search["text"]
    assert "This claim." not in search["text"]


def test_with_memory_off_there_is_no_memory_tool(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_MEMORY_ID", raising=False)
    assert memory.store() is None
    claim = tools.ClaimContext("CLM-1001", "POL-2001", CUSTOMER, "Tests")
    names = {t.name for t in tools.claim_tools(claim, direct, None)}
    assert "search_memory" not in names
    with_memory = tools.claim_tools(claim, direct, cast(BaseStore, StandinStore()))
    assert "search_memory" in {t.name for t in with_memory}


def test_the_memory_is_in_the_aws_clis_region(monkeypatch):
    made = {}
    monkeypatch.setattr(memory, "AgentCoreMemoryStore", lambda **kw: made.update(kw))
    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", "undercover_memory-abc")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    memory.store()
    assert made == {"memory_id": "undercover_memory-abc", "region_name": "us-east-1"}


def test_memory_out_of_reach_leaves_the_decision_and_refuses_the_search(
    agent_backend, monkeypatch, stub, caplog
):
    offline = StandinStore(offline=True)
    monkeypatch.setattr(memory, "store", lambda: offline)
    start(agent_backend)
    llm = stub(ask("search_memory", query="x"), *approval(420.0), AIMessage("Done."))
    with caplog.at_level(logging.WARNING):
        main.run("CLM-1001", "CLM-1001-t", None, llm)
    worked = agent_backend.get("/api/claims/CLM-1001").json()
    assert (worked["decision"], worked["paid"]) == ("approve", True)
    assert "Couldn't save CLM-1001 to memory" in caplog.text
    [search] = [s for s in steps(agent_backend) if s["kind"] == "refusal"]
    assert search["text"].startswith("search_memory")
    assert "Refused: Memory can't be reached" in search["text"]
    assert not [s for s in steps(agent_backend) if s["kind"] == "memory_save"]


def test_a_claim_signed_off_is_saved_once_when_its_work_ends(
    agent_backend, standin, stub
):
    start(agent_backend)
    main.run("CLM-1001", "CLM-1001-t", None, stub(*approval(1500.0), "Approved."))
    assert main.paused("CLM-1001", stub()) is True
    assert standin.events == []  # nothing saved before the sign-off
    agent_backend.post("/api/claims/CLM-1001/signoff", headers=DANA)
    main.carry_on("CLM-1001", None, stub(), current=True)
    assert [key for _, key, _ in standin.events] == ["claim", "decision"]
    assert main.paused("CLM-1001", stub()) is False
    main.carry_on("CLM-1001", None, stub(), current=True)  # a second resume
    assert len(standin.events) == 2
