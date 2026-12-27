import inspect
import json
from types import SimpleNamespace
from typing import cast

import pytest
from mangum.types import LambdaContext

from context import server
from context.server import TOOLS, handler

HOST = "example.lambda-url.us-east-1.on.aws"
FILES = {
    "data_dictionary.yaml": "Data governance",
    "glossary.yaml": "Legal",
    "plans.yaml": "Product",
    "claim_rules.yaml": "Head of claims operations",
    "reference_data.yaml": "Claims operations",
    "policy_wording.md": "Legal",
    "claims_manual.md": "Head of claims operations",
}


def named(found: dict, file: str) -> None:
    assert found["file"] == file
    assert found["source"]["owner"] == FILES[file]
    assert set(found["source"]) == {"system", "owner", "reviewed"}


def test_lookup_term_whatever_its_case():
    found = server.lookup_term("UNATTENDED")
    assert found["term"] == "Unattended"
    assert found["sections"]
    named(found, "glossary.yaml")


def test_an_unknown_term_gets_the_terms_the_glossary_defines():
    found = server.lookup_term("teleportation")
    assert found["unknown_term"] == "teleportation"
    assert "Carrier" in found["terms_defined"]
    named(found, "glossary.yaml")


def test_describe_fields():
    for record in ("claim", "policy", "previous_claim"):
        found = server.describe_fields(record)
        assert found["record"] == record
        assert all({"field", "meaning"} <= set(f) for f in found["fields"])
        named(found, "data_dictionary.yaml")
    claim = {f["field"] for f in server.describe_fields("claim")["fields"]}
    assert {"decision.calculation", "decision.decided_by"} <= claim


def test_get_plan():
    found = server.get_plan("economy")
    assert found["plan"]["deductible"] == 100.0
    assert found["deductible_applies_to"] == ["baggage", "emergency_medical"]
    assert len(found["add_ons"]) == 3
    named(found, "plans.yaml")


def test_get_claim_rules():
    found = server.get_claim_rules()
    assert {r["rule"] for r in found["rules"]} >= {"filing_window", "repeat_claims"}
    named(found, "claim_rules.yaml")


def test_search_reference_data_needs_every_word_whatever_its_case():
    found = server.search_reference_data("LISBON strike")
    assert found["facts"]
    assert all("lisbon" in f["fact"].lower() for f in found["facts"])
    assert {f["topic"] for f in found["facts"]} == {"events"}
    named(found, "reference_data.yaml")
    assert server.search_reference_data("lisbon zzzqqq")["facts"] == []


def test_search_documents_names_each_sections_file():
    found = server.search_documents("unattended")["sections"]
    assert [(s["document"], s["number"]) for s in found] == [
        ("policy_wording", 5),
        ("claims_manual", 7),
    ]
    named(found[0], "policy_wording.md")
    named(found[1], "claims_manual.md")
    assert "unattended" in found[0]["excerpt"].lower()
    assert server.search_documents("zzzqqq")["sections"] == []
    with pytest.raises(ValueError, match="at least one word"):
        server.search_documents(" ")


def test_read_section():
    found = server.read_section("claims_manual", 14)
    assert found["title"] == "Records"
    assert found["text"].startswith("Every decision record holds")
    assert "## " not in found["text"]
    named(found, "claims_manual.md")
    with pytest.raises(ValueError, match="No section 99 in the claims_manual"):
        server.read_section("claims_manual", 99)


def test_front_matter_is_never_part_of_a_section():
    first = server.SECTIONS["policy_wording"][1]["text"]
    assert "reviewed:" not in first
    assert server.MATTER["claims_manual"][0]["version"] == "2026.2"
    assert len(server.SECTIONS["claims_manual"]) == 14


def test_every_tool_is_read_only_with_one_line_and_no_optional_inputs():
    tools = server.build_server()._tool_manager.list_tools()
    assert {t.name for t in tools} == {f.__name__ for f in TOOLS}
    for tool in tools:
        assert tool.annotations
        assert tool.annotations.readOnlyHint
        assert "\n" not in tool.description
    for function in TOOLS:
        defaults = inspect.signature(function).parameters.values()
        assert all(p.default is inspect.Parameter.empty for p in defaults)


def event(body: dict) -> dict:
    """An MCP request as a Lambda Function URL sends it to the function."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/mcp",
        "rawQueryString": "",
        "headers": {
            "host": HOST,
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
            "x-forwarded-proto": "https",
        },
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "example",
            "domainName": HOST,
            "domainPrefix": "example",
            "http": {
                "method": "POST",
                "path": "/mcp",
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "test",
            "routeKey": "$default",
            "stage": "$default",
            "time": "27/Dec/2026:12:00:00 +0000",
            "timeEpoch": 1798372800000,
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


def call(method: str, params: dict) -> dict:
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = handler(event(request), cast(LambdaContext, SimpleNamespace()))
    assert response["statusCode"] == 200, response
    return json.loads(response["body"])["result"]


def test_the_lambda_handler_answers_twice_in_one_process():
    listed = call("tools/list", {})
    assert {t["name"] for t in listed["tools"]} == {f.__name__ for f in TOOLS}
    found = call(
        "tools/call", {"name": "lookup_term", "arguments": {"term": "Carrier"}}
    )
    assert not found["isError"]
    assert json.loads(found["content"][0]["text"])["term"] == "Carrier"
