"""The UnderCover backend."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from sqlalchemy import inspect, select

from backend import (
    agent_service,
    claims,
    configuration,
    documents,
    evaluations,
    improvement,
    runs,
)
from backend.auth import HandlerOnly, SignedIn
from backend.db import Db, engine, records
from backend.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Seed the database on first start."""
    if not inspect(engine()).has_table("claims"):
        seed()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)
app.include_router(claims.router)
app.include_router(documents.router)
app.include_router(runs.router)
app.include_router(agent_service.router)
app.include_router(evaluations.router)
app.include_router(configuration.router)
app.include_router(improvement.router)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/handlers", operation_id="list_handlers", dependencies=[HandlerOnly])
def list_handlers(db: Db) -> list[dict[str, Any]]:
    """List the claims handlers."""
    rows = db.execute(select(records.c.data).where(records.c.kind == "handlers"))
    return [json.loads(data) for data in rows.scalars()]


@app.get("/api/me", operation_id="get_signed_in_handler")
def get_signed_in_handler(handler: SignedIn) -> dict[str, Any]:
    """Get the signed-in handler."""
    return handler
