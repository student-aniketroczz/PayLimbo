"""The wire. Every message between the phone, the shop and the bank passes through here,
so PayLimbo can write it down and, when asked, break it.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .net import http

# name -> (from, to, description)
MESSAGES = {
    "checkout": ("phone", "shop", "Customer taps Pay"),
    "create_payment": ("shop", "bank", "Shop requests the payment"),
    "approve": ("phone", "bank", "Customer enters UPI PIN"),
    "webhook": ("bank", "shop", "Bank tells shop “paid”"),
    "confirm": ("phone", "shop", "App asks for the result"),
    "check_status": ("shop", "bank", "Shop checks with bank"),
    "refund": ("shop", "bank", "Shop asks for a refund"),
}

FAULTS = {
    "lose_request": "Message lost",
    "lose_reply": "Reply lost",
    "duplicate": "Sent twice",
    "together": "Two at once",
    "late": "30 min late",
    "slow_reply": "Slow reply",
    "fake": "Fake message",
}
HEADERS_TO_KEEP = ("content-type", "authorization", "idempotency-key", "x-signature",
                   "x-razorpay-signature", "x-razorpay-event-id")


def message_name(target, method, path):
    """Recognise a message by its address. None means "not part of the payment", such as a web page."""
    if target == "shop":
        if path.startswith("webhooks/"):
            return "webhook"
        return path if method == "POST" and path in ("checkout", "confirm") else None
    if path.startswith("v1/phone/"):
        return "approve" if method == "POST" else None
    if path.startswith(("v1/payments", "v1/orders")):
        if path.endswith("/refund"):
            return "refund"
        return "create_payment" if method == "POST" else "check_status"
    return None


class Wire:
    def __init__(self):
        self.targets = {}                        # "shop" and "bank" -> real address
        self.after_message = lambda: None        # lets the engine look at the shop's records
        self.while_waiting = lambda: None        # what the customer does during a slow reply
        self.lock = threading.Lock()
        self.begin([])
        self.app = self._build_app()

    def begin(self, plan):
        self.plan = dict(plan)                   # message name -> fault
        self.events = []
        self.held = []                           # late messages, delivered later
        self.releasing = False

    def note(self, kind, text, **extra):
        self.events.append({"type": kind, "text": text, **extra})

    def _log(self, name, outcome):
        src, dst, text = MESSAGES[name]
        self.events.append({"type": "message", "name": name, "from": src, "to": dst, "text": text, "outcome": outcome})

    def _forward(self, msg):
        return http.request(msg["method"], self.targets[msg["target"]] + "/" + msg["path"],
                            params=msg["params"], content=msg["body"], headers=msg["headers"])

    def _deliver(self, msg, outcome="ok"):
        self._log(msg["name"], outcome)
        reply = self._forward(msg)
        self.after_message()
        return reply

    def _deliver_two_at_once(self, msg):
        """Two copies leave at the same instant, to catch code that only works for one at a time."""
        self._log(msg["name"], "ok")
        self._log(msg["name"], "same")
        start = threading.Barrier(2)

        def send():
            start.wait()
            return self._forward(msg)

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.submit(send), pool.submit(send)
            replies = [first.result(), second.result()]
        self.after_message()
        return replies[0]

    def _fault_for(self, name):
        with self.lock:
            fault = self.plan.get(name)
            # The bank resends its message if the shop does not answer, so a lost or
            # late webhook has to stay lost or late. Every other fault happens once.
            sticky = name == "webhook" and fault in ("lose_request", "late") and not self.releasing
            if fault and not sticky:
                del self.plan[name]
            return fault

    def handle(self, msg):
        name = msg["name"]
        fault = self._fault_for(name)
        no_answer = JSONResponse({"error": {"code": "GATEWAY_ERROR", "description": "No answer"}}, 504)
        if fault == "lose_request":
            self._log(name, "lost")
            return no_answer
        if fault == "late":
            self._log(name, "held")
            if not any(h["name"] == name for h in self.held):
                self.held.append(msg)
            return no_answer
        if fault == "lose_reply":
            self._deliver(msg, "reply_lost")
            return no_answer
        if fault == "together":
            reply = self._deliver_two_at_once(msg)
        elif fault == "slow_reply":
            reply = self._deliver(msg, "slow")
            self.while_waiting()
            self.note("info", "The slow reply finally arrives")
        else:
            reply = self._deliver(msg)
            if fault == "duplicate":
                self._deliver(msg, "repeat")
        return Response(reply.content, reply.status_code, media_type=reply.headers.get("content-type"))

    def release_late(self):
        """Deliver the messages that were stuck."""
        self.releasing = True
        for msg in self.held:
            self.plan.pop(msg["name"], None)
        for msg in self.held:
            self._deliver(msg, "late")
        self.held = []

    def send_fake(self, name, path, body, headers):
        """A message from a cheat, not from the bank or the real app."""
        return self._deliver({"name": name, "target": "shop", "method": "POST", "path": path,
                              "params": {}, "body": body, "headers": headers}, "fake")

    def _build_app(self):
        app = FastAPI(title="PayLimbo wire")

        @app.api_route("/{target}/{path:path}", methods=["GET", "POST"])
        async def anything(target: str, path: str, request: Request):
            if target not in self.targets:
                return Response("Not found", 404)
            msg = {"target": target, "path": path, "method": request.method,
                   "name": message_name(target, request.method, path),
                   "params": dict(request.query_params), "body": await request.body(),
                   "headers": {k: v for k, v in request.headers.items() if k in HEADERS_TO_KEEP}}
            if msg["name"]:
                return await run_in_threadpool(self.handle, msg)
            reply = await run_in_threadpool(self._forward, msg)
            return Response(reply.content, reply.status_code, media_type=reply.headers.get("content-type"))

        return app
