import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agent import backend_api, main
from backend.main import app
from backend.seed import seed


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client for the backend on a freshly seeded database."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    seed()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def new_run(client):
    """Start a run with a cap."""

    def start(cap: int = 0) -> int:
        return client.post("/api/runs", json={"cap": cap}).json()["run_id"]

    return start


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies, or raises a scripted error."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        reply = next(self.messages)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            reply = AIMessage(content=reply)
        return ChatResult(generations=[ChatGeneration(message=reply)])


def ask(name: str, **args) -> AIMessage:
    """A model reply that calls one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": name}])


@pytest.fixture
def agent_backend(client, monkeypatch):
    """Point the agent at the test backend, with no waits between retries."""
    monkeypatch.setattr(backend_api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(main, "RETRY_DELAY", 0)
    return client


@pytest.fixture
def stub():
    """Make a stub model from scripted replies."""
    return lambda *replies: StubModel(messages=iter(replies))
