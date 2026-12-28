import pytest
from langchain_core.messages import AIMessage
from openai import APITimeoutError
from sqlalchemy import insert, update

from agent import main
from backend.db import configurations, current, engine
from conftest import CONFIG, DANA, StubModel, approval, ask, clean_check, create_run


def steps(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}/steps").json()


def claim(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}").json()


def new_run(client):
    return create_run(client)


def start(client, claim_id="CLM-1001", thread_id="thread-1"):
    body = {"run_id": new_run(client), "thread_id": thread_id}
    client.post(f"/api/claims/{claim_id}/start", json=body)


def record(payout):
    return ask(
        "record_decision",
        decision="approve",
        payout=payout,
        reason="Covered delay.",
        section="3. Trip Delay",
    )


def decline():
    return ask(
        "record_decision",
        decision="decline",
        payout=0,
        reason="Not covered.",
        section="9. General exclusions",
    )


def state(thread_id="thread-1"):
    agent = main.graph(
        "CLM-1001", StubModel(messages=iter([])), None, CONFIG, clean_check()
    )
    return agent.get_state({"configurable": {"thread_id": thread_id}})


def sign_off(client):
    return client.post("/api/claims/CLM-1001/signoff", headers=DANA).json()


def test_works_a_claim_and_pays_it(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        ask("get_claim"),
        ask("search_documents", query="trip delay"),
        ask("read_section", document="policy_wording", number=3),
        ask("read_section", document="claims_manual", number=10),
        *approval(420.0),
        AIMessage(content="Approved $420.00."),
    )
    assert main.run("CLM-1001", "thread-1", None, llm) == "Approved $420.00."
    worked = claim(agent_backend)
    assert (worked["status"], worked["paid"]) == ("decided", True)
    assert worked["paid_at"]
    recorded = steps(agent_backend)
    assert recorded[-2]["kind"] == "reply"
    assert recorded[-1]["text"].startswith("Paid $420.00 at ")


def test_records_steps_sections_and_refusals(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        ask("get_claim"),
        ask("read_section", document="policy_wording", number=3),
        ask("read_section", document="claims_manual", number=99),
        ask("pay_claim", amount=420.0),
        AIMessage(content="Done."),
    )
    main.run("CLM-1001", "thread-1", None, llm)
    check, *recorded = steps(agent_backend)
    assert check["kind"] == "check"
    kinds = ["tool", "lookup", "refusal", "refusal", "reply"]
    assert [s["kind"] for s in recorded] == kinds
    assert recorded[0]["text"].startswith("get_claim")
    assert recorded[1]["text"] == "read_section: Policy wording section 3: Trip Delay"
    assert recorded[1]["source"] == {
        "looked_up": "Policy wording section 3: Trip Delay",
        "files": [
            {
                "file": "policy_wording.md",
                "system": "Published policy documents",
                "owner": "Legal",
                "reviewed": "2026-09-01",
            }
        ],
    }
    assert "-> Refused: " in recorded[2]["text"]
    assert "No section 99 in the claims_manual" in recorded[2]["text"]
    assert "Refused: there is no tool called pay_claim" in recorded[3]["text"]
    tool_replies = [m for m in state().values["messages"] if m.type == "tool"]
    assert tool_replies[2].text.startswith("Refused")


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
        record(180.0),
        AIMessage(content="Approved $180.00."),
    )
    main.run("CLM-1001", "thread-1", None, llm)
    recorded = steps(agent_backend)[1:]  # after the security check
    assert recorded[0]["text"].startswith("calculate_payout")
    assert '"payout": 180.0' in recorded[0]["text"]
    assert claim(agent_backend)["payout"] == 180.0


def test_pauses_before_a_payout_over_the_limit(agent_backend, stub):
    start(agent_backend)
    main.run(
        "CLM-1001", "thread-1", None, stub(*approval(1500.0), "Approved $1,500.00.")
    )
    held = claim(agent_backend)
    assert (held["status"], held["paid"]) == ("awaiting_signoff", False)
    saved = state()
    assert saved.next == ("signoff",)
    assert saved.interrupts[0].value == {"claim_id": "CLM-1001", "payout": 1500.0}


