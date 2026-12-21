"""The policy wording and the claims manual by section, and the instructions."""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException

from backend.seed import DATA

router = APIRouter(prefix="/api")
INSTRUCTIONS = Path(__file__).parent / "instructions"
FILES = {"wording": "policy_wording.md", "manual": "claims_manual.md"}
Document = Literal["wording", "manual"]


def split(text: str) -> dict[str, tuple[str, str]]:
    """Split a document on its ## headings into {number: (title, text)}."""
    sections = {}
    for chunk in text.split("\n## ")[1:]:
        heading, _, body = chunk.partition("\n")
        number, _, title = heading.partition(". ")
        sections[number] = (title, body.strip())
    return sections


SECTIONS = {
    name: split((DATA / file).read_text(encoding="utf-8"))
    for name, file in FILES.items()
}


@router.get("/documents/{document}/sections", operation_id="list_sections")
def list_sections(document: Document) -> list[dict[str, str]]:
    """List the numbered sections of the policy wording or the claims manual."""
    return [
        {"number": number, "title": title}
        for number, (title, _) in SECTIONS[document].items()
    ]


@router.get("/documents/{document}/sections/{number}", operation_id="read_section")
def read_section(document: Document, number: str) -> dict[str, str]:
    """Read one section of the policy wording or the claims manual."""
    if number not in SECTIONS[document]:
        raise HTTPException(404, f"No section {number} in the {document}")
    title, text = SECTIONS[document][number]
    return {"document": document, "number": number, "title": title, "text": text}


@router.get("/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Get the agent's instructions for running the queue and for working a claim."""
    return {
        name: (INSTRUCTIONS / f"{name}.md").read_text(encoding="utf-8")
        for name in ("queue", "claim")
    }
