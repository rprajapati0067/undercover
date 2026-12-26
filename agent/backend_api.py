"""The agent's client for the UnderCover backend."""

import os
from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"


class BackendError(Exception):
    """The backend refused a request, with its reason."""


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend with the agent's API key and return its JSON, raising
    BackendError on a refusal. The key is read now, so a process that loads .env
    after it starts still sends it."""
    key = {"X-API-Key": os.getenv("UNDERCOVER_API_KEY", "")}
    with backend() as client:
        response = client.request(method, path, json=body, headers=key)
    if response.is_client_error:
        raise BackendError(response.json()["detail"])
    response.raise_for_status()
    return response.json()
