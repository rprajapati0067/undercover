"""Where the agent saves its progress: Supabase with DATABASE_URL, else memory."""

import os
from functools import cache

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = "undercover"
POOL_SIZE = 4


@cache
def checkpointer() -> BaseCheckpointSaver:
    """Return this process's checkpointer, creating its tables the first time."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return InMemorySaver()
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_SIZE,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
        check=ConnectionPool.check_connection,
        open=True,
    )
    with pool.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()
    return saver
