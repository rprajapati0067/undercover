"""The UnderCover database: Supabase when DATABASE_URL is set, otherwise SQLite."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import (
    Boolean,
    Column,
    Connection,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    select,
)

SCHEMA = "undercover"
POOL_SIZE = 8  # the transaction pooler shares a few real connections among them
POOL_WAIT = 300  # seconds a request waits for a connection before it fails


def now() -> str:
    """Return the time now as ISO text, the same on SQLite and Postgres."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def instant() -> str:
    """Return the time now as precise ISO text, for timing runs."""
    return datetime.now(UTC).isoformat()


metadata = MetaData()

claims = Table(
    "claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("data", Text, nullable=False),
    Column("status", String, nullable=False, default="waiting"),
    Column("attempts", Integer, nullable=False, default=0),
    Column("run_id", Integer),
    Column("decision", String),
    Column("payout", Float),
    Column("reason", Text),
    Column("section", Text),
    Column("paid", Boolean, nullable=False, default=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
    Column("paid_at", String),
    Column("thread_id", String),
    Column("error", Text),
    Column("copy_of", String),  # an evaluation's copy: the claim it copies
    Column("evaluation_id", Integer),  # and its evaluation; never in the queue
)

records = Table(
    "records",
    metadata,
    Column("kind", String, primary_key=True),
    Column("record_id", String, primary_key=True),
    Column("data", Text, nullable=False),
)

steps = Table(
    "steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("text", Text, nullable=False),
    Column("created_at", String, nullable=False, default=now),
)

runs = Table(
    "runs",
    metadata,
    Column("run_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String, nullable=False),
    Column("concurrency", Integer, nullable=False),
    Column("status", String, nullable=False, default="running"),
    Column("set_name", String),
    Column("tiny", Boolean, nullable=False),
    Column("model", String, nullable=False),
    Column("reasoning_effort", String, nullable=False),
    Column("started_at", String, nullable=False, default=instant),
    Column("finished_at", String),
)

run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", Integer, primary_key=True),
    Column("claim_id", String, primary_key=True),
    Column("position", Integer, nullable=False),
)

held_out_claims = Table(
    "held_out_claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("data", Text, nullable=False),
)

answers = Table(  # the handlers' decisions, which no claim operation reads
    "answers",
    metadata,
    Column("set_name", String, primary_key=True),
    Column("claim_id", String, primary_key=True),
    Column("decision", String, nullable=False),
    Column("payout", Float, nullable=False),
    Column("tiny", Boolean, nullable=False),
)

usage = Table(
    "usage",
    metadata,
    Column("usage_id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Integer),
    Column("claim_id", String, nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("seconds", Float, nullable=False),
    Column("created_at", String, nullable=False, default=now),
)


def db_path() -> Path:
    """Return the SQLite file, from UNDERCOVER_DB or the default."""
    return Path(os.getenv("UNDERCOVER_DB", "undercover.db"))


def database_url() -> str:
    """Return the database's URL: Supabase from DATABASE_URL, or the SQLite file."""
    url = os.getenv("DATABASE_URL")
    if url:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return f"sqlite:///{db_path()}"


@cache
def engine_for(url: str) -> Engine:
    """Make the engine for a URL once, with our schema and a small pool on Postgres."""
    if url.startswith("sqlite"):
        return create_engine(url)
    return create_engine(
        url,
        # the transaction pooler can't keep prepared statements between transactions
        connect_args={"options": f"-c search_path={SCHEMA}", "prepare_threshold": None},
        pool_size=POOL_SIZE,
        max_overflow=0,
        pool_timeout=POOL_WAIT,
        pool_pre_ping=True,  # the pooler closes idle connections
        pool_recycle=300,
    )


def engine() -> Engine:
    """Return the engine for the database in the environment."""
    return engine_for(database_url())


def get_db() -> Iterator[Connection]:
    """Give a request a connection and commit its changes."""
    with engine().connect() as db:
        yield db
        db.commit()


Db = Annotated[Connection, Depends(get_db)]


def record(db: Connection, kind: str, record_id: str) -> Any:
    """Return one stored record, such as a policy or a customer."""
    data = db.execute(
        select(records.c.data).where(
            records.c.kind == kind, records.c.record_id == record_id
        )
    ).scalar()
    return json.loads(data) if data else None
