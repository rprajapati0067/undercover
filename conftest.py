import pytest
from fastapi.testclient import TestClient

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
