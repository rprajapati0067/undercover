"""Getting an AgentCore app ready on its first request, shared by the claim agent and
the Copilot: on Runtime, the credentials it needs come from AgentCore Identity, which
can only be asked while handling a request."""

import os
import random
import re
from collections.abc import Callable, Collection

from bedrock_agentcore.identity.auth import requires_api_key
from pydantic import ValidationError

CREDENTIAL = re.compile(r"^AGENTCORE_CREDENTIAL_(.+)_NAME$")


def credentials() -> dict[str, str]:
    """The settings the deployment fetches from AgentCore Identity: each setting's
    name, with the name of its credential provider."""
    return {
        found[1]: value
        for name, value in os.environ.items()
        if (found := CREDENTIAL.match(name))
    }


def on_runtime() -> bool:
    """Whether the app runs on AgentCore Runtime, which gives it its credentials."""
    return bool(credentials())


def fetch(provider: str) -> str:
    """Fetch one credential's value from AgentCore Identity, while handling a request,
    whose token Identity needs."""
    return requires_api_key(provider_name=provider)(lambda api_key: api_key)()


def fetch_credentials(
    fetcher: Callable[[str], str], only: Collection[str] | None = None
) -> None:
    """On Runtime, reseed the random numbers, since every session starts from one
    snapshot, and set each credential the app needs from AgentCore Identity: all of
    them, or only those named."""
    random.seed()
    for name, provider in credentials().items():
        if only is None or name in only:
            os.environ[name] = fetcher(provider)


def what_is_wrong(error: ValidationError) -> str:
    """A payload's problems in one line."""
    return "; ".join(
        f"{'.'.join(str(part) for part in problem['loc'][1:]) or 'operation'}: "
        f"{problem['msg']}"
        for problem in error.errors()
    )
