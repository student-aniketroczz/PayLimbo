"""The failure engine: record one normal checkout, then repeat it with one step broken each time."""
import itertools
import threading

from .compare import PROBLEMS, compare, hint_for
from .customer import BrowserCustomer, CodeCustomer
from .gateway import RazorpayGateway, UpiGateway
from .net import http, start_server
from .shops import razorpay_shop, upi_shop
from .wire import FAULTS, MESSAGES, Wire

PRICE = 499
CUSTOMER = "asha"
JOURNEYS = {"open": "App stays open", "closed": "App closes after paying"}
SCREENS = {"paid": "Order placed", "pending": "Checking your payment", "failed": "Payment failed",
           "refunded": "Payment refunded", "error": "Could not connect", "closed": "App was closed"}

# kind -> (name, gateway, practice shop, webhook address)
KINDS = {
    "upi": ("UPI shop", UpiGateway, upi_shop, "webhooks/payment"),
    "razorpay": ("Razorpay shop", RazorpayGateway, razorpay_shop, "webhooks/razorpay"),
}


class Engine:
    def __init__(self, kind="upi", shop_url=None, wire_port=0, webhook_path=None):
        """With no shop_url, PayLimbo starts and tests its own practice shop."""
        name, gateway, shop, default_path = KINDS[kind]
        self.kind, self.name = kind, "Your shop" if shop_url else name
        self.bugs = {} if shop_url else shop.BUGS
        self.has_page = kind == "upi" and not shop_url       # only this shop has a web page to click
        self.gateway, self.wire = gateway(), Wire()
        self.webhook_path = (webhook_path or default_path).strip("/")
        self.wire_url = start_server(self.wire.app, wire_port)
        gateway_url = start_server(self.gateway.app)
        self.shop_url = (shop_url or start_server(shop.create_shop(self.wire_url + "/bank"))).rstrip("/")
        self.wire.targets = {"shop": self.shop_url, "bank": gateway_url}
        self.gateway.webhook_url = f"{self.wire_url}/shop/{self.webhook_path}"
        self.gateway.on_money = self._on_money
        self.wire.after_message = self._watch_shop
        self.watch_lock = threading.Lock()
        self.seen = {}
        self.code_customer = CodeCustomer(self.wire_url, self.gateway, PRICE, CUSTOMER)
        # During a slow reply the customer approves on the phone, outside the shop's page.
        self.wire.while_waiting = lambda: self.code_customer.approve(None)

    # ------------------------------------------------------------ note taking
    def _on_money(self, kind, amount):
        text = f"₹{amount} debited" if kind == "debit" else f"₹{amount} refunded"
        self.wire.note("record", text, who="bank", tone=kind)

    def _shop_orders(self):
        reply = http.get(self.shop_url + "/orders", params={"customer": CUSTOMER})
        reply.raise_for_status()
        return reply.json()

    def _watch_shop(self):
        """After each message, write down anything that changed in the shop's records."""
        with self.watch_lock:
            for o in self._shop_orders():
                old = self.seen.get(o["id"], {"status": None, "shipments": 0})
                if o["status"] != old["status"]:
                    self.wire.note("record", f"Order {o['status']}", who="shop", tone=o["status"])
                for _ in range(o["shipments"] - old["shipments"]):
                    self.wire.note("record", "Item shipped", who="shop", tone="shipped")
                self.seen[o["id"]] = o

    def _time_passes(self):
        self.wire.note("time", "30 minutes pass")
        http.post(self.shop_url + "/test/time-passes", json={"minutes": 30}).raise_for_status()
        self._watch_shop()

    def _clear(self, bugs):
        self.gateway.reset()
        http.post(self.shop_url + "/test/reset", json={"bugs": list(bugs)}).raise_for_status()
        self.seen = {}

    # ------------------------------------------------------------ one checkout
    def run_case(self, journey, plan, bugs=(), customer=None):
        """Buy one item while breaking the messages named in `plan`, then compare the records."""
        customer = customer or self.code_customer
        fake = next((m for m, f in plan if f == "fake"), None)
        self._clear(bugs)
        self.wire.begin([p for p in plan if p[1] != "fake"])

        customer.start()
        order = customer.checkout()
        if fake is None:
            customer.approve(order)
        elif fake == "webhook" and order:            # nobody pays; a cheat says the money came
            self.wire.send_fake("webhook", self.webhook_path, *self.gateway.fake_webhook(order, PRICE))
        elif fake == "confirm" and order:            # nobody pays; the app claims it did
            customer.proof = {**self.gateway.proof("order_x", "pay_fake"), "razorpay_signature": "0" * 64}
            self.wire.note("info", "Nobody pays. A cheat sends a made-up payment id.")

        if order is None:
            screen = "error"
        elif journey == "closed" and fake != "confirm":
            screen = "closed"
        else:
            screen = customer.confirm(order)
        self.wire.note("record", SCREENS[screen], who="phone", tone=screen)
        customer.finish()

        self._time_passes()
        self.wire.release_late()
        self._time_passes()

        bank, shop = list(self.gateway.statement), self._shop_orders()
        problems = compare(PRICE, bank, shop, screen)
        return {"journey": journey, "plan": [list(p) for p in plan], "events": self.wire.events,
                "bank": bank, "shop": shop, "screen": SCREENS[screen], "picture": customer.picture,
                "problems": [{"kind": k, "title": PROBLEMS[k], "text": t} for k, t in problems]}

    # ------------------------------------------------------------ the test plan
    def faults_for(self, journey, bugs=()):
        """Record a normal checkout and list every sensible way to break one of its messages."""
        normal = self.run_case(journey, [], bugs)
        names = list(dict.fromkeys(e["name"] for e in normal["events"] if e["type"] == "message"))
        before_paying = names[:names.index("approve")] if "approve" in names else []

        def sensible(name, fault):
            if fault == "slow_reply":
                return self.gateway.pays_before_reply and name in before_paying
            if fault == "together":
                return name in ("checkout", "webhook", "confirm")
            if fault == "fake":
                return name == "webhook" or (name == "confirm" and self.kind == "razorpay")
            return True

        return [(n, f) for n in names for f in FAULTS if sensible(n, f)]

    def run_all(self, bugs=(), deep=False, browser=False, show=False, progress=lambda done, total: None):
        plans, cases = [], []
        for journey in JOURNEYS:
            faults = self.faults_for(journey, bugs)
            plans.append((journey, []))
            plans += [(journey, [f]) for f in faults]
            if deep:                             # also break two different messages at once
                plans += [(journey, list(pair)) for pair in itertools.combinations(faults, 2)
                          if pair[0][0] != pair[1][0]]
        if browser and not self.has_page:
            raise RuntimeError("Only the UPI shop has a web page to test in a browser.")
        customer = (BrowserCustomer(self.wire_url, self.gateway, PRICE, CUSTOMER, show=show)
                    if browser else self.code_customer)
        try:
            for i, (journey, plan) in enumerate(plans, 1):
                cases.append(self.run_case(journey, plan, bugs, customer))
                progress(i, len(plans))
        finally:
            customer.quit()
            self.wire.begin([])                  # stop breaking things, and leave a clean shop
            self._clear(bugs)                    # so that people can try it by hand
        return {"shop": self.kind, "shop_name": self.name, "customer": customer.name, "deep": deep,
                "bugs": [self.bugs[b][0] for b in bugs], "cases": cases, "summary": summarise(cases)}


