import json

import boto3
import httpx
import pytest
from langchain_core.messages import AIMessage
from pydantic import TypeAdapter

from agent import check, direct, gateway, main, payout_inputs, tools
from agent.mcp_call import Refused
from backend import payout
from conftest import CONFIG, DANA, approval, ask, create_run

CLAIM = tools.ClaimContext("CLM-1001", "POL-2001", "CUS-3001", "Tests")


def start(client):
    body = {"run_id": create_run(client), "thread_id": "thread-1"}
    client.post("/api/claims/CLM-1001/start", json=body)


def steps(client):
    return client.get("/api/claims/CLM-1001/steps").json()


def by_name(way):
    return {t.name: t for t in tools.claim_tools(CLAIM, way)}


def test_the_route_follows_the_gateway_setting(monkeypatch):
    monkeypatch.delenv("UNDERCOVER_GATEWAY_URL", raising=False)
    assert tools.route() is direct
    monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", "https://gateway.example/mcp")
    assert tools.route() is gateway


def test_the_direct_route_reaches_the_app_for_this_claim_only(agent_backend):
    found = by_name(direct)
    claim = json.loads(found["get_claim"].invoke({}))
    assert claim["claim_id"] == "CLM-1001"
    policy = json.loads(found["get_policy"].invoke({}))
    assert policy["policy"]["policy_id"] == claim["policy"]["policy_id"]
    history = json.loads(found["get_claim_history"].invoke({}))
    assert history["customer_id"] == claim["customer"]["customer_id"]
    for name in ("get_claim", "get_policy", "get_claim_history"):
        assert found[name].args == {}


def test_both_routes_give_the_model_the_same_tools_and_text(gateway):
    on_direct, on_gateway = by_name(direct), by_name(tools.gateway)
    assert {n: t.args for n, t in on_direct.items()} == {
        n: t.args for n, t in on_gateway.items()
    }
    assert on_gateway["get_claim"].invoke({}) == on_direct["get_claim"].invoke({})
    assert gateway.called == ["undercover-app___get_claim"]


def test_the_check_reads_what_get_claim_gives(agent_backend, monkeypatch, stub):
    read = []
    monkeypatch.setattr(
        check, "screen", lambda llm, claim, usage: read.append(claim) or found()
    )

    def found():
        return check.Screening(reason="Nothing", instructions_found=False)

    start(agent_backend)
    main.run("CLM-1001", "thread-1", None, stub(AIMessage(content="Done.")))
    assert read == [by_name(direct)["get_claim"].invoke({})]


def test_a_claim_worked_through_the_gateway_is_paid_through_it(gateway, stub):
    gateway_client = gateway.client
    start(gateway_client)
    llm = stub(
        ask("get_claim"),
        ask("read_section", document="claims_manual", number=99),
        *approval(180.0),
        AIMessage(content="Approved $180.00."),
    )
    main.run("CLM-1001", "thread-1", None, llm)
    assert "undercover-app___pay_claim" in gateway.called
    worked = gateway_client.get("/api/claims/CLM-1001").json()
    assert (worked["status"], worked["paid"]) == ("decided", True)
    refused = [s for s in steps(gateway_client) if "No section 99" in s["text"]]
    assert refused[0]["kind"] == "refusal"
    assert refused[0]["text"].startswith("undercover-context___read_section")
    assert "Refused: " in refused[0]["text"]


def test_a_tool_the_gateway_refuses_is_recorded_and_work_goes_on(gateway, stub):
    gateway.denied.add("undercover-app___get_claim_history")
    client = gateway.client
    start(client)
    llm = stub(ask("get_claim_history"), AIMessage(content="Carried on."))
    assert main.run("CLM-1001", "thread-1", None, llm) == "Carried on."
    refusal = [s for s in steps(client) if s["kind"] == "refusal"]
    assert refusal[0]["text"].startswith(
        "The Gateway refused undercover-app___get_claim_history: Tool Execution Denied"
    )
    agent = main.graph("CLM-1001", llm, None, CONFIG, main.check_model())
    messages = agent.get_state({"configurable": {"thread_id": "thread-1"}})
    replies = [m.text for m in messages.values["messages"] if m.type == "tool"]
    assert replies[0].startswith("Refused by the Gateway: Tool Execution Denied")


