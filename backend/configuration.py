"""The claim agent's configuration in versions, the models allowed and the settings."""

import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, insert, select

from backend.agent_service import MAX_AGENTS
from backend.auth import Senior
from backend.db import Db, claims, configurations, current, now, runs, settings
from backend.diff import diff

router = APIRouter(prefix="/api")
DATA = Path(__file__).parent.parent / "data"
NO_EFFORT = "default"  # what we record when a model gets no reasoning effort


class Objectives(BaseModel):
    accuracy: float = Field(ge=0, le=1)
    grade: float = Field(ge=0, le=3)


class Margins(BaseModel):
    accuracy: float = Field(ge=0, le=1)
    grade: float = Field(ge=0, le=3)
    cost_per_claim: float = Field(ge=0)
    seconds_per_claim: float = Field(ge=0)


class Settings(BaseModel):
    approval_limit: float = Field(gt=0)
    objectives: Objectives
    noise: Margins
    tolerance: Margins
    spending_limit: float = Field(gt=0)
    claim_agents: int = Field(ge=1, le=MAX_AGENTS)


def model_name() -> str | None:
    """The one model the whole platform runs on, from MODEL_NAME, or None."""
    return os.getenv("MODEL_NAME") or None


def models_allowed() -> list[dict[str, Any]]:
    """The models the claim agent may use, with their efforts and prices."""
    name = model_name()
    if name:
        return [
            {
                "model": name,
                "reasoning_efforts": [NO_EFFORT],
                "input_price": 0.0,
                "output_price": 0.0,
            }
        ]
    return json.loads((DATA / "models.json").read_text(encoding="utf-8"))


def effective(config: dict[str, Any]) -> dict[str, Any]:
    """A version as the claim agent runs it: on MODEL_NAME, if set, with no effort."""
    name = model_name()
    return config | {"model": name, "reasoning_effort": NO_EFFORT} if name else config


def current_version(db: Connection) -> int:
    """The version of the configuration in use."""
    found = select(current.c.version).where(current.c.name == "configuration")
    return db.execute(found).scalar_one()


def configuration(db: Connection, version: int) -> dict[str, Any]:
    """One version of the configuration, as recorded, or 404."""
    row = (
        db.execute(select(configurations).where(configurations.c.version == version))
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, f"No version {version} of the configuration")
    return dict(row)


def current_settings(db: Connection) -> dict[str, Any]:
    """The settings in force, with who changed them last and when."""
    newest = select(settings).order_by(settings.c.settings_id.desc()).limit(1)
    row = db.execute(newest).mappings().one()
    return json.loads(row["data"]) | {
        "settings_id": row["settings_id"],
        "changed_by": row["changed_by"],
        "changed_at": row["changed_at"],
    }


def approval_limit(db: Connection) -> float:
    """The payout above which a handler must sign off."""
    return current_settings(db)["approval_limit"]


def version_rows(db: Connection) -> list[dict[str, Any]]:
    """Every version, oldest first."""
    found = select(configurations).order_by(configurations.c.version)
    return [dict(row) for row in db.execute(found).mappings()]


@router.get("/configurations", operation_id="list_configurations")
def list_configurations(db: Db) -> dict[str, Any]:
    """List the configuration's versions, newest first, each with what it changed."""
    rows = version_rows(db)
    versions = []
    for before, row in zip([None, *rows], rows, strict=False):
        versions.append(
            row
            | {
                "diff": diff(
                    before["instructions"] if before else "", row["instructions"]
                ),
                "model_before": before["model"] if before else None,
                "reasoning_effort_before": before["reasoning_effort"]
                if before
                else None,
            }
        )
    return {
        "current": current_version(db),
        "model_name": model_name(),
        "versions": versions[::-1],
    }


@router.get("/claims/{claim_id}/configuration", operation_id="get_claim_configuration")
def get_claim_configuration(claim_id: str, db: Db) -> dict[str, Any]:
    """Get the configuration a claim is worked with: its run's or the current one."""
    run_id = db.execute(
        select(claims.c.run_id).where(claims.c.claim_id == claim_id)
    ).first()
    if run_id is None:
        raise HTTPException(404, f"No claim {claim_id}")
    version = None
    if run_id[0] is not None:
        found = select(runs.c.version).where(runs.c.run_id == run_id[0])
        version = db.execute(found).scalar()
    config = effective(configuration(db, version or current_version(db)))
    return {
        k: config[k] for k in ("version", "instructions", "model", "reasoning_effort")
    }


@router.get("/settings", operation_id="get_settings")
def get_settings(db: Db) -> dict[str, Any]:
    """Get the platform's settings and the models the claim agent may use."""
    return current_settings(db) | {"models_allowed": models_allowed()}


@router.put("/settings", operation_id="change_settings")
def change_settings(body: Settings, handler: Senior, db: Db) -> dict[str, Any]:
    """Change the platform's settings, recording who changed them and when."""
    db.execute(
        insert(settings).values(
            data=body.model_dump_json(),
            changed_by=handler["handler_id"],
            changed_at=now(),
        )
    )
    return get_settings(db)
