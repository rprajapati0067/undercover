"""The UnderCover database, in SQLite."""

import json
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SCHEMA = """
DROP TABLE IF EXISTS claims;
DROP TABLE IF EXISTS records;
DROP TABLE IF EXISTS steps;
DROP TABLE IF EXISTS runs;
DROP TABLE IF EXISTS run_claims;
CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    data TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting',
    attempts INTEGER NOT NULL DEFAULT 0,
    run_id INTEGER,
    decision TEXT,
    payout REAL,
    reason TEXT,
    section TEXT,
    paid INTEGER NOT NULL DEFAULT 0,
    signed_off_by TEXT,
    error TEXT
);
CREATE TABLE records (
    kind TEXT NOT NULL,
    record_id TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (kind, record_id)
);
CREATE TABLE steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cap INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    summary TEXT,
    todos TEXT NOT NULL DEFAULT '[]',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);
CREATE TABLE run_claims (
    run_id INTEGER NOT NULL,
    claim_id TEXT NOT NULL,
    PRIMARY KEY (run_id, claim_id)
);
"""


def db_path() -> Path:
    """Return the database file, from UNDERCOVER_DB or the default."""
    return Path(os.getenv("UNDERCOVER_DB", "undercover.db"))


def connect() -> sqlite3.Connection:
    """Open the database."""
    db = sqlite3.connect(db_path(), check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


def get_db() -> Iterator[sqlite3.Connection]:
    """Give a request a connection and commit its changes."""
    db = connect()
    try:
        yield db
        db.commit()
    finally:
        db.close()


def record(db: sqlite3.Connection, kind: str, record_id: str) -> Any:
    """Return one stored record, such as a policy or a customer."""
    row = db.execute(
        "SELECT data FROM records WHERE kind = ? AND record_id = ?", (kind, record_id)
    ).fetchone()
    return json.loads(row["data"]) if row else None
