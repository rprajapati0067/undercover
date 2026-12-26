from conftest import DANA


def test_get_policy(client):
    found = client.get("/api/policies/POL-2901").json()
    assert found["policy"]["customer_id"] == "CUS-3901"
    assert found["plan"]["plan"] == found["policy"]["plan"]
    assert "deductible_applies_to" in found["plan"]
    assert client.get("/api/policies/POL-0000").status_code == 404


def test_get_claim_history_gives_only_the_earlier_claims(client):
    claim = client.get("/api/claims/CLM-1001").json()
    history = client.get(
        f"/api/customers/{claim['claim']['customer_id']}/claims"
    ).json()
    assert history["previous_claims"] == claim["customer"]["previous_claims"]
    assert set(history) == {"customer_id", "customer_since", "previous_claims"}
    assert client.get("/api/customers/CUS-0000/claims").status_code == 404


def test_search_documents_finds_sections_with_every_word(client):
    found = client.get("/api/documents/search", params={"query": "unattended"}).json()
    assert found
    assert {f["document"] for f in found} <= {"wording", "manual"}
    for section in found:
        text = client.get(
            f"/api/documents/{section['document']}/sections/{section['number']}"
        ).json()
        assert "unattended" in f"{text['title']} {text['text']}".lower()
        assert "unattended" in section["excerpt"].lower()
    narrower = client.get(
        "/api/documents/search", params={"query": "unattended beach"}
    ).json()
    assert len(narrower) <= len(found)
    nothing = client.get("/api/documents/search", params={"query": "zzzqqq"})
    assert nothing.json() == []
    assert client.get("/api/documents/search", params={"query": " "}).status_code == 422


def test_the_new_reads_need_the_agents_key(client):
    for path in (
        "/api/policies/POL-2901",
        "/api/customers/CUS-3901/claims",
        "/api/documents/search?query=watch",
    ):
        assert client.get(path, headers={"X-API-Key": "", **DANA}).status_code == 401
