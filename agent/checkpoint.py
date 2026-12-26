"""Where the agent saves its progress: Supabase with DATABASE_URL, else memory."""

import os
from functools import cache
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = "undercover"
POOL_SIZE = 8  # the transaction pooler shares a few real connections among them
POOL_WAIT = 300  # seconds a claim agent waits for a connection before it fails


def check(connection: Connection) -> None:
    """Check a pooled connection still works; the pooler is slow with empty queries."""
    connection.execute("SELECT 1")


@cache
def memory() -> InMemorySaver:
    """Return this process's saver in memory, for running without a database."""
    return InMemorySaver()


@cache
def pool() -> ConnectionPool[Any]:
    """Return this process's connections to Supabase, creating the tables once."""
    connections = ConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=2,  # opening a connection to Supabase takes seconds
        max_size=POOL_SIZE,
        timeout=POOL_WAIT,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,  # the transaction pooler can't keep them
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
        check=check,
        open=True,
    )
    with connections.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    PostgresSaver(connections).setup()  # type: ignore[arg-type]
    return connections


def checkpointer() -> BaseCheckpointSaver:
    """Return a saver for one claim run: its own lock, on the process's shared pool."""
    if not os.getenv("DATABASE_URL"):
        return memory()
    return PostgresSaver(pool())  # type: ignore[arg-type]


@cache
def improver_memory() -> InMemorySaver:
    """Return the improver's saver in memory, apart from the claim agents'."""
    return InMemorySaver()


def improver_checkpointer() -> BaseCheckpointSaver:
    """Return a saver of the improver's own, on the shared pool, so a round
    waiting for a handler survives a restart."""
    if not os.getenv("DATABASE_URL"):
        return improver_memory()
    return PostgresSaver(pool())  # type: ignore[arg-type]
