"""The fake bank, with two payment gateways in front of it.

UpiGateway       a simple gateway that sends a UPI request straight to the customer's phone
RazorpayGateway  copies the parts of Razorpay's API that a shop needs, so a shop that uses
                 Razorpay's official library can be tested without changing its code

No real money moves. `statement` is the bank's own record of every debit and refund,
and PayLimbo treats it as the truth about the customer's money.
"""
import hashlib
import hmac
import json
import secrets
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .net import http

# Test values only. They exist nowhere outside PayLimbo.
WEBHOOK_SECRET = "paylimbo-test-secret"
RAZORPAY_KEY = ("rzp_test_paylimbo", "paylimbo-test-key-secret")
WEBHOOK_ATTEMPTS = 3                       # like real gateways, resend if the shop does not answer


def sign(message: bytes, secret: str = WEBHOOK_SECRET) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class Bank:
    """Everything the two gateways share: payments, the statement and webhooks."""

    signature_header = "X-Signature"

    def __init__(self):
        self.lock = threading.Lock()
        self.webhook_url = ""              # filled in by the engine
        self.on_money = lambda kind, amount: None
        self.reset()
        self.app = FastAPI(title="PayLimbo fake gateway")
        self.add_routes(self.app)

    def reset(self):
        with self.lock:
            self.payments = {}
            self.statement = []

    def _capture(self, pay):               # call this while holding the lock
        pay["status"] = "captured"
        self._write("debit", pay)

    def _write(self, kind, pay):
        self.statement.append({"kind": kind, "amount": pay["rupees"], "payment_id": pay["id"],
                               "order_id": pay["order_id"]})

    def _tell_shop(self, pay):
        self.on_money("debit", pay["rupees"])
        body = json.dumps(self.webhook_body(pay)).encode()
        headers = {"Content-Type": "application/json", self.signature_header: sign(body),
                   "X-Razorpay-Event-Id": "evt_" + pay["id"]}
        for _ in range(WEBHOOK_ATTEMPTS):
            if http.post(self.webhook_url, content=body, headers=headers).is_success:
                return

    def fake_webhook(self, order, rupees):
        """What a cheat would send: a convincing message with the wrong signature."""
        pay = {"id": "pay_fake", "order_id": self.gateway_order(order), "rupees": rupees, "status": "captured"}
        body = json.dumps(self.webhook_body(pay)).encode()
        return body, {"Content-Type": "application/json", self.signature_header: "0" * 64}


class UpiGateway(Bank):
    name = "upi"
    pays_before_reply = True               # the request reaches the phone even if the shop is still waiting

    def reset(self):
        super().reset()
        self.by_key = {}                   # idempotency key -> payment id

    def gateway_order(self, order):
        return order["order_id"]

    def approvals(self, order):
        """Addresses the customer's UPI app calls: one for every request showing on the phone."""
        return [f"v1/phone/approve/{p['id']}" for p in list(self.payments.values()) if p["status"] == "pending"]

    def webhook_body(self, pay):
        return {"event": "payment.captured", "payment_id": pay["id"], "order_id": pay["order_id"],
                "amount": pay["rupees"]}

    def add_routes(self, app):
        def public(p):
            return {"id": p["id"], "order_id": p["order_id"], "amount": p["rupees"], "status": p["status"]}

        def find(pid):
            if pid not in self.payments:
                raise HTTPException(404, "No such payment")
            return self.payments[pid]

        @app.post("/v1/payments")
        async def create(request: Request, idempotency_key: str | None = Header(None)):
            b = await request.json()
            with self.lock:
                if idempotency_key in self.by_key:     # same key: same payment, never a second one
                    return public(self.payments[self.by_key[idempotency_key]])
                pid = f"pay_{len(self.payments) + 1}"
                self.payments[pid] = {"id": pid, "order_id": b["order_id"], "customer": b["customer"],
                                      "rupees": b["amount"], "status": "pending"}
                if idempotency_key:
                    self.by_key[idempotency_key] = pid
                return public(self.payments[pid])

        @app.get("/v1/payments")
        def for_order(order_id: str):
            return [public(p) for p in self.payments.values() if p["order_id"] == order_id]

        @app.post("/v1/payments/{pid}/refund")
        def refund(pid: str):
            with self.lock:
                pay = find(pid)
                if pay["status"] != "captured":        # already refunded: do nothing more
                    return public(pay)
                pay["status"] = "refunded"
                self._write("refund", pay)
            self.on_money("refund", pay["rupees"])
            return public(pay)

        @app.post("/v1/phone/approve/{pid}")
        def approve(pid: str):
            """The customer enters their UPI PIN."""
            with self.lock:
                pay = find(pid)
                if pay["status"] != "pending":         # already debited: never debit again
                    return public(pay)
                self._capture(pay)
            self._tell_shop(pay)
            return public(pay)

        @app.get("/v1/phone/waiting")
        def waiting(customer: str):
            return [public(p) for p in self.payments.values()
                    if p["customer"] == customer and p["status"] == "pending"]

        @app.get("/upi")
        def upi_app():
            return FileResponse(Path(__file__).parent / "shops" / "upi.html")


