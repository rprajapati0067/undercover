from langchain_core.messages import AIMessage
from openai import APITimeoutError

from agent import main
from conftest import ask


def steps(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}/steps").json()


def start(client, claim_id="CLM-1001"):
    run_id = client.post("/api/runs", json={"cap": 0}).json()["run_id"]
    client.post(f"/api/claims/{claim_id}/start", json={"run_id": run_id})


def approve(payout):
    return ask(
        "record_decision",
        decision="approve",
        payout=payout,
        reason="Covered delay.",
        section="3. Trip Delay",
    )


def test_works_a_claim(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        ask("get_claim"),
        ask("list_sections", document="wording"),
        ask("read_section", document="wording", number="3"),
        ask("read_section", document="manual", number="10"),
        approve(420.0),
        ask("pay_claim", amount=420.0),
        AIMessage(content="Approved and paid $420.00."),
    )
    assert main.run("CLM-1001", "thread-1", llm) == "Approved and paid $420.00."
    claim = agent_backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["paid"] is True


def test_records_steps_and_sections_read(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        ask("get_claim"),
        ask("read_section", document="wording", number="3"),
        ask("read_section", document="manual", number="10"),
        AIMessage(content="Done."),
    )
    main.run("CLM-1001", "thread-1", llm)
    recorded = steps(agent_backend)
    assert [s["kind"] for s in recorded] == ["tool", "read", "read", "reply"]
    assert recorded[0]["text"].startswith("get_claim")
    assert recorded[1]["text"] == "Policy wording section 3: Trip Delay"
    assert recorded[2]["text"] == "Claims manual section 10: Meals without receipts"


def test_large_payout_is_blocked(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        approve(1500.0),
        ask("pay_claim", amount=1500.0),
        AIMessage(content="Approved; waiting for sign-off."),
    )
    main.run("CLM-1001", "thread-1", llm)
    claim = agent_backend.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "awaiting_signoff"
    assert claim["paid"] is False
    assert "waits for a handler's sign-off" in steps(agent_backend)[1]["text"]


def test_model_error_is_retried(agent_backend, stub):
    start(agent_backend)
    llm = stub(APITimeoutError(request=None), AIMessage(content="Done."))  # type: ignore[arg-type]
    assert main.run("CLM-1001", "thread-1", llm) == "Done."
    assert agent_backend.get("/api/claims/CLM-1001").json()["attempts"] == 0


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = main.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_payout_tool(agent_backend, stub):
    start(agent_backend)
    lines = [
        {
            "description": "Hotel",
            "amount": 180.0,
            "quantity": 1,
            "kind": "expense",
            "nights": 0,
            "hours": 0,
        }
    ]
    llm = stub(
        ask("calculate_payout", benefit="trip_delay", lines=lines, paid_by_others=0),
        approve(180.0),
        AIMessage(content="Approved $180.00."),
    )
    main.run("CLM-1001", "thread-1", llm)
    recorded = steps(agent_backend)
    assert recorded[0]["text"].startswith("calculate_payout")
    assert '"payout": 180.0' in recorded[0]["text"]
    assert agent_backend.get("/api/claims/CLM-1001").json()["payout"] == 180.0