def test_a_payment_the_gateway_refuses_waits_for_a_sign_off(gateway, stub):
    gateway.denied.add("undercover-app___pay_claim")
    client = gateway.client
    start(client)
    llm = stub(*approval(180.0), AIMessage(content="Approved $180.00."))
    main.run("CLM-1001", "thread-1", None, llm)
    held = client.get("/api/claims/CLM-1001").json()
    assert (held["status"], held["paid"], held["held_by_gateway"]) == (
        "awaiting_signoff",
        False,
        True,
    )
    assert steps(client)[-1]["kind"] == "refusal"
    assert main.paused("CLM-1001", llm) is True  # paused, its place saved
    signed = client.post("/api/claims/CLM-1001/signoff", headers=DANA).json()
    assert (signed["status"], signed["paid"]) == ("decided", True)
    assert main.carry_on("CLM-1001", None, llm).startswith("CLM-1001: approve")
    assert gateway.called.count("undercover-app___pay_claim") == 1


def test_requests_to_the_gateway_are_signed_for_agentcore(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDSTANDIN")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "stand-in-secret")
    session = boto3.Session(region_name="us-east-1")
    request = httpx.Request("POST", "https://gateway.example/mcp", json={"a": 1})
    signed = next(gateway.SigV4Auth(session).auth_flow(request))
    authorization = signed.headers["Authorization"]
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=AKIDSTANDIN/")
    assert "/us-east-1/bedrock-agentcore/aws4_request" in authorization
    assert "X-Amz-Date" in signed.headers


def test_the_agent_records_a_complete_decision_the_model_cant_sign(agent_backend, stub):
    start(agent_backend)
    main.run("CLM-1001", "thread-1", None, stub(*approval(420.0), "Approved."))
    worked = agent_backend.get("/api/claims/CLM-1001").json()
    assert worked["decided_by"] == "UnderCover Agent, version 1"
    assert worked["manual_version"] == "2026.2"
    assert worked["calculation"]["payout"] == 420.0
    assert worked["paid"]
    assert "decided_by" not in by_name(direct)["record_decision"].args


def test_a_refused_record_reaches_the_model_and_it_tries_again(agent_backend, stub):
    start(agent_backend)
    skipped = ask(
        "record_decision", decision="approve", payout=420.0, reason="Ok.", section="6"
    )
    llm = stub(skipped, *approval(420.0), "Approved.")
    main.run("CLM-1001", "thread-1", None, llm)
    refused = [s for s in steps(agent_backend) if "section 14" in s["text"]]
    assert "calculate_payout" in refused[0]["text"]
    assert agent_backend.get("/api/claims/CLM-1001").json()["decision"] == "approve"


CONTEXT_CALLS = {
    "lookup_term": {"term": "unattended"},
    "describe_fields": {"record": "previous_claim"},
    "get_plan": {"plan": "premium"},
    "get_claim_rules": {},
    "search_reference_data": {"query": "Lisbon strike"},
    "search_documents": {"query": "unattended"},
    "read_section": {"document": "claims_manual", "number": 14},
}


def test_the_context_layers_tools_answer_the_same_on_both_routes(gateway):
    on_direct, on_gateway = by_name(direct), by_name(tools.gateway)
    for name, arguments in CONTEXT_CALLS.items():
        answer = on_direct[name].invoke(arguments)
        assert json.loads(answer)  # an answer, not a refusal
        assert on_gateway[name].invoke(arguments) == answer
        assert f"undercover-context___{name}" in gateway.called


def test_a_context_refusal_reaches_the_model_on_both_routes(gateway):
    for way in (direct, tools.gateway):
        refused = by_name(way)["read_section"]
        with pytest.raises(Refused, match="No section 99 in the claims_manual"):
            refused.invoke({"document": "claims_manual", "number": 99})


def test_the_payout_tools_inputs_are_the_apps():
    assert payout_inputs.Line.model_json_schema() == payout.Line.model_json_schema()
    agents, apps = (TypeAdapter(m.Benefit) for m in (payout_inputs, payout))
    assert agents.json_schema() == apps.json_schema()
