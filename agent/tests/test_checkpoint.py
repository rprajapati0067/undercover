from contextlib import contextmanager

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver

from agent import checkpoint


class StandInPool:
    """Records how the pool was made, without connecting."""

    made: list[dict] = []

    def __init__(self, url, **kwargs):
        self.made.append({"url": url, **kwargs})

    @contextmanager
    def connection(self):
        yield self

    def execute(self, query):
        return None


def test_memory_without_database_url():
    assert checkpoint.checkpointer() is checkpoint.checkpointer()
    assert isinstance(checkpoint.checkpointer(), InMemorySaver)


def test_each_claim_run_has_its_own_saver_on_one_shared_pool(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/postgres")
    monkeypatch.setattr(checkpoint, "ConnectionPool", StandInPool)
    monkeypatch.setattr(PostgresSaver, "setup", lambda self: None)
    checkpoint.pool.cache_clear()
    first, second = checkpoint.checkpointer(), checkpoint.checkpointer()
    assert isinstance(first, PostgresSaver)
    assert isinstance(second, PostgresSaver)
    assert first is not second
    assert first.conn is second.conn
    assert first.lock is not second.lock
    [made] = StandInPool.made
    assert (made["max_size"], made["timeout"]) == (8, checkpoint.POOL_WAIT)
    assert made["kwargs"]["options"] == "-c search_path=undercover"
    assert made["kwargs"]["prepare_threshold"] is None  # the transaction pooler
    checkpoint.pool.cache_clear()
