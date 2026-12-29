"""Handlers' sign-ins: Supabase Auth tokens, checked with the project's public keys."""

import json
import os
import secrets
from functools import cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from backend.db import Db, records

AUDIENCE = "authenticated"
KEY_HEADER = "X-API-Key"
ALGORITHMS = ["ES256", "RS256"]
bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


@cache
def keys(supabase_url: str) -> jwt.PyJWKClient:
    """Return a client for the project's public keys, made once."""
    return jwt.PyJWKClient(f"{supabase_url}/auth/v1/.well-known/jwks.json")


def signing_key(token: str) -> Any:
    """Return the public key that signed a token, from VITE_SUPABASE_URL."""
    supabase_url = os.getenv("VITE_SUPABASE_URL", "")
    return keys(supabase_url).get_signing_key_from_jwt(token).key


def handler_by_email(db: Db, email: str) -> dict[str, Any] | None:
    """Return the handler with this email address, or None."""
    rows = db.execute(select(records.c.data).where(records.c.kind == "handlers"))
    handlers = [json.loads(data) for data in rows.scalars()]
    return next((h for h in handlers if h["email"].lower() == email.lower()), None)


def signed_in(db: Db, credentials: Credentials) -> dict[str, Any]:
    """Return the signed-in handler, or refuse the request with 401."""
    if credentials is None:
        raise HTTPException(401, "Sign in to do this")
    token = credentials.credentials
    try:
        claims = jwt.decode(
            token, signing_key(token), algorithms=ALGORITHMS, audience=AUDIENCE
        )
    except jwt.PyJWTError as error:
        raise HTTPException(401, "Your sign-in isn't valid. Sign in again") from error
    handler = handler_by_email(db, claims.get("email", ""))
    if handler is None:
        raise HTTPException(401, "You aren't one of our claims handlers")
    return handler


SignedIn = Annotated[dict[str, Any], Depends(signed_in)]


def sign_in_token(credentials: Credentials, _: SignedIn) -> str:
    """The signed-in handler's own sign-in, which the app passes to the Copilot."""
    if credentials is None:  # signed_in has refused this already
        raise HTTPException(401, "Sign in to do this")
    return credentials.credentials


SignIn = Annotated[str, Depends(sign_in_token)]


def senior(handler: SignedIn) -> dict[str, Any]:
    """Return the signed-in handler if they can approve payouts over the limit."""
    if not handler["can_approve_over_limit"]:
        raise HTTPException(
            403,
            f"{handler['name']} can't do this: only a handler who can approve "
            "payouts over the limit can",
        )
    return handler


Senior = Annotated[dict[str, Any], Depends(senior)]


def has_agent_key(request: Request) -> bool:
    """Whether a request carries the agent's API key; never, with no key set."""
    expected = os.getenv("UNDERCOVER_API_KEY", "")
    given = request.headers.get(KEY_HEADER, "")
    return bool(expected) and secrets.compare_digest(given.encode(), expected.encode())


def agent_key(request: Request) -> None:
    """Refuse a request without the agent's API key with 401."""
    if not has_agent_key(request):
        raise HTTPException(401, "This needs the agent's API key")


def key_or_handler(request: Request, db: Db, credentials: Credentials) -> None:
    """Accept the agent's API key or a signed-in handler, and refuse the rest."""
    if not has_agent_key(request):
        signed_in(db, credentials)


# Route guards that read the request itself, so no API operation gains an input
AgentKey = Depends(agent_key)
KeyOrHandler = Depends(key_or_handler)
HandlerOnly = Depends(signed_in)
