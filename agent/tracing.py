"""Tracing in Langfuse, when its keys are in the environment."""

import os

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from langfuse import get_client
from langfuse.langchain import CallbackHandler


def enabled() -> bool:
    """True when the Langfuse keys are set."""
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY"))


round_of_run: dict[int, int] = {}  # a round's evaluations, tagged with their round


def handlers() -> list[BaseCallbackHandler]:
    """The callbacks that trace a run in Langfuse."""
    return [CallbackHandler()]


def thread_config(
    thread_id: str, recursion_limit: int, run_id: int | None
) -> RunnableConfig:
    """Return the config for a thread, traced in a Langfuse session of its own and
    tagged with its run."""
    config = RunnableConfig(
        configurable={"thread_id": thread_id}, recursion_limit=recursion_limit
    )
    if enabled():
        config["callbacks"] = handlers()
        tags = [] if run_id is None else [f"run-{run_id}"]
        if run_id in round_of_run:
            tags.append(f"round-{round_of_run[run_id]}")
        config["metadata"] = {"langfuse_session_id": thread_id, "langfuse_tags": tags}
    return config


def flush() -> None:
    """Send any traces still waiting to Langfuse."""
    if enabled():
        get_client().flush()
