"""The three-way comparison: what the bank debited, what the shop saved, what the customer saw."""

PROBLEMS = {
    "money_no_order": "Money taken, no order",
    "charged_twice": "Charged twice",
    "shipped_twice": "Shipped twice",
    "order_no_money": "Order without payment",
    "paid_not_shipped": "Paid, never shipped",
    "wrong_message": "Customer told the wrong thing",
}

# (problem, broken message) -> where a developer should look first
RECHECK = "Before cancelling an order, ask the bank whether it was paid."
HINTS = {
    ("charged_twice", "checkout"): "Give each cart one key. If the same key comes again, return the first order.",
    ("charged_twice", "create_payment"): "Send the same Idempotency-Key when you retry a payment request.",
    ("shipped_twice", "webhook"): "Ship only when the order changes from pending to paid.",
    ("shipped_twice", "create_payment"): "Ship only when an order changes from pending to paid, and never save an old copy of it back.",
    ("money_no_order", "webhook"): RECHECK,
    ("money_no_order", "create_payment"): RECHECK,
    ("money_no_order", "approve"): "If money arrives for a cancelled order, refund it or reopen the order.",
    ("money_no_order", None): "Do not rely on the customer’s app. Act on the bank’s own message too.",
    ("order_no_money", "webhook"): "Check the message’s signature before you trust it.",
    ("order_no_money", "confirm"): "Check the payment signature that the app sends before you trust it.",
}
RACE_HINT = "Let the database refuse a second order for the same cart, using a UNIQUE rule."


def compare(price, bank, shop, screen):
    """The customer wanted to buy ONE item, once. Returns a list of (problem, explanation)."""
    net = sum(e["amount"] if e["kind"] == "debit" else -e["amount"] for e in bank)
    paid = [o for o in shop if o["status"] == "paid"]
    found = []
    if net > 0 and not paid:
        found.append(("money_no_order", f"The bank debited ₹{net}, but the shop has no paid order."))
    if net > price:
        found.append(("charged_twice", f"The customer wanted one item for ₹{price} but was debited ₹{net}."))
    for o in shop:
        if o["shipments"] > 1:
            found.append(("shipped_twice", f"One order was shipped {o['shipments']} times."))
    if net < sum(o["amount"] for o in paid):
        found.append(("order_no_money", "The shop marked an order as paid, but the bank never received the money."))
    if any(o["shipments"] == 0 for o in paid):
        found.append(("paid_not_shipped", "The order is paid, but nothing was shipped."))
    if screen == "paid" and not paid:
        found.append(("wrong_message", "The app said “order placed”, but there is no paid order."))
    if screen == "failed" and net > 0:
        found.append(("wrong_message", "The app said the payment failed, but the money is gone."))
    return found


def hint_for(kind, message, first_fault, faults, orders):
    """`orders` is how many orders the shop made for the one cart."""
    if (kind, message) == ("money_no_order", "approve") and first_fault != {"late"}:
        message = None                           # the money came in time, but the shop never noticed
    if (kind, message) == ("charged_twice", "checkout"):
        if orders == 1:                          # one order, but the bank was asked for money twice
            message = "create_payment"
        elif faults == {"together"}:
            return RACE_HINT
    return HINTS.get((kind, message), "Open the replay to see which step went wrong.")
