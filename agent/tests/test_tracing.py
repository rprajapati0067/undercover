import os
import subprocess
import sys
from typing import TypedDict

from langchain_core.runnables import RunnableConfig, RunnableLambda
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph

from agent import main, tracing


class Step(TypedDict):
    n: int


def test_no_tracing_without_keys():
    config = tracing.thread_config("CLM-1001-abc", 100, 3)
    assert config == {
        "configurable": {"thread_id": "CLM-1001-abc"},
        "recursion_limit": 100,
    }
    tracing.flush()


def test_each_thread_has_its_own_session(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:9")
    config = tracing.thread_config("CLM-1001-abc", 100, None)
    callbacks = config.get("callbacks")
    assert isinstance(callbacks, list)
    assert isinstance(callbacks[0], CallbackHandler)
    assert config.get("metadata") == {
        "langfuse_session_id": "CLM-1001-abc",
        "langfuse_tags": [],
    }


def test_each_claim_is_tagged_with_its_run(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:9")
    metadata = tracing.thread_config("CLM-1001-abc", 100, 7).get("metadata")
    assert metadata == {
        "langfuse_session_id": "CLM-1001-abc",
        "langfuse_tags": ["run-7"],
    }


def test_importing_the_agent_does_not_load_env():
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    code = (
        "import os, agent.main, agent.dispatcher; print('DATABASE_URL' in os.environ)"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


def test_a_claim_run_inside_the_dispatcher_starts_its_own_trace(monkeypatch):
    """Langfuse sets a trace's session and tags only on a run with no parent."""
    seen: list[dict] = []

    def node(state: Step, config: RunnableConfig) -> Step:
        seen.append(dict(config.get("metadata") or {}))
        return state

    builder = StateGraph(Step)
    builder.add_node("node", node)
    builder.add_edge(START, "node")
    claim_graph = builder.compile(checkpointer=InMemorySaver())
    monkeypatch.setattr(main, "record_usage", lambda *args, **kwargs: None)

    def dispatcher_node(_: object) -> dict:
        return main.work(claim_graph, {"n": 1}, "CLM-1001-abc", "CLM-1001", 7)

    RunnableLambda(dispatcher_node).invoke(None, {"metadata": {"dispatcher": True}})
    assert seen
    assert "dispatcher" not in seen[0]
