"""The order book used by both practice shops, plus the addresses PayLimbo needs for testing."""
import os
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager

from fastapi import HTTPException

EXPIRY_MINUTES = 15


class Store:
    def __init__(self):
        self.path = os.path.join(tempfile.mkdtemp(prefix="paylimbo-"), "shop.db")
        self.bugs, self.clock = set(), 0         # clock = minutes since the run started
        with self.db() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("""CREATE TABLE orders (
                id TEXT PRIMARY KEY, customer TEXT, cart_key TEXT, amount INTEGER, status TEXT,
                gateway_ref TEXT, created INTEGER, UNIQUE (customer, cart_key))""")
            con.execute("CREATE TABLE shipments (order_id TEXT)")

    def bug(self, name):
        return name in self.bugs

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:                            # commits, or undoes everything on an error
                yield con
        finally:
            con.close()

    def get(self, order_id):
        with self.db() as con:
            row = con.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such order")
        return dict(row)

    def find_or_create(self, customer, cart_key, amount):
        """One cart gives one order. The UNIQUE rule in the table makes the database itself refuse
        a second one, so this is safe even when two requests arrive at the same moment."""
        with self.db() as con:
            con.execute("INSERT OR IGNORE INTO orders VALUES (?, ?, ?, ?, 'pending', NULL, ?)",
                        ("ord_" + uuid.uuid4().hex[:8], customer, cart_key, amount, self.clock))
            return dict(con.execute("SELECT * FROM orders WHERE customer = ? AND cart_key = ?",
                                    (customer, cart_key)).fetchone())

    def pay_once(self, order_id):
        """Turn pending into paid and ship. Only the first caller gets to ship."""
        with self.db() as con:
            changed = con.execute("UPDATE orders SET status = 'paid' WHERE id = ? AND status = 'pending'",
                                  (order_id,)).rowcount
            if changed:
                con.execute("INSERT INTO shipments VALUES (?)", (order_id,))

    def pay_and_ship_blindly(self, order_id):
        """MISTAKE used by the "repeat_ship" bug: does not check whether the order is already paid."""
        with self.db() as con:
            con.execute("UPDATE orders SET status = 'paid' WHERE id = ?", (order_id,))
            con.execute("INSERT INTO shipments VALUES (?)", (order_id,))

    def set(self, order_id, **values):
        columns = ", ".join(f"{name} = ?" for name in values)
        with self.db() as con:
            con.execute(f"UPDATE orders SET {columns} WHERE id = ?", (*values.values(), order_id))

    def cancel_if_pending(self, order_id):
        with self.db() as con:
            con.execute("UPDATE orders SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (order_id,))

    def unfinished(self):
        with self.db() as con:
            return [dict(r) for r in con.execute("SELECT * FROM orders WHERE status IN ('pending', 'cancelled')")]

    def is_expired(self, order):
        return self.clock - order["created"] > EXPIRY_MINUTES

    def add_test_addresses(self, app, clean_up):
        """/orders shows the shop's records. The two /test addresses must never exist in a live shop."""

        @app.get("/orders")
        def orders(customer: str):
            with self.db() as con:
                rows = con.execute("""SELECT id, status, amount,
                    (SELECT COUNT(*) FROM shipments s WHERE s.order_id = o.id) AS shipments
                    FROM orders o WHERE customer = ? ORDER BY rowid""", (customer,)).fetchall()
            return [dict(r) for r in rows]

        @app.post("/test/reset")
        def reset(body: dict):
            with self.db() as con:
                con.execute("DELETE FROM orders")
                con.execute("DELETE FROM shipments")
            self.bugs, self.clock = set(body.get("bugs", [])), 0
            return {"ok": True}

        @app.post("/test/time-passes")
        def time_passes(body: dict):
            self.clock += body["minutes"]
            clean_up()
            return {"ok": True}


# What the app shows the customer for each order status
def shown(status):
    return "failed" if status == "cancelled" else status
