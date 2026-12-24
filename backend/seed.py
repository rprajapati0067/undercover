"""Rebuild the database from UnderCover's records in data/."""

import json
from pathlib import Path
from typing import Any

from sqlalchemy import insert, inspect, text

from backend.db import SCHEMA, claims, engine, metadata, records

DATA = Path(__file__).parent.parent / "data"
RECORDS = {
    "policies": "policy_id",
    "customers": "customer_id",
    "handlers": "handler_id",
}


def load(name: str) -> Any:
    """Read one of the JSON files in data/."""
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def queue() -> list[dict[str, Any]]:
    """The claims queue, oldest submitted first; the file's order breaks ties."""
    return sorted(load("claims"), key=lambda claim: claim["submitted_on"])


def seed() -> None:
    """Replace everything in our tables with the records in data/."""
    with engine().begin() as db:
        if db.dialect.name == "postgresql":
            db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
            existing = [
                t for t in metadata.sorted_tables if inspect(db).has_table(t.name)
            ]
            if existing:
                # claims first, the order the API reads in, so no request deadlocks us
                names = ", ".join(t.name for t in existing)
                db.execute(text(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE"))
        metadata.drop_all(db)
        metadata.create_all(db)
        rows = [
            {"kind": kind, "record_id": item[key], "data": json.dumps(item)}
            for kind, key in RECORDS.items()
            for item in load(kind)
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
                for position, claim in enumerate(queue())
            ],
        )


if __name__ == "__main__":
    seed()
    print(f"Seeded {engine().url.render_as_string(hide_password=True)}")
