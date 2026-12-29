"""The agent's client for the UnderCover backend."""

import os
from typing import Any

import httpx

BACKEND_URL = "http://127.0.0.1:8000"  # unless UNDERCOVER_API names the app


class BackendError(Exception):
    """The backend refused a request, with its reason."""


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend, at UNDERCOVER_API when it's set."""
    return httpx.Client(base_url=os.getenv("UNDERCOVER_API") or BACKEND_URL, timeout=30)


def call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    sign_in: str | None = None,
) -> Any:
    """Call the backend and return its JSON, raising BackendError on a refusal: with
    the agent's API key, or for the Copilot with the handler's sign-in and no key.
    The key is read now, so a process that loads .env after it starts still sends
    it."""
    if sign_in is None:
        headers = {"X-API-Key": os.getenv("UNDERCOVER_API_KEY", "")}
    else:
        headers = {"Authorization": f"Bearer {sign_in}"}
    with backend() as client:
        response = client.request(method, path, json=body, headers=headers)
    if response.is_client_error:
        raise BackendError(response.json()["detail"])
    response.raise_for_status()
    return response.json()
