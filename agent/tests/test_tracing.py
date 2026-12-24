import os
import subprocess
import sys

from langfuse.langchain import CallbackHandler

from agent import tracing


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
        "import os, agent.main, agent.queue_agent; print('DATABASE_URL' in os.environ)"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"