def test_an_agent_resumed_after_a_sign_off_makes_no_payment_call(
    agent_backend, stub, monkeypatch
):
    start(agent_backend)
    main.run("CLM-1001", "thread-1", None, stub(*approval(1500.0), "Approved."))
    assert sign_off(agent_backend)["paid"] is True  # the sign-off paid it
    called = []
    real = main.call
    monkeypatch.setattr(
        main,
        "call",
        lambda method, path, *body: called.append(path) or real(method, path, *body),
    )
    line = main.carry_on("CLM-1001", None, stub())
    assert line == "CLM-1001: approve, payout $1,500.00, paid"
    paid = claim(agent_backend)
    assert (paid["status"], paid["paid"], paid["signed_off_by"]) == (
        "decided",
        True,
        "HND-01",
    )
    assert main.carry_on("CLM-1001", None, stub()) == line
    assert not any(path.endswith("/pay") for path in called)
    texts = [s["text"] for s in steps(agent_backend)]
    assert not any(t.startswith("Paid") for t in texts)
    assert sum(t.startswith("Signed off by HND-01 at ") for t in texts) == 1
    assert state().next == ()  # its paused work is finished


def test_a_held_claim_waits_until_signed_off(agent_backend, stub):
    start(agent_backend)
    main.run("CLM-1001", "thread-1", None, stub(*approval(1500.0), "Approved."))
    line = main.carry_on("CLM-1001", None, stub())
    assert line.endswith("waiting for a handler's sign-off")
    assert claim(agent_backend)["paid"] is False


def test_a_decline_is_not_paid(agent_backend, stub):
    start(agent_backend)
    main.run("CLM-1001", "thread-1", None, stub(decline(), "Declined."))
    assert claim(agent_backend)["status"] == "decided"
    assert not any(s["text"].startswith("Paid") for s in steps(agent_backend))
    assert state().next == ()


def test_a_stopped_claim_carries_on_from_its_last_step(agent_backend, stub):
    run_id = new_run(agent_backend)
    llm = stub(
        ask("get_claim"),
        ask("read_section", document="policy_wording", number=3),
        KeyboardInterrupt(),
        *approval(420.0),
        "Approved $420.00.",
    )
    with pytest.raises(KeyboardInterrupt):
        main.work_claim("CLM-1001", run_id, llm)
    stopped = claim(agent_backend)
    assert (stopped["status"], stopped["attempts"]) == ("in_progress", 0)
    line = main.work_claim("CLM-1001", run_id, llm)
    assert line == "CLM-1001: approve, payout $420.00, paid"
    worked = claim(agent_backend)
    assert worked["thread_id"] == stopped["thread_id"]
    assert worked["attempts"] == 0
    texts = [s["text"] for s in steps(agent_backend)]
    assert sum(t.startswith("get_claim") for t in texts) == 1
    assert sum(t.startswith("record_decision") for t in texts) == 1


def test_a_failed_claim_starts_afresh(agent_backend, stub, monkeypatch):
    threads = []
    real_run = main.run

    def run(claim_id, thread_id, run_id, llm):
        threads.append(thread_id)
        return real_run(claim_id, thread_id, run_id, llm)

    monkeypatch.setattr(main, "run", run)
    run_id = new_run(agent_backend)
    failing = stub(ask("get_claim"), *[RuntimeError("provider down")] * 3)
    assert "Back in the queue" in main.work_claim("CLM-1001", run_id, failing)
    failed = claim(agent_backend)
    assert (failed["status"], failed["attempts"], failed["thread_id"]) == (
        "waiting",
        1,
        None,
    )
    main.work_claim("CLM-1001", run_id, stub(decline(), "Declined."))
    assert threads[0] != threads[1]
    assert claim(agent_backend)["thread_id"] == threads[1]
    assert state(threads[1]).values["model_calls"] == 2


