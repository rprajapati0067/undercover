"""Telling the app that the agent is still working, every minute, while it works."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from agent.backend_api import call

EVERY = 60.0  # seconds between the agent's words to the app


@contextmanager
def heartbeat(path: str, every: float = EVERY) -> Iterator[None]:
    """POST to the app's path every so often until the work inside ends."""
    done = threading.Event()

    def tell() -> None:
        while not done.wait(every):
            call("POST", path)

    ticker = threading.Thread(target=tell, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        done.set()
        ticker.join()
