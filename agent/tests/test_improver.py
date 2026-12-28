import inspect
import itertools

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from agent import checkpoint, direct, entrypoint, improver, main, tools, tracing
from agent import improver_api as api
from conftest import BEARER as KEY
from conftest import DANA, StubModel, idle, open_a_round, review_a_round

OLD = {
    "accuracy": 0.70,
    "grade": 1.80,
    "cost_per_claim": 0.010,
    "seconds_per_claim": 60,
}
CHANGE = {
    "instructions": "# Working a claim\n\nRead manual 8 before you decide.",
    "model": "openai/gpt-6-luna",
    "reasoning_effort": "medium",
    "reason": "Most mistakes were stories and documents that disagree",
}
CALLS = itertools.count()
APPROVE = {"decision": "approve", "reason": "", "handler_id": "HND-01"}


class Recording(StubModel):
    """A stub model that also keeps the messages it was sent."""

    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)


def model(*replies):
    return Recording(messages=iter(replies), seen=[])


def call(name, **args):
    """A reply that calls one of the improver's tools, with a call id of its own."""
    call_id = f"{name}-{next(CALLS)}"
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": args, "id": call_id}]
    )


@pytest.fixture
def rounds(agent_backend, scores, monkeypatch):
    """The improver on the test backend, its claim agents stood in for by measures
    for each version."""
    checkpoint.improver_memory.cache_clear()
    by_version = {1: OLD, 2: OLD}
    evaluations = []

    def dispatch(run_id, n, llm):
        run = agent_backend.get(f"/api/evaluations/{run_id}").json()
        scores[run_id] = by_version[run["version"]]
        evaluations.append((run["version"], run["set_name"], n))
        agent_backend.post(f"/api/runs/{run_id}/finish")
        return []

    monkeypatch.setattr(improver, "dispatch", dispatch)
    return agent_backend, by_version, evaluations


def start(client):
    return open_a_round(client)["round_id"]


def test_a_round_runs_the_first_evaluations_then_waits_on_a_proposal(rounds):
    client, _, evaluations = rounds
    round_id = start(client)
    llm = model(call("read_results"), call("propose_change", **CHANGE))
    told = improver.first_stretch(round_id, llm)
    assert told == f"Round {round_id} waits for a handler to review a change"
    assert evaluations == [
        (1, "evaluation", 25),
        (1, "held_out", 25),
        (1, "held_out", 25),
    ]
    shown = client.get("/api/improvement").json()["round"]
    assert shown["stage"] == "change_waiting"
    assert shown["proposal"]["args"] == CHANGE
    assert len(client.get("/api/configurations").json()["versions"]) == 1
    results = [m for m in llm.seen[1] if isinstance(m, ToolMessage)]
    assert '"held_out"' in results[0].content


def test_an_approved_change_is_evaluated_kept_and_the_recipe_reviewed(rounds):
    client, by_version, evaluations = rounds
    by_version[2] = OLD | {"accuracy": 0.82}
    round_id = start(client)
    improver.first_stretch(round_id, model(call("propose_change", **CHANGE)))
    review_a_round(round_id, APPROVE)
    recipe = {"recipe": "1. Read the results.", "reason": "Shorter"}
    llm = model(call("run_evaluation"), call("propose_recipe", **recipe))
    told = improver.resume(round_id, APPROVE, llm)
    assert told == f"Round {round_id} waits for a handler to review a recipe"
    assert evaluations[3:] == [
        (2, "evaluation", 25),
        (2, "held_out", 25),
        (2, "held_out", 25),
    ]
    ran = [m for m in llm.seen[1] if isinstance(m, ToolMessage)][-1].text
    assert ran.startswith("Kept version 2: accuracy improved by more than the noise")
    assert client.get("/api/configurations").json()["current"] == 2
    review_a_round(round_id, APPROVE)
    assert (
        improver.resume(round_id, APPROVE, model("Done."))
        == f"Round {round_id} finished"
    )
    shown = client.get("/api/improvement").json()
    assert shown["round"]["status"] == "finished"
    assert shown["round"]["kept"] is True
    assert [r["version"] for r in shown["recipes"]] == [2, 1]
    assert shown["round"]["cost"] > 0  # the improver's own calls count


