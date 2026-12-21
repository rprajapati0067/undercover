"""The agent's client for the UnderCover backend."""

from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"


class BackendError(Exception):
    """The backend refused a request, with its reason."""


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the backend and return its JSON, raising BackendError on a refusal."""
    with backend() as client:
        response = client.request(method, path, json=body)
    if response.is_client_error:
        raise BackendError(response.json()["detail"])
    response.raise_for_status()
    return response.json()
