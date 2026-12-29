import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend import auth
from backend.main import app
from conftest import AGENT, DANA

AGENT_ROUTE = (
    "POST",
    "/api/claims/CLM-1001/steps",
    {"kind": "tool", "text": "x", "source": None},
)
GUARDS = {
    auth.agent_key: "key",
    auth.key_or_handler: "key or handler",
    auth.signed_in: "handler",
    auth.senior: "senior handler",
}
EXPECTED = {
    "key": {
        "start_claim", "record_decision", "pay_claim", "calculate_payout",
        "fail_claim", "hold_for_signoff", "add_step", "record_usage",
        "get_claim_configuration", "get_current_configuration",
        "take_sent_back_claim", "hear_from_resume",
        "get_claim_history", "create_run",
        "hear_from_run", "fail_run", "take_run_claims", "finish_run",
        "may_start_claim", "get_round", "read_results", "set_round_stage",
        "record_proposal", "hear_from_round", "fail_round", "save_version",
        "save_recipe", "record_round_usage",
        "plan_evaluations", "decide_round", "finish_round",
    },
    "key or handler": {
        "get_claim",
        "get_settings",
        "list_configurations",
        "get_agent_api",
        "get_policy",
        "get_run",
    },
    "handler": {
        "list_claims", "list_steps", "list_handlers", "get_current_run",
        "list_evaluations", "get_evaluation", "get_improvement",
        "get_signed_in_handler", "start_dispatch", "start_evaluation",
        "find_customers", "get_customer", "count_payouts_over_limit",
        "start_conversation", "send_message", "answer_confirmation",
        "list_conversations", "get_conversation", "add_copilot_step",
        "finish_copilot_step", "end_turn", "pause_turn", "fail_turn",
    },
    "senior handler": {
        "sign_off", "change_settings", "start_round", "stop_round",
        "review_proposal", "send_back_claim",
    },
    "open": {"health"},
}  # fmt: skip


@pytest.fixture
def bare(client):
    """A client on the same database that sends only what each request gives."""
    return TestClient(app)


def send(bare, headers):
    method, path, body = AGENT_ROUTE
    return bare.request(method, path, json=body, headers=headers).status_code


def test_an_agent_route_needs_the_right_key(bare):
    assert send(bare, {}) == 401
    assert send(bare, {"X-API-Key": "wrong"}) == 401
    assert send(bare, DANA) == 401  # a handler isn't the agent
    assert send(bare, AGENT) == 200


def test_a_shared_read_takes_the_key_or_a_handler(bare):
    assert bare.get("/api/claims/CLM-1001", headers=AGENT).status_code == 200
    assert bare.get("/api/claims/CLM-1001", headers=DANA).status_code == 200
    assert bare.get("/api/claims/CLM-1001").status_code == 401
    assert (
        bare.get("/api/claims/CLM-1001", headers={"X-API-Key": "x"}).status_code == 401
    )


def test_the_key_never_stands_in_for_a_handler(bare):
    assert bare.get("/api/claims", headers=AGENT).status_code == 401
    assert bare.put("/api/settings", json={}, headers=AGENT).status_code == 401
    assert (
        bare.post("/api/dispatches", json={"concurrency": 1}, headers=AGENT).status_code
        == 401
    )
    assert bare.post("/api/claims/CLM-1001/signoff", headers=AGENT).status_code == 401


def test_with_no_key_set_the_agent_is_refused_and_handlers_carry_on(bare, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    assert send(bare, AGENT) == 401
    assert send(bare, {"X-API-Key": ""}) == 401
    assert bare.get("/api/claims", headers=DANA).status_code == 200
    assert bare.get("/api/claims/CLM-1001", headers=DANA).status_code == 200


def test_health_stays_open(bare):
    assert bare.get("/api/health").status_code == 200


def api_routes(routes) -> list[APIRoute]:
    """Every API route, including those of the routers the app includes."""
    found = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "original_router"):
            found += api_routes(route.original_router.routes)
    return found


def test_every_route_has_exactly_one_guard():
    found: dict[str, set[str]] = {}
    for route in api_routes(app.routes):
        guards = [
            GUARDS[d.call] for d in route.dependant.dependencies if d.call in GUARDS
        ]
        assert len(guards) <= 1, route.operation_id
        found.setdefault(guards[0] if guards else "open", set()).add(
            str(route.operation_id)
        )
    assert found == EXPECTED


def test_the_agents_document_has_exactly_its_six_operations(bare):
    document = bare.get("/api/agent/openapi.json", headers=AGENT).json()
    operations = {
        operation["operationId"]: operation
        for path in document["paths"].values()
        for operation in path.values()
    }
    assert set(operations) == {
        "get_claim",
        "get_policy",
        "get_claim_history",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    }
    assert "servers" not in document
    assert "securitySchemes" not in document["components"]
    for operation in operations.values():
        assert "security" not in operation
        names = {p["name"].lower() for p in operation.get("parameters", [])}
        assert not names & {"x-api-key", "authorization"}
        assert "\n" not in operation["description"]  # its one-line docstring
    payment = operations["pay_claim"]["requestBody"]["content"]["application/json"]
    schema = document["components"]["schemas"][payment["schema"]["$ref"].split("/")[-1]]
    assert set(schema["properties"]) == {"amount"}


def test_the_agents_document_needs_the_key_or_a_handler(bare):
    assert bare.get("/api/agent/openapi.json", headers=DANA).status_code == 200
    assert bare.get("/api/agent/openapi.json").status_code == 401
