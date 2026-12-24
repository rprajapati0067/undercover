"""Tracing in Langfuse, when its keys are in the environment."""

import os

from langchain_core.runnables import RunnableConfig
from langfuse import get_client
from langfuse.langchain import CallbackHandler


def enabled() -> bool:
    """True when the Langfuse keys are set."""
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY"))


def thread_config(
    thread_id: str, recursion_limit: int, run_id: int | None
) -> RunnableConfig:
    """Return the config for a thread, traced in a Langfuse session of its own and
    tagged with its run."""
    config = RunnableConfig(
        configurable={"thread_id": thread_id}, recursion_limit=recursion_limit
    )
    if enabled():
        config["callbacks"] = [CallbackHandler()]
        tags = [] if run_id is None else [f"run-{run_id}"]
        config["metadata"] = {"langfuse_session_id": thread_id, "langfuse_tags": tags}
    return config


def flush() -> None:
    """Send any traces still waiting to Langfuse."""
    if enabled():
        get_client().flush()
