"""Practice shop 2: uses Razorpay's official Python library, pointed at PayLimbo's fake gateway.

The only change from a live shop is `base_url`. Contains four bugs that are common in
Razorpay integrations, each of which can be switched on or off.
"""
import razorpay
import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from razorpay.errors import SignatureVerificationError

from ..gateway import RAZORPAY_KEY, WEBHOOK_SECRET
from .store import Store, shown

BUGS = {
    "app_only": ("Relies only on the app",
                 "The shop waits for the customer’s app to report the payment and ignores Razorpay’s own message."),
    "skip_signature": ("Believes the app without proof",
                       "The shop does not check the payment signature, so a made-up payment id is accepted."),
    "repeat_ship": ("Repeated message ships twice",
                    "The shop ships the item every time Razorpay says “paid”, even for the same payment."),
    "late_ignored": ("Late payment is ignored",
                     "Money that arrives after the order was cancelled is neither accepted nor refunded."),
}


def create_shop(gateway_url: str) -> FastAPI:
    app = FastAPI(title="PayLimbo Razorpay shop")
    store = Store()
    bug = store.bug
    session = requests.Session()
    session.trust_env = False                    # ignore any system proxy: the gateway is on this computer
    client = razorpay.Client(session=session, auth=RAZORPAY_KEY, base_url=gateway_url)

    def ask(call, *args, tries=1):
        """Returns None if Razorpay did not answer or said no."""
        for _ in range(tries):
            try:
                return call(*args)
            except Exception:                    # the library raises several kinds, even for a plain timeout
                continue
        return None

    @app.post("/checkout")
    def checkout(body: dict):
        order = store.find_or_create(body["customer"], body["cart_key"], body["amount"])
        if order["gateway_ref"] is None:
            made = ask(client.order.create, {"amount": order["amount"] * 100, "currency": "INR",
                                             "receipt": order["id"]}, tries=2)
            if made is None:
                return JSONResponse({"status": "error"}, 503)
            with store.db() as con:              # if two requests raced, keep the first Razorpay order
                con.execute("UPDATE orders SET gateway_ref = ? WHERE id = ? AND gateway_ref IS NULL",
                            (made["id"], order["id"]))
            order = store.get(order["id"])
        return {"order_id": order["id"], "status": order["status"], "razorpay_order_id": order["gateway_ref"]}

    def money_received(order_id, payment_id):
        store.pay_once(order_id)
        order = store.get(order_id)
        if order["status"] == "cancelled" and not bug("late_ignored"):
            refunded = ask(client.payment.refund, payment_id, {"amount": order["amount"] * 100}, tries=2)
            if refunded is None:                 # maybe it worked and only the answer was lost
                payment = ask(client.payment.fetch, payment_id)
                refunded = payment and payment["status"] == "refunded"
            if refunded:
                store.set(order_id, status="refunded")

    @app.post("/webhooks/razorpay")
    async def webhook(request: Request):
        raw = (await request.body()).decode()
        try:
            client.utility.verify_webhook_signature(raw, request.headers.get("X-Razorpay-Signature", ""), WEBHOOK_SECRET)
        except SignatureVerificationError:
            raise HTTPException(401, "Bad signature")
        if not bug("app_only"):                  # MISTAKE when on: the message is thrown away
            await run_in_threadpool(handle_webhook, await request.json())
        return {"received": True}

    def handle_webhook(event):
        if event["event"] != "payment.captured":
            return
        payment = event["payload"]["payment"]["entity"]
        with store.db() as con:
            row = con.execute("SELECT * FROM orders WHERE gateway_ref = ?", (payment["order_id"],)).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown order")   # not a success code, so Razorpay sends it again
        if bug("repeat_ship") and row["status"] in ("pending", "paid"):
            store.pay_and_ship_blindly(row["id"])
        else:
            money_received(row["id"], payment["id"])

    def look_for_money(order):
        """Ask Razorpay about an order. Returns "found", "none" or "unknown"."""
        if order["gateway_ref"] is None:
            return "none"
        payments = ask(client.order.payments, order["gateway_ref"])
        if payments is None:
            return "unknown"
        for p in payments["items"]:
            if p["status"] == "captured":
                money_received(order["id"], p["id"])
                return "found"
        return "none"

    @app.post("/confirm")
    def confirm(body: dict):
        order = store.get(body["order_id"])
        if "razorpay_payment_id" in body:
            try:
                if not bug("skip_signature"):    # MISTAKE when on: accepts any payment id
                    client.utility.verify_payment_signature({**body, "razorpay_order_id": order["gateway_ref"]})
                money_received(order["id"], body["razorpay_payment_id"])
            except SignatureVerificationError:
                pass                             # not proof of payment, so ask Razorpay below
        if store.get(order["id"])["status"] == "pending" and not bug("app_only"):
            look_for_money(order)
        return {"order_id": order["id"], "status": shown(store.get(order["id"])["status"])}

    def clean_up():
        for order in store.unfinished():
            if order["status"] == "cancelled" and bug("late_ignored"):
                continue
            money = "none" if bug("app_only") else look_for_money(order)
            if money == "none" and store.is_expired(order):
                store.cancel_if_pending(order["id"])

    store.add_test_addresses(app, clean_up)
    return app
