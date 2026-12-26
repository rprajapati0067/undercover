import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from backend import auth
from conftest import DANA, EMAILS, KEY_ONLY, MARCUS, token

OTHER_KEY = ec.generate_private_key(ec.SECP256R1())
HANDLER_ACTIONS = [
    ("/api/dispatches", {"concurrency": 3}),
    ("/api/evaluations", {"concurrency": 3, "set_name": "evaluation", "tiny": True}),
    ("/api/claims/CLM-1001/signoff", None),
]


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


BAD_SIGN_INS = {
    "none": KEY_ONLY,
    "not a token": bearer("not-a-token"),
    "another key": bearer(token(EMAILS["dana"], key=OTHER_KEY)),
    "expired": bearer(token(EMAILS["dana"], exp=time.time() - 60)),
    "wrong audience": bearer(token(EMAILS["dana"], aud="anon")),
    "unknown email": bearer(token("someone@example.com")),
}


@pytest.mark.parametrize(("path", "body"), HANDLER_ACTIONS)
@pytest.mark.parametrize("sign_in", BAD_SIGN_INS)
def test_every_handler_action_needs_a_valid_sign_in(client, path, body, sign_in):
    response = client.post(path, json=body, headers=BAD_SIGN_INS[sign_in])
    assert response.status_code == 401


def test_the_signed_in_handler(client):
    me = client.get("/api/me", headers=DANA).json()
    assert (me["handler_id"], me["can_approve_over_limit"]) == ("HND-01", True)
    assert client.get("/api/me", headers=KEY_ONLY).status_code == 401


def test_only_dana_can_approve_over_the_limit(client):
    handlers = {h["name"]: h for h in client.get("/api/handlers").json()}
    assert handlers["Dana Whitfield"]["can_approve_over_limit"] is True
    assert handlers["Marcus Oyelaran"]["can_approve_over_limit"] is False
    assert handlers["Priya Raman"]["can_approve_over_limit"] is False


def test_marcus_cant_sign_off_over_the_limit(client, new_run):
    client.post(
        "/api/claims/CLM-1001/start", json={"run_id": new_run(), "thread_id": "t"}
    )
    client.post(
        "/api/claims/CLM-1001/decision",
        json={"decision": "approve", "payout": 1500, "reason": "Ok.", "section": "3"},
    )
    response = client.post("/api/claims/CLM-1001/signoff", headers=MARCUS)
    assert response.status_code == 403
    assert "Marcus Oyelaran can't" in response.json()["detail"]
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["signed_off_by"]) == ("awaiting_signoff", None)


def test_the_public_keys_come_from_the_supabase_project():
    auth.keys.cache_clear()
    client = auth.keys("https://project.supabase.co")
    assert client.uri == "https://project.supabase.co/auth/v1/.well-known/jwks.json"
