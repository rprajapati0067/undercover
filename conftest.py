from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.db import connect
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
    """Start a run with a cap, straight in the database."""

    def start(cap: int = 0) -> int:
        with closing(connect()) as db:
            run_id = db.execute("INSERT INTO runs (cap) VALUES (?)", (cap,)).lastrowid
            db.commit()
        assert run_id is not None
        return run_id

    return start
