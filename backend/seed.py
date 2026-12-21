"""Rebuild the database from UnderCover's records in data/."""

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from backend.db import SCHEMA, connect, db_path

DATA = Path(__file__).parent.parent / "data"
RECORDS = {
    "policies": "policy_id",
    "customers": "customer_id",
    "handlers": "handler_id",
}


def load(name: str) -> Any:
    """Read one of the JSON files in data/."""
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def seed() -> None:
    """Replace everything in the database with the records in data/."""
    with closing(connect()) as db:
        db.executescript(SCHEMA)
        rows = [
            (kind, item[key], json.dumps(item))
            for kind, key in RECORDS.items()
            for item in load(kind)
        ]
        rows.append(("plans", "all", json.dumps(load("plans"))))
        rows.append(("company", "company", json.dumps(load("company"))))
        db.executemany("INSERT INTO records VALUES (?, ?, ?)", rows)
        db.executemany(
            "INSERT INTO claims (claim_id, position, data) VALUES (?, ?, ?)",
            [
                (claim["claim_id"], position, json.dumps(claim))
                for position, claim in enumerate(load("claims"))
            ],
        )
        db.commit()


if __name__ == "__main__":
    seed()
    print(f"Seeded {db_path()}")