def test_a_rejections_reason_reaches_the_improver(rounds):
    client, _, _ = rounds
    round_id = start(client)
    improver.first_stretch(round_id, model(call("propose_change", **CHANGE)))
    reject = {"decision": "reject", "reason": "Name no claim", "handler_id": "HND-01"}
    review_a_round(round_id, reject)
    llm = model("I'll stop here.")
    assert improver.resume(round_id, reject, llm) == f"Round {round_id} finished"
    answer = [m for m in llm.seen[0] if isinstance(m, ToolMessage)][-1]
    assert "A handler rejected this: Name no claim" in answer.content
    assert len(client.get("/api/configurations").json()["versions"]) == 1
    assert client.get("/api/improvement").json()["round"]["version_tried"] is None


def test_a_proposal_outside_the_models_allowed_goes_back_without_an_interrupt(rounds):
    client, _, _ = rounds
    round_id = start(client)
    outside = CHANGE | {"model": "openai/gpt-7-sun"}
    llm = model(call("propose_change", **outside), "I'll stop here.")
    assert improver.first_stretch(round_id, llm) == f"Round {round_id} finished"
    answer = [m for m in llm.seen[1] if isinstance(m, ToolMessage)][-1]
    assert answer.text.startswith("openai/gpt-7-sun at medium isn't allowed")
    shown = client.get("/api/improvement").json()["round"]
    assert shown["reviews"] == []
    assert shown["proposal"] is None


def test_a_round_in_which_the_improver_proposes_nothing_finishes(rounds):
    client, _, _ = rounds
    round_id = start(client)
    llm = model(call("read_results"), "Nothing to change.")
    assert improver.first_stretch(round_id, llm) == f"Round {round_id} finished"
    shown = client.get("/api/improvement").json()["round"]
    assert (shown["status"], shown["version_tried"]) == ("finished", None)


def test_run_evaluation_with_no_new_version_says_so(rounds):
    client, _, evaluations = rounds
    round_id = start(client)
    llm = model(call("run_evaluation"), "Stop.")
    improver.first_stretch(round_id, llm)
    answer = [m for m in llm.seen[1] if isinstance(m, ToolMessage)][-1]
    assert (
        answer.content == "There's no new version to evaluate. Propose a change first."
    )
    assert len(evaluations) == 3


def test_an_evaluation_the_round_cant_afford_rolls_the_version_back(
    rounds, monkeypatch
):
    client, _, evaluations = rounds
    round_id = start(client)
    improver.first_stretch(round_id, model(call("propose_change", **CHANGE)))
    review_a_round(round_id, APPROVE)
    monkeypatch.setattr(api, "plan_evaluations", lambda *_: "Refused: too dear")
    llm = model(call("run_evaluation"), "Stop.")
    improver.resume(round_id, APPROVE, llm)
    answer = [m for m in llm.seen[1] if isinstance(m, ToolMessage)][-1]
    assert answer.content == "Refused: too dear. Version 2 is rolled back."
    assert len(evaluations) == 3


def test_a_round_stopped_during_its_evaluations_stops_the_improver(rounds, monkeypatch):
    client, _, evaluations = rounds
    round_id = start(client)
    real = improver.dispatch

    def stop_after_one(run_id, n, llm):
        real(run_id, n, llm)
        client.post(f"/api/rounds/{round_id}/stop", headers=DANA)
        return []

    monkeypatch.setattr(improver, "dispatch", stop_after_one)
    llm = model(call("read_results"))
    assert improver.first_stretch(round_id, llm) == f"Round {round_id} is stopped"
    assert len(evaluations) == 1
    assert llm.seen == []
    assert client.get("/api/configurations").json()["current"] == 1


def test_the_improver_ends_when_its_round_is_stopped(rounds):
    client, _, _ = rounds
    round_id = start(client)
    improver.first_stretch(round_id, model(call("propose_change", **CHANGE)))
    review_a_round(round_id, APPROVE)
    client.post(f"/api/rounds/{round_id}/stop", headers=DANA)
    assert improver.resume(round_id, APPROVE, model()) == f"Round {round_id} is stopped"
    guard = improver.RoundGuard(round_id)
    assert guard.before_model({}, None) == {"jump_to": "end"}