class RazorpayGateway(Bank):
    name = "razorpay"
    pays_before_reply = False              # the customer can only pay once the app knows the order
    signature_header = "X-Razorpay-Signature"

    def reset(self):
        super().reset()
        self.orders = {}

    def gateway_order(self, order):
        return order["razorpay_order_id"]

    def approvals(self, order):
        return [f"v1/phone/pay/{order['razorpay_order_id']}"] if order else []

    def proof(self, order_id, payment_id):
        """What Razorpay's checkout window hands to the shop's app after a payment."""
        return {"razorpay_order_id": order_id, "razorpay_payment_id": payment_id,
                "razorpay_signature": sign(f"{order_id}|{payment_id}".encode(), RAZORPAY_KEY[1])}

    def payment_entity(self, pay):
        paise, refunded = pay["rupees"] * 100, pay["status"] == "refunded"
        return {"id": pay["id"], "entity": "payment", "amount": paise, "currency": "INR",
                "status": pay["status"], "order_id": pay["order_id"], "method": "upi", "captured": True,
                "amount_refunded": paise if refunded else 0, "refund_status": "full" if refunded else None,
                "vpa": "asha@paylimbo", "notes": [], "created_at": int(time.time())}

    def webhook_body(self, pay):
        return {"entity": "event", "account_id": "acc_paylimbo", "event": "payment.captured",
                "contains": ["payment"], "payload": {"payment": {"entity": self.payment_entity(pay)}},
                "created_at": int(time.time())}

    def add_routes(self, app):
        def error(text, status=400):
            return JSONResponse({"error": {"code": "BAD_REQUEST_ERROR", "description": text}}, status)

        def logged_in(who: HTTPBasicCredentials = Depends(HTTPBasic())):
            if (who.username, who.password) != RAZORPAY_KEY:
                raise HTTPException(401, "The api key provided is invalid")

        def order_entity(o):
            paid = o["rupees"] * 100 if o["paid"] else 0
            return {"id": o["id"], "entity": "order", "amount": o["rupees"] * 100, "amount_paid": paid,
                    "amount_due": o["rupees"] * 100 - paid, "currency": "INR", "receipt": o["receipt"],
                    "status": "paid" if o["paid"] else "created", "attempts": int(o["paid"]), "notes": [],
                    "created_at": o["created"]}

        @app.post("/v1/orders", dependencies=[Depends(logged_in)])
        async def create(request: Request):
            b = await request.json()
            if b.get("currency") != "INR" or not isinstance(b.get("amount"), int) or b["amount"] % 100:
                return error("PayLimbo accepts whole rupees in INR, sent as paise.")
            oid = "order_" + secrets.token_hex(7)
            self.orders[oid] = {"id": oid, "rupees": b["amount"] // 100, "receipt": b.get("receipt"),
                                "paid": False, "created": int(time.time())}
            return order_entity(self.orders[oid])

        @app.get("/v1/orders/{oid}", dependencies=[Depends(logged_in)])
        def fetch(oid: str):
            return order_entity(self.orders[oid]) if oid in self.orders else error("The id provided does not exist")

        @app.get("/v1/orders/{oid}/payments", dependencies=[Depends(logged_in)])
        def order_payments(oid: str):
            items = [self.payment_entity(p) for p in self.payments.values() if p["order_id"] == oid]
            return {"entity": "collection", "count": len(items), "items": items}

        @app.get("/v1/payments/{pid}", dependencies=[Depends(logged_in)])
        def payment(pid: str):
            return self.payment_entity(self.payments[pid]) if pid in self.payments else error("The id provided does not exist")

        @app.post("/v1/payments/{pid}/refund", dependencies=[Depends(logged_in)])
        def refund(pid: str):
            with self.lock:
                pay = self.payments.get(pid)
                if pay is None:
                    return error("The id provided does not exist")
                if pay["status"] == "refunded":
                    return error("The payment has been fully refunded already")
                pay["status"] = "refunded"
                self._write("refund", pay)
            self.on_money("refund", pay["rupees"])
            return {"id": "rfnd_" + pid[4:], "entity": "refund", "amount": pay["rupees"] * 100,
                    "currency": "INR", "payment_id": pid, "status": "processed", "created_at": int(time.time())}

        @app.post("/v1/phone/pay/{oid}")
        def pay(oid: str):
            """The customer pays in Razorpay's checkout window."""
            with self.lock:
                if oid not in self.orders:
                    raise HTTPException(404, "No such order")
                order = self.orders[oid]
                if order["paid"]:                      # an order can be paid only once
                    done = next(p for p in self.payments.values() if p["order_id"] == oid)
                    return self.proof(oid, done["id"])
                order["paid"] = True
                done = {"id": "pay_" + secrets.token_hex(7), "order_id": oid, "rupees": order["rupees"]}
                self.payments[done["id"]] = done
                self._capture(done)
            self._tell_shop(done)
            return self.proof(oid, done["id"])
