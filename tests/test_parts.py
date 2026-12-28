"""Checks for the smaller parts: comparison, Razorpay format, history, report and dashboard."""
import json

import pytest
import razorpay
import requests
from fastapi.testclient import TestClient

from paylimbo.compare import compare
from paylimbo.gateway import RAZORPAY_KEY, WEBHOOK_SECRET, sign
from paylimbo.history import History, changes
from paylimbo.net import http
from paylimbo.report import make_report
from paylimbo.server import create_dashboard


@pytest.mark.parametrize("bank, shop, screen, expected", [
    ([499], [("paid", 1)], "paid", []),
    ([499], [("cancelled", 0)], "pending", ["money_no_order"]),
    ([499, 499], [("paid", 1)], "paid", ["charged_twice"]),
    ([499], [("paid", 2)], "paid", ["shipped_twice"]),
    ([], [("paid", 1)], "paid", ["order_no_money"]),
    ([499], [("paid", 0)], "paid", ["paid_not_shipped"]),
    ([499], [("paid", 1)], "failed", ["wrong_message"]),
    ([], [("cancelled", 0)], "paid", ["wrong_message"]),
])
def test_three_way_comparison(bank, shop, screen, expected):
    debits = [{"kind": "debit", "amount": a} for a in bank]
    orders = [{"status": s, "shipments": n, "amount": 499} for s, n in shop]
    assert [kind for kind, _ in compare(499, debits, orders, screen)] == expected


@pytest.fixture
def client(rzp):
    """Razorpay's own library, talking straight to the fake gateway."""
    rzp.gateway.reset()
    session = requests.Session()
    session.trust_env = False
    return razorpay.Client(session=session, auth=RAZORPAY_KEY, base_url=rzp.wire.targets["bank"])


def test_razorpay_library_accepts_the_fake_gateway(rzp, client):
    order = client.order.create({"amount": 49900, "currency": "INR", "receipt": "r1"})
    assert order["id"].startswith("order_") and order["status"] == "created" and order["amount_due"] == 49900
    proof = http.post(f"{rzp.wire.targets['bank']}/v1/phone/pay/{order['id']}").json()
    client.utility.verify_payment_signature(proof)               # raises an error if the signature is wrong
    assert client.order.fetch(order["id"])["status"] == "paid"
    payment = client.order.payments(order["id"])["items"][0]
    assert (payment["status"], payment["amount"]) == ("captured", 49900)
    assert client.payment.refund(payment["id"], {"amount": 49900})["entity"] == "refund"
    assert client.payment.fetch(payment["id"])["status"] == "refunded"
    with pytest.raises(razorpay.errors.BadRequestError):         # a second refund is refused
        client.payment.refund(payment["id"], {"amount": 49900})


def test_razorpay_webhook_signature_and_shape(rzp, client):
    pay = {"id": "pay_1", "order_id": "order_1", "rupees": 499, "status": "captured"}
    body = json.dumps(rzp.gateway.webhook_body(pay))
    client.utility.verify_webhook_signature(body, sign(body.encode()), WEBHOOK_SECRET)
    entity = json.loads(body)["payload"]["payment"]["entity"]
    assert (entity["id"], entity["order_id"], entity["amount"]) == ("pay_1", "order_1", 49900)


def test_wrong_razorpay_key_is_refused(rzp):
    reply = http.post(rzp.wire.targets["bank"] + "/v1/orders", auth=("x", "y"), json={"amount": 100, "currency": "INR"})
    assert reply.status_code == 401


def test_history_reports_what_was_fixed(upi, tmp_path):
    history = History(tmp_path / "h.db")
    history.save(upi.run_all(["unsigned"]))
    second = history.get(history.save(upi.run_all([])))
    assert second["changes"] == {"fixed": ["Order without payment (Bank tells shop “paid”)"], "new": []}
    assert [r["failed"] for r in history.recent()] == [0, 2]
    assert changes(second, second) == {"fixed": [], "new": []}


def test_report_is_one_safe_file(upi):
    result = upi.run_all(["unsigned"])
    result["cases"][0]["screen"] = "</script><script>alert(1)</script>"
    page = make_report(result)
    assert "alert(1)</script>" not in page and "Order without payment" in page and "@font-face" not in page


def test_dashboard_runs_a_test_and_saves_it(upi, tmp_path):
    web = TestClient(create_dashboard([upi], History(tmp_path / "h.db")))
    assert web.post("/api/run", json={"shop": "nope"}).status_code == 400
    assert web.post("/api/run", json={"shop": "upi", "bugs": ["unsigned"]}).status_code == 200
    while (status := web.get("/api/status").json())["running"]:
        pass
    assert status["error"] is None
    run = web.get(f"/api/runs/{status['run_id']}").json()
    assert run["summary"]["failed"] == 2 and run["bugs"] == ["Believes fake messages"]
    assert "PayLimbo report" in web.get(f"/api/runs/{status['run_id']}/report").text
    assert web.get("/api/runs/999").status_code == 404