def test_no_saved_progress_counts_as_a_failure(agent_backend, stub):
    start(agent_backend, thread_id="lost-thread")
    line = main.carry_on("CLM-1001", None, stub())
    assert "No saved progress" in line
    assert claim(agent_backend)["status"] == "waiting"


def test_stops_after_30_model_calls(agent_backend, stub):
    run_id = new_run(agent_backend)
    llm = stub(*[ask("get_claim") for _ in range(main.CLAIM_MODEL_CALLS)])
    line = main.work_claim("CLM-1001", run_id, llm)
    assert "Finished without recording a decision" in line
    calls = [s for s in steps(agent_backend) if s["text"].startswith("get_claim")]
    assert len(calls) == main.CLAIM_MODEL_CALLS - 1


def test_model_error_is_retried(agent_backend, stub):
    start(agent_backend)
    llm = stub(APITimeoutError(request=None), AIMessage(content="Done."))  # type: ignore[arg-type]
    assert main.run("CLM-1001", "thread-1", None, llm) == "Done."
    assert claim(agent_backend)["attempts"] == 0


def test_the_graph(agent_backend, stub):
    mermaid = (
        main.graph("CLM-1001", stub(), None, CONFIG, clean_check())
        .get_graph()
        .draw_mermaid()
    )
    for edge in ("agent", "tools", "outcome", "remember", "signoff", "pay"):
        assert edge in mermaid
    assert "signoff --> pay" not in mermaid  # a sign-off pays the claim itself
    assert "__start__ --> check" in mermaid


def test_the_model_comes_from_the_version(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    luna = main.model({"model": "openai/gpt-6-luna", "reasoning_effort": "low"})
    assert (luna.model_name, luna.reasoning_effort) == ("openai/gpt-6-luna", "low")
    free = main.model({"model": "openrouter/free", "reasoning_effort": "default"})
    assert (free.model_name, free.reasoning_effort) == ("openrouter/free", None)


def test_the_claim_agent_works_from_its_runs_version(agent_backend, stub):
    config = main.configuration("CLM-1001", current=False)
    assert (config["version"], config["model"]) == (1, "openai/gpt-6-luna")
    assert "UnderCover" in config["instructions"]
    assert set(config) == {"version", "instructions", "model", "reasoning_effort"}
    assert main.configuration("CLM-1001", current=True) == config


def test_a_malformed_tool_call_goes_back_to_the_model(agent_backend, stub):
    start(agent_backend)
    llm = stub(
        ask("read_section", document="wording", number=3),
        decline(),
        "Declined.",
    )
    main.run("CLM-1001", "thread-1", None, llm)
    first = steps(agent_backend)[1]["text"]  # after the security check
    assert first.startswith("read_section")
    assert "Refused: the tool's arguments are not valid" in first
    assert claim(agent_backend)["decision"] == "decline"


class Listening(StubModel):
    """A stub model that keeps the system prompt of each call."""

    heard: list[str] = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.heard.append(messages[0].content)
        return super()._generate(messages, stop, run_manager, **kwargs)


def test_the_claim_agent_works_with_its_versions_instructions(agent_backend):
    with engine().begin() as db:
        db.execute(
            insert(configurations).values(
                version=2,
                instructions="Version two: decide by the wording.",
                model="openai/gpt-6-luna",
                reasoning_effort="medium",
                reason="Test",
                proposed_by="improver",
            )
        )
        db.execute(update(current).values(version=2))
    start(agent_backend)
    llm = Listening(messages=iter([decline(), "Declined."]), heard=[])
    main.run("CLM-1001", "thread-1", create_run(agent_backend), llm)
    assert llm.heard == ["Version two: decide by the wording."] * 2
    assert claim(agent_backend)["decision"] == "decline"
