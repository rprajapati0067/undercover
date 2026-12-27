"""UnderCover's context layer: an MCP server over data governance's files in context/,
every tool read-only, every answer naming the file it came from and its source."""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from mangum import Mangum
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

FOLDER = Path(__file__).parent
DOCUMENTS = {"policy_wording": "policy_wording.md", "claims_manual": "claims_manual.md"}
HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)
MATCHES = 10  # sections a search returns at most
EXCERPT = 300  # characters around the first match
PORT = 8006
Document = Literal["policy_wording", "claims_manual"]
Record = Literal["claim", "policy", "previous_claim"]
Plan = Literal["economy", "premium", "first"]


def read(name: str) -> str:
    """One of the context files' text."""
    return (FOLDER / name).read_text(encoding="utf-8")


def front_matter(text: str) -> tuple[dict[str, Any], str]:
    """A document's front matter (its source and version) and the rest of it."""
    _, matter, body = text.split("---\n", 2)
    return yaml.safe_load(matter), body


def split(body: str) -> dict[int, dict[str, str]]:
    """A document's sections by number, each with its title and text."""
    headings = list(HEADING.finditer(body))
    ends = [h.start() for h in headings[1:]] + [len(body)]
    return {
        int(h[1]): {"title": h[2], "text": body[h.end() : end].strip()}
        for h, end in zip(headings, ends, strict=True)
    }


YAML = {
    name: yaml.safe_load(read(f"{name}.yaml"))
    for name in (
        "data_dictionary",
        "glossary",
        "plans",
        "claim_rules",
        "reference_data",
    )
}
MATTER = {document: front_matter(read(file)) for document, file in DOCUMENTS.items()}
SECTIONS = {document: split(body) for document, (_, body) in MATTER.items()}


def answer(file: str, **found: Any) -> dict[str, Any]:
    """An answer with the file it came from and that file's source."""
    if file in DOCUMENTS.values():
        document = next(d for d, f in DOCUMENTS.items() if f == file)
        source = MATTER[document][0]["source"]
    else:
        source = YAML[file.removesuffix(".yaml")]["source"]
    return found | {"file": file, "source": source}


def words(query: str) -> list[str]:
    """The words of a query, refusing an empty one."""
    found = query.lower().split()
    if not found:
        raise ValueError("Give at least one word to search for")
    return found


def lookup_term(term: str) -> dict[str, Any]:
    """Look up a term the policy wording defines, with the sections it comes from."""
    terms = YAML["glossary"]["terms"]
    for entry in terms:
        if entry["term"].lower() == term.strip().lower():
            return answer("glossary.yaml", **entry)
    return answer(
        "glossary.yaml",
        unknown_term=term,
        terms_defined=[entry["term"] for entry in terms],
    )


def describe_fields(record: Record) -> dict[str, Any]:
    """Describe the fields of a claim, a policy or a previous claim."""
    found = next(r for r in YAML["data_dictionary"]["records"] if r["record"] == record)
    return answer("data_dictionary.yaml", **found)


def get_plan(plan: Plan) -> dict[str, Any]:
    """Get one plan's limits, waiting periods and deductible, and the add-ons."""
    plans = YAML["plans"]
    return answer(
        "plans.yaml",
        plan=next(p for p in plans["plans"] if p["plan"] == plan),
        deductible_applies_to=plans["deductible_applies_to"],
        add_ons=plans["add_ons"],
    )


def get_claim_rules() -> dict[str, Any]:
    """Get the rules claims operations applies to every claim."""
    return answer("claim_rules.yaml", rules=YAML["claim_rules"]["rules"])


def search_reference_data(query: str) -> dict[str, Any]:
    """Find the outside facts (events, places and products) holding every word."""
    wanted = words(query)
    facts = [
        {"topic": topic["topic"], "fact": fact}
        for topic in YAML["reference_data"]["topics"]
        for fact in topic["facts"]
        if all(word in fact.lower() for word in wanted)
    ]
    return answer("reference_data.yaml", query=query, facts=facts)


def excerpt(text: str, word: str) -> str:
    """A short piece of a section's text around the first place a word appears."""
    start = max(text.lower().find(word) - EXCERPT // 3, 0)
    return text[start : start + EXCERPT].strip()


def search_documents(query: str) -> dict[str, Any]:
    """Find the sections of the wording and the manual that hold every word asked."""
    wanted = words(query)
    found = [
        answer(
            DOCUMENTS[document],
            document=document,
            number=number,
            title=section["title"],
            excerpt=excerpt(section["text"], wanted[0]),
        )
        for document, sections in SECTIONS.items()
        for number, section in sections.items()
        if all(w in f"{section['title']}\n{section['text']}".lower() for w in wanted)
    ]
    return {"query": query, "sections": found[:MATCHES]}


def read_section(document: Document, number: int) -> dict[str, Any]:
    """Read one numbered section of the policy wording or the claims manual."""
    if number not in SECTIONS[document]:
        raise ValueError(f"No section {number} in the {document}")
    section = SECTIONS[document][number]
    return answer(DOCUMENTS[document], document=document, number=number, **section)


TOOLS = [
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
]


def build_server(on_lambda: bool = False) -> FastMCP:
    """The context layer's MCP server, stateless and answering in JSON. On Lambda,
    the Function URL's host isn't 127.0.0.1 and its IAM auth guards the server, so
    DNS rebinding protection is off there."""
    security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=False)
        if on_lambda
        else None
    )
    server = FastMCP(
        "UnderCover context",
        stateless_http=True,
        json_response=True,
        port=PORT,
        transport_security=security,
    )
    for function in TOOLS:
        server.tool(annotations=ToolAnnotations(readOnlyHint=True))(function)
    return server


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """The Lambda handler: a fresh server for each request, since FastMCP's session
    manager runs only once and Mangum starts and stops the app around each one."""
    app = build_server(on_lambda=True).streamable_http_app()
    return Mangum(app, lifespan="auto")(event, context)
