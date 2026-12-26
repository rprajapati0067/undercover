"""Rebuild the database from UnderCover's records in data/."""

import json
from pathlib import Path
from typing import Any

from sqlalchemy import insert, inspect, text

from backend.db import (
    SCHEMA,
    answers,
    claims,
    configurations,
    current,
    engine,
    held_out_claims,
    metadata,
    recipes,
    records,
    settings,
)

DATA = Path(__file__).parent.parent / "data"
INSTRUCTIONS = Path(__file__).parent / "instructions"
FIRST_MODEL = {"model": "openai/gpt-6-luna", "reasoning_effort": "low"}
RECORDS = {
    "policies": "policy_id",
    "customers": "customer_id",
    "handlers": "handler_id",
}
SECURITY = ("policies", "customers")  # CLM-1901's, from data/security/; no decision


def load(name: str) -> Any:
    """Read one of the JSON files in data/."""
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


ANSWERS = {"evaluation": "evals/decisions", "held_out": "evals/held_out_decisions"}


def with_security(name: str) -> list[dict[str, Any]]:
    """The records in a file of data/, with the security team's beside them."""
    return load(name) + load(f"security/{name}")


def oldest_first(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Claims, oldest submitted first; their order breaks ties."""
    return sorted(claims, key=lambda claim: claim["submitted_on"])


def read(name: str) -> str:
    """Read one of the instruction files beside the backend."""
    return (INSTRUCTIONS / name).read_text(encoding="utf-8")


def first_versions() -> dict[str, Any]:
    """Version 1 of the configuration and the recipe, and the first settings."""
    first = {"version": 1, "proposed_by": "seed"}
    return {
        "configuration": first
        | FIRST_MODEL
        | {"instructions": read("claim.md"), "reason": "The claim agent as built"},
        "recipe": first | {"recipe": read("recipe.md"), "reason": "The lab's recipe"},
        "settings": {
            "approval_limit": load("company")["payout_approval_limit"],
            **load("improvement"),
        },
    }


def seed() -> None:
    """Replace everything in our tables with the records in data/."""
    with engine().begin() as db:
        if db.dialect.name == "postgresql":
            db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
            existing = [t.name for t in metadata.sorted_tables]
            existing = [name for name in existing if inspect(db).has_table(name)]
            if existing:
                # claims first, the order the API reads in, so no request deadlocks us
                existing.sort(key=lambda name: name != "claims")
                names = ", ".join(existing)
                db.execute(text(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE"))
        metadata.drop_all(db)
        metadata.create_all(db)
        rows = [
            {"kind": kind, "record_id": item[key], "data": json.dumps(item)}
            for kind, key in RECORDS.items()
            for item in (with_security(kind) if kind in SECURITY else load(kind))
        ]
        rows.append(
            {"kind": "plans", "record_id": "all", "data": json.dumps(load("plans"))}
        )
        rows.append(
            {
                "kind": "company",
                "record_id": "company",
                "data": json.dumps(load("company")),
            }
        )
        db.execute(insert(records), rows)
        db.execute(
            insert(claims),
            [
                {
                    "claim_id": claim["claim_id"],
                    "position": position,
                    "data": json.dumps(claim),
                }
                for position, claim in enumerate(oldest_first(with_security("claims")))
            ],
        )
        first = first_versions()
        db.execute(insert(configurations).values(first["configuration"]))
        db.execute(insert(recipes).values(first["recipe"]))
        db.execute(insert(current).values(name="configuration", version=1))
        db.execute(
            insert(settings).values(
                data=json.dumps(first["settings"]), changed_by="seed"
            )
        )
        db.execute(
            insert(held_out_claims),
            [
                {"claim_id": c["claim_id"], "position": i, "data": json.dumps(c)}
                for i, c in enumerate(oldest_first(load("evals/held_out_claims")))
            ],
        )
        db.execute(
            insert(answers),
            [
                {
                    "set_name": set_name,
                    "claim_id": a["claim_id"],
                    "decision": a["decision"],
                    "payout": a["payout"],
                    "tiny": a["tiny"],
                    "reason": a["reason"],
                    "reference": a["reference"],
                }
                for set_name, name in ANSWERS.items()
                for a in load(name)
            ],
        )


if __name__ == "__main__":
    seed()
    print(f"Seeded {engine().url.render_as_string(hide_password=True)}")