def summarise(cases):
    """Group failing runs, so one mistake that breaks six runs is reported once."""
    always = {(c["journey"], p["kind"]) for c in cases if not c["plan"] for p in c["problems"]}
    groups = {}
    for i, case in enumerate(cases):
        for p in case["problems"]:
            # If it also fails when nothing is broken, the broken step is not to blame.
            single = len(case["plan"]) == 1 and (case["journey"], p["kind"]) not in always
            broken = case["plan"][0][0] if single else None
            where = MESSAGES[broken][2] if broken else ("Several steps" if len(case["plan"]) > 1 else "Even when nothing breaks")
            g = groups.setdefault((p["kind"], broken), {"kind": p["kind"], "title": p["title"], "text": p["text"],
                                                        "message": broken, "where": where, "cases": [], "faults": set()})
            g["cases"].append(i)
            g["faults"] |= {f for _, f in case["plan"]}
    for (kind, broken), g in groups.items():
        g["cases"].sort(key=lambda i: len(cases[i]["plan"]))      # show the simplest example first
        g["hint"] = hint_for(kind, broken, {f for _, f in cases[g["cases"][0]]["plan"]}, g["faults"], len(cases[g["cases"][0]]["shop"]))
        g["faults"] = sorted(g["faults"])
    return {"runs": len(cases), "failed": sum(bool(c["problems"]) for c in cases), "groups": list(groups.values())}
