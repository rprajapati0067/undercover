from sqlalchemy import QueuePool

from backend import db


def test_sqlite_without_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "x.db"))
    assert db.database_url() == f"sqlite:///{tmp_path / 'x.db'}"


def test_supabase_with_database_url(monkeypatch):
    url = "postgresql://postgres.ref:secret@pooler.example.com:5432/postgres"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = db.engine()
    assert engine.url.drivername == "postgresql+psycopg"
    assert isinstance(engine.pool, QueuePool)
    assert engine.pool.size() == db.POOL_SIZE == 8


def test_our_schema_is_set_on_the_connection(monkeypatch):
    made = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kwargs: made.update(kwargs))
    db.engine_for.__wrapped__("postgresql+psycopg://u:p@h/postgres")
    assert made["connect_args"] == {
        "options": "-c search_path=undercover",
        "prepare_threshold": None,
    }
    assert made["max_overflow"] == 0


def test_a_closed_connection_is_replaced_before_use(monkeypatch):
    made = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kwargs: made.update(kwargs))
    db.engine_for.__wrapped__("postgresql+psycopg://u:p@h/postgres")
    assert made["pool_pre_ping"] is True


def test_a_request_waits_for_a_connection_rather_than_fail(monkeypatch):
    made = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kwargs: made.update(kwargs))
    db.engine_for.__wrapped__("postgresql+psycopg://u:p@h/postgres")
    assert made["pool_timeout"] == db.POOL_WAIT == 300
