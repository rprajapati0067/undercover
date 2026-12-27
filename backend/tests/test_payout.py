import pytest

from backend.payout import Line, PayoutRequest, work_out_payout
from backend.seed import plans

POLICY = {
    "plan": "premium",
    "add_ons": [],
    "travelers": ["Maya Patel", "Sam Patel", "Ana Patel"],
    "trip": {"trip_cost": 2000.0},
}


def line(amount, kind="item", **extra):
    fields = {"quantity": 1, "nights": 0, "hours": 0.0} | extra
    return Line.model_validate(
        {"description": "Line", "amount": amount, "kind": kind} | fields
    )


def payout(benefit, lines, paid_by_others=0.0, policy=POLICY):
    request = PayoutRequest(benefit=benefit, lines=lines, paid_by_others=paid_by_others)
    return work_out_payout(policy, request, plans())


def test_per_item_limit_and_deductible():
    result = payout("baggage", [line(500.0), line(400.0, quantity=2)])
    assert result["payout"] == 300.0 + 400.0 - 50.0
    assert result["calculation"][0]["step"] == "Line, limited to $300.00"
    assert result["calculation"][-1] == {"step": "Less the deductible", "amount": -50}


def test_electronics_plus_raises_the_item_limit():
    lines = [line(900.0, kind="electronics")]
    assert payout("baggage_delay", lines)["payout"] == 300.0
    plus = POLICY | {"add_ons": ["electronics_plus"]}
    assert payout("trip_delay", lines, policy=plus)["payout"] == 800.0


def test_cash_hotel_and_meals_limits():
    lines = [
        line(80.0, kind="cash"),
        line(60.0, kind="cash"),
        line(1000.0, kind="hotel", nights=1),
        line(500.0, kind="meals_without_receipts", hours=30),
    ]
    result = payout("trip_delay", lines)
    assert [s["amount"] for s in result["calculation"][:3]] == [700.0, 210.0, 100.0]
    assert result["payout"] == 800.0


def test_paid_by_others_and_trip_cost_cap():
    result = payout("trip_cancellation", [line(2600.0, kind="expense")], 100.0)
    assert result["payout"] == 2000.0
    assert result["needs_sign_off"] is True


def test_nothing_left_to_pay():
    result = payout("passport", [line(100.0, kind="expense")], 150.0)
    assert result["payout"] == 0.0
    assert result["calculation"][-1]["step"] == "Nothing is left to pay"


def test_sign_off_follows_the_company_limit():
    assert (
        payout("emergency_medical", [line(1050.0, kind="expense")])["needs_sign_off"]
        is False
    )
    assert (
        payout("emergency_medical", [line(1051.0, kind="expense")])["needs_sign_off"]
        is True
    )


def test_payout_operation(client):
    body = {
        "benefit": "trip_delay",
        "lines": [line(120.0, kind="expense").model_dump()],
        "paid_by_others": 0,
    }
    response = client.post("/api/claims/CLM-1001/payout", json=body)
    assert response.json()["payout"] == 120.0


@pytest.mark.parametrize("field", ["quantity", "nights", "hours"])
def test_every_line_field_is_required(client, field):
    entry = line(120.0, kind="expense").model_dump()
    del entry[field]
    body = {"benefit": "trip_delay", "lines": [entry], "paid_by_others": 0}
    assert client.post("/api/claims/CLM-1001/payout", json=body).status_code == 422
