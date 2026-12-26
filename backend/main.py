"""The UnderCover backend."""

import copy
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from mangum import Mangum
from sqlalchemy import inspect, select
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_404_NOT_FOUND
from starlette.types import Scope

from backend import (
    agent_service,
    claims,
    configuration,
    documents,
    evaluations,
    improvement,
    runs,
)
from backend.auth import HandlerOnly, KeyOrHandler, SignedIn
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
app.include_router(claims.records_router)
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


AGENT_OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "search_documents",
    "read_section",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}  # the claim agent's operations, which the Gateway makes its tools from


@app.get(
    "/api/agent/openapi.json", operation_id="get_agent_api", dependencies=[KeyOrHandler]
)
def get_agent_api() -> dict[str, Any]:
    """Get the OpenAPI document of the claim agent's operations."""
    document = copy.deepcopy(app.openapi())
    paths = {
        path: {
            method: operation
            for method, operation in operations.items()
            if operation["operationId"] in AGENT_OPERATIONS
        }
        for path, operations in document["paths"].items()
    }
    for operations in paths.values():
        for operation in operations.values():
            operation.pop("security", None)  # the Gateway sends the key, not a token
    document["components"].pop("securitySchemes", None)
    document["info"]["title"] = "UnderCover for the claim agent"
    document["paths"] = {path: ops for path, ops in paths.items() if ops}
    return document


DASHBOARD = Path(__file__).parent.parent / "dashboard" / "dist"  # npm run build


class Dashboard(StaticFiles):
    """The dashboard's build: each file at its own path, and index.html for any
    other path outside /api/, so a page loads on a refresh. An unknown /api/ path
    gets the API's 404, as does every path when there is no build."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Serve a file of the build, or index.html in its place."""
        if path == "api" or path.startswith("api/"):
            raise HTTPException(HTTP_404_NOT_FOUND)
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTP_404_NOT_FOUND:
                raise
            return await super().get_response("index.html", scope)


# After every API route, so the dashboard never hides one
app.mount("/", Dashboard(directory=DASHBOARD, html=True, check_dir=False))

# For AWS Lambda; with no startup hook, nothing seeds the database there
handler = Mangum(app, lifespan="off")
