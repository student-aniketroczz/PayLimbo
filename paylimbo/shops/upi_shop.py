"""Practice shop 1: sends a UPI request to the customer's phone. Contains eight real-world bugs.

Each bug can be switched on or off. With all of them off, the shop handles every failure
correctly. Search for `bug(` to see each mistake next to the correct code.
"""
import hmac
import json
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from ..gateway import sign
from ..net import http
from .store import Store, shown

BUGS = {
    "double_tap": ("Double tap makes two orders",
                   "The shop ignores the cart key, so each tap on Pay creates a new order."),
    "check_then_save": ("Two taps at once slip through",
                        "The shop checks for an old order, then saves a new one. Two taps can both pass the check."),
    "blind_retry": ("Retry asks for money twice",
                    "If the bank’s reply is lost, the shop sends a second payment request without a key."),
    "stale_save": ("Old copy overwrites new status",
                   "While waiting for the bank, the shop holds an old copy of the order and saves it back later."),
    "repeat_ship": ("Repeated message ships twice",
                    "The shop ships the item every time the bank says “paid”, even for the same payment."),
    "no_recheck": ("Never asks the bank again",
                   "If the bank’s message is lost, the shop cancels the order without checking first."),
    "late_ignored": ("Late payment is ignored",
                     "Money that arrives after the order was cancelled is neither accepted nor refunded."),
    "unsigned": ("Believes fake messages",
                 "The shop does not check the signature, so anyone can send it a “paid” message."),
}


def create_shop(gateway_url: str) -> FastAPI:
    app = FastAPI(title="PayLimbo UPI shop")
    store = Store()
    bug = store.bug

    def ask_gateway(method, path, tries=1, **kwargs):
        """Call the gateway. Returns None if it did not answer, which does NOT mean it did nothing."""
        for _ in range(tries):
            reply = http.request(method, gateway_url + path, **kwargs)
            if reply.is_success:
                return reply.json()
        return None

    @app.get("/")
    def page():
        return FileResponse(Path(__file__).parent / "shop.html")

    # ---------------------------------------------------------------- checkout
    @app.post("/checkout")
    def checkout(body: dict):
        customer, key, amount = body["customer"], body["cart_key"], body["amount"]
        if bug("double_tap"):                    # MISTAKE: every tap looks like a new cart
            order = store.find_or_create(customer, uuid.uuid4().hex, amount)
        elif bug("check_then_save"):             # MISTAKE: look first, save later, no UNIQUE rule
            with store.db() as con:
                old = con.execute("SELECT * FROM orders WHERE cart_key LIKE ?", (key + "#%",)).fetchone()
            time.sleep(0.05)                     # e.g. checking stock. The second tap arrives here.
            order = dict(old) if old else store.find_or_create(customer, f"{key}#{uuid.uuid4().hex}", amount)
        else:
            order = store.find_or_create(customer, key, amount)

        if order["gateway_ref"] is None:
            # The order id is the key: the gateway will never make two payments for one order.
            headers = {} if bug("blind_retry") else {"Idempotency-Key": order["id"]}
            payment = ask_gateway("POST", "/v1/payments", tries=2, headers=headers,
                                  json={"order_id": order["id"], "customer": customer, "amount": amount})
            if payment is None:
                return JSONResponse({"status": "error"}, 503)
            if bug("stale_save"):                # MISTAKE: also saves the status we read earlier
                store.set(order["id"], gateway_ref=payment["id"], status=order["status"])
            else:
                store.set(order["id"], gateway_ref=payment["id"])
        return {"order_id": order["id"], "status": store.get(order["id"])["status"]}

    # -------------------------------------------------- what to do with money
    def money_received(order_id, payment_id):
        """The bank has the money. Safe to call many times for the same payment."""
        store.pay_once(order_id)
        if store.get(order_id)["status"] == "cancelled" and not bug("late_ignored"):
            if ask_gateway("POST", f"/v1/payments/{payment_id}/refund", tries=2):
                store.set(order_id, status="refunded")

    @app.post("/webhooks/payment")
    async def webhook(request: Request):
        raw = await request.body()
        genuine = hmac.compare_digest(request.headers.get("X-Signature", ""), sign(raw))
        if not genuine and not bug("unsigned"):
            raise HTTPException(401, "Bad signature")
        return await run_in_threadpool(handle_webhook, json.loads(raw))

    def handle_webhook(event):
        order = store.get(event["order_id"])
        if bug("repeat_ship") and order["status"] in ("pending", "paid"):
            store.pay_and_ship_blindly(order["id"])
        else:
            money_received(order["id"], event["payment_id"])
        return {"received": True}

    def look_for_money(order):
        """Ask the gateway about an order. Returns "found", "none" or "unknown"."""
        payments = ask_gateway("GET", "/v1/payments", params={"order_id": order["id"]})
        if payments is None:
            return "unknown"
        for p in payments:
            if p["status"] == "captured":
                money_received(order["id"], p["id"])
                return "found"
        return "none"

    # ------------------------------------------------- the app asks "did it work?"
    @app.post("/confirm")
    def confirm(body: dict):
        order = store.get(body["order_id"])
        if order["status"] == "pending":
            look_for_money(order)
        return {"order_id": order["id"], "status": shown(store.get(order["id"])["status"])}

    # ------------------------------------------------- background job
    def clean_up():
        """Look for forgotten money, then cancel orders that nobody paid for."""
        for order in store.unfinished():
            if order["status"] == "cancelled" and bug("late_ignored"):
                continue
            money = "none" if bug("no_recheck") else look_for_money(order)
            if money == "none" and store.is_expired(order):    # "unknown" is not "none": try again later
                store.cancel_if_pending(order["id"])

    store.add_test_addresses(app, clean_up)
    return app
