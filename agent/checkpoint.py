"""Where the agent saves its progress: Supabase with DATABASE_URL, else memory."""

import os
from functools import cache

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = "undercover"
POOL_SIZE = 4


def check(connection: Connection) -> None:
    """Check a pooled connection still works; the pooler is slow with empty queries."""
    connection.execute("SELECT 1")


@cache
def checkpointer() -> BaseCheckpointSaver:
    """Return this process's checkpointer, creating its tables the first time."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return InMemorySaver()
    pool = ConnectionPool(
        url,
        min_size=2,  # opening a connection to Supabase takes seconds
        max_size=POOL_SIZE,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
        check=check,
        open=True,
    )
    with pool.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()
    return saver
