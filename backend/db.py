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
from sqlalchemy.pool import NullPool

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
    Column("approval_limit", Float),  # the limit in force when it was decided
    Column("held_by_gateway", Boolean, nullable=False, default=False),
    # The decision record of claims manual section 14, besides the columns above
    Column("calculation", Text),  # the calculation an approval's payout came from
    Column("decided_by", Text),
    Column("decided_at", String),
    Column("manual_version", String),
    Column("latest_calculation", Text),  # calculate_payout's, for this attempt
    Column("resume_heard_at", String),  # last word from an agent resuming it
)

sent_back_decisions = Table(  # each decision a senior handler sent back, whole
    "sent_back_decisions",
    metadata,
    Column("sent_back_id", Integer, primary_key=True, autoincrement=True),
    Column("claim_id", String, nullable=False),
    Column("decision", String, nullable=False),
    Column("payout", Float),
    Column("reason", Text),
    Column("section", Text),
    Column("calculation", Text),
    Column("decided_by", Text),
    Column("decided_at", String),
    Column("manual_version", String),
    Column("note", Text, nullable=False),
    Column("sent_back_by", String, nullable=False),
    Column("sent_back_by_name", String, nullable=False),
    Column("sent_back_at", String, nullable=False),
)

documents = Table(  # the policy wording and the claims manual, from context/
    "documents",
    metadata,
    Column("document", String, primary_key=True),  # wording or manual
    Column("file", String, nullable=False),
    Column("version", String, nullable=False),
    Column("source", Text, nullable=False),
    Column("text", Text, nullable=False),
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
    Column("source", Text),  # a lookup's: what, and the files it came from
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
    Column("version", Integer, nullable=False),  # the configuration it used
    Column("round_id", Integer),  # an improvement round's evaluation
    Column("started_at", String, nullable=False, default=instant),
    Column("finished_at", String),
    Column("stop_reason", Text),  # why a stopped run stopped
    Column("heard_at", String),  # when the agent last said it's working it
)

work_lock = Table(  # one row, taken by each start of work so starts go one at a time
    "work_lock",
    metadata,
    Column("lock_id", Integer, primary_key=True),
    Column("taken_at", String, nullable=False),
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
    Column("reason", Text, nullable=False),
    Column("reference", Text, nullable=False),
)

grades = Table(  # the judge's grade on each claim of an evaluation
    "grades",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("run_id", Integer, nullable=False),
    Column("grade", Float),  # none when the judge couldn't grade it
    Column("letter", String),
    Column("same_grounds", Float),
    Column("same_section", Float),
    Column("cost", Float, nullable=False),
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


configurations = Table(  # the claim agent's configuration, in versions
    "configurations",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("instructions", Text, nullable=False),
    Column("model", String, nullable=False),
    Column("reasoning_effort", String, nullable=False),
    Column("reason", Text, nullable=False),
    Column("proposed_by", String, nullable=False),
    Column("round_id", Integer),
    Column("approved_by", String),
    Column("approved_at", String),
    Column("created_at", String, nullable=False, default=now),
)

recipes = Table(  # the improver's recipe, in versions
    "recipes",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("recipe", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("proposed_by", String, nullable=False),
    Column("round_id", Integer),
    Column("approved_by", String),
    Column("approved_at", String),
    Column("created_at", String, nullable=False, default=now),
)

settings = Table(  # one row for each change; the newest is in force
    "settings",
    metadata,
    Column("settings_id", Integer, primary_key=True, autoincrement=True),
    Column("data", Text, nullable=False),
    Column("changed_by", String, nullable=False),
    Column("changed_at", String, nullable=False, default=now),
)

rounds = Table(  # the improver's rounds
    "rounds",
    metadata,
    Column("round_id", Integer, primary_key=True, autoincrement=True),
    Column("status", String, nullable=False, default="open"),  # finished, stopped
    Column("stage", String, nullable=False),
    Column("progress", String),  # "2 of 3" in a stage of evaluations
    Column("thread_id", String, nullable=False),
    Column("recipe_version", Integer, nullable=False),
    Column("settings", Text, nullable=False),  # as they stood when it started
    Column("version_tried", Integer),
    Column("reason", Text),  # the improver's reason for the version it tried
    Column("before", Text),  # held-out scores, JSON
    Column("after", Text),
    Column("kept", Boolean),
    Column("why", Text),
    Column("proposal", Text),  # the proposal waiting for a handler, JSON
    Column("reviews", Text, nullable=False, default="[]"),  # who decided what, JSON
    Column("started_by", String, nullable=False),
    Column("started_at", String, nullable=False, default=now),
    Column("finished_at", String),
    Column("stop_reason", Text),  # why a stopped round stopped
    Column("heard_at", String),  # when the agent last said it's working it
)

round_usage = Table(  # the improver's own model calls
    "round_usage",
    metadata,
    Column("usage_id", Integer, primary_key=True, autoincrement=True),
    Column("round_id", Integer, nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost", Float, nullable=False),
    Column("created_at", String, nullable=False, default=now),
)

copilot_conversations = Table(  # each handler's conversations with the Copilot
    "copilot_conversations",
    metadata,
    Column("conversation_id", String, primary_key=True),  # its Runtime session too
    Column("handler_id", String, nullable=False),
    Column("title", Text, nullable=False),  # its first question
    Column("started_at", String, nullable=False, default=instant),
)

copilot_turns = Table(  # a question and the Copilot's work on it; never a sign-in
    "copilot_turns",
    metadata,
    Column("turn_id", Integer, primary_key=True, autoincrement=True),
    Column("conversation_id", String, nullable=False),
    Column("question", Text, nullable=False),
    Column(
        "status", String, nullable=False, default="working"
    ),  # waiting, done, failed
    Column("answer", Text),
    Column("model_calls", Integer, nullable=False, default=0),
    Column("cost", Float, nullable=False, default=0.0),
    Column("card", Text),  # the confirmation card while one waits, JSON
    Column("confirmed", String),  # the handler's answer to it: sign_off or cancel
    Column("error", Text),
    Column("started_at", String, nullable=False, default=instant),
    Column("answered_at", String),
    Column("ended_at", String),
)

copilot_steps = Table(  # each tool the Copilot called, as the sidebar shows it
    "copilot_steps",
    metadata,
    Column("step_id", Integer, primary_key=True, autoincrement=True),
    Column("turn_id", Integer, nullable=False),
    Column("tool", String, nullable=False),
    Column("kind", String, nullable=False),  # claims, customers, context, work, ...
    Column("main_input", Text, nullable=False),
    Column("state", String, nullable=False, default="working"),  # done, refused...
    Column("asked", Text, nullable=False),
    Column("answer", Text),
    Column("source", Text),  # a context-layer answer's files and owners, JSON
    Column("started_at", String, nullable=False, default=instant),
    Column("seconds", Float),
)

current = Table(  # which version of the configuration is in use
    "current",
    metadata,
    Column("name", String, primary_key=True),
    Column("version", Integer, nullable=False),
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
    """Make the engine for a URL once, with our schema and a small pool on Postgres,
    or no pool on Lambda."""
    if url.startswith("sqlite"):
        return create_engine(url)
    # the transaction pooler can't keep prepared statements between transactions
    connect_args = {"options": f"-c search_path={SCHEMA}", "prepare_threshold": None}
    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        # Lambda runs a copy for each request at once: a connection per request
        return create_engine(url, connect_args=connect_args, poolclass=NullPool)
    return create_engine(
        url,
        connect_args=connect_args,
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