def test_the_agent_works_a_round_and_carries_it_on_with_the_review_it_reads(
    rounds, monkeypatch
):
    client, _, _ = rounds
    worked = []
    monkeypatch.setattr(improver, "first_stretch", lambda r: worked.append(r) or "")
    monkeypatch.setattr(
        improver, "resume", lambda r, review: worked.append(review) or ""
    )
    round_id = start(client)
    path = f"/api/improver/rounds/{round_id}"
    carry_on = {"operation": "carry_round_on", "round_id": round_id, "proposal_id": 1}
    with TestClient(entrypoint.app) as agent:
        work = {"operation": "work_round", "round_id": round_id}
        assert agent.post("/invocations", json=work, headers=KEY).json() == {
            "accepted": True
        }
        idle()
        early = agent.post("/invocations", json=carry_on, headers=KEY)
        assert early.json() == {
            "refused": f"Round {round_id} isn't working on a review"
        }
        client.post(f"{path}/proposal", json={"kind": "change", "args": CHANGE})
        reject = {"decision": "reject", "reason": "Too vague", "handler_id": "HND-01"}
        review_a_round(round_id, reject)
        wrong = carry_on | {"proposal_id": 2}
        assert "refused" in agent.post("/invocations", json=wrong, headers=KEY).json()
        carried = agent.post("/invocations", json=carry_on, headers=KEY)
        assert carried.json() == {"accepted": True}
        idle()
        client.post(f"/api/rounds/{round_id}/stop", headers=DANA)
        stopped = agent.post("/invocations", json=work, headers=KEY)
        assert stopped.json() == {"refused": f"Round {round_id} isn't open"}
    assert worked == [round_id, {"decision": "reject", "reason": "Too vague"}]


def test_a_round_whose_work_fails_is_stopped_with_its_reason(rounds, monkeypatch):
    client, _, _ = rounds

    def fails(round_id):
        raise RuntimeError("the improver broke")

    monkeypatch.setattr(improver, "first_stretch", fails)
    round_id = start(client)
    with TestClient(entrypoint.app) as agent:
        work = {"operation": "work_round", "round_id": round_id}
        agent.post("/invocations", json=work, headers=KEY)
        idle()
    shown = client.get(f"/api/improver/rounds/{round_id}").json()
    assert shown["status"] == "stopped"
    assert shown["stop_reason"] == (
        "The agent's work failed: RuntimeError: the improver broke"
    )


def test_the_claim_agent_cant_reach_the_scores_or_the_handlers_decisions():
    claim = tools.ClaimContext("CLM-1001", "POL-2001", "CUS-3001", "Tests")
    names = {t.name for t in tools.claim_tools(claim, direct)}
    assert names == {
        "get_claim",
        "get_policy",
        "get_claim_history",
        "lookup_term",
        "describe_fields",
        "get_plan",
        "get_claim_rules",
        "search_reference_data",
        "search_documents",
        "read_section",
        "calculate_payout",
        "record_decision",
    }
    source = inspect.getsource(main) + inspect.getsource(tools)
    for path in ("/api/improver", "/api/evaluations", "/api/improvement", "answers"):
        assert path not in source


def test_each_round_is_one_langfuse_session_and_tags_its_claims(monkeypatch):
    row = {"round_id": 4, "thread_id": "round-abc"}
    assert improver.round_config(row) == {"configurable": {"thread_id": "round-abc"}}
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:9")
    config = improver.round_config(row)
    assert config.get("metadata") == {
        "langfuse_session_id": "round-4",
        "langfuse_tags": ["round-4"],
    }
    monkeypatch.setitem(tracing.round_of_run, 9, 4)
    claim = tracing.thread_config("CLM-1001-E9-x", 100, 9)
    assert claim.get("metadata", {})["langfuse_tags"] == ["run-9", "round-4"]


def test_the_improvers_model_and_instructions():
    written = improver.instructions("1. Read the results.")
    assert written.endswith("# Your recipe\n\n1. Read the results.\n")
    assert "never see" in written


def test_the_improver_runs_on_luna_at_medium_unless_model_name_is_set(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    luna = improver.model(None)
    assert (luna.model_name, luna.reasoning_effort) == (
        improver.IMPROVER_MODEL,
        "medium",
    )
    assert luna.model_kwargs == {"parallel_tool_calls": False}
    free = improver.model("openrouter/free")
    assert (free.model_name, free.reasoning_effort) == ("openrouter/free", None)


def test_a_proposal_without_its_reason_goes_back_without_an_interrupt(rounds):
    client, _, _ = rounds
    round_id = start(client)
    no_reason = {k: v for k, v in CHANGE.items() if k != "reason"}
    llm = model(call("propose_change", **no_reason), call("propose_change", **CHANGE))
    told = improver.first_stretch(round_id, llm)
    assert told == f"Round {round_id} waits for a handler to review a change"
    answer = [m for m in llm.seen[1] if isinstance(m, ToolMessage)][-1]
    assert answer.text == "Give reason too, then propose it again."
    proposal = client.get("/api/improvement").json()["round"]["proposal"]
    assert proposal["args"]["reason"] == CHANGE["reason"]
