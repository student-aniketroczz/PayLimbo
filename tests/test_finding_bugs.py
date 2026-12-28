"""Does PayLimbo find each planted bug, and stay quiet when there is none?"""
import pytest

from paylimbo.shops import razorpay_shop, upi_shop

# Each bug must be found as the right problem. The step is where it first shows up.
UPI = {
    "double_tap": {("charged_twice", "checkout")},
    "check_then_save": {("charged_twice", "checkout")},
    "blind_retry": {("charged_twice", "create_payment"), ("charged_twice", "checkout")},
    "stale_save": {("shipped_twice", "create_payment")},
    "repeat_ship": {("shipped_twice", "webhook")},
    "no_recheck": {("money_no_order", "webhook")},
    "late_ignored": {("money_no_order", "approve")},
    "unsigned": {("order_no_money", "webhook")},
}
RAZORPAY = {
    "app_only": {("money_no_order", None), ("money_no_order", "approve")},
    "skip_signature": {("order_no_money", "confirm")},
    "repeat_ship": {("shipped_twice", "webhook")},
    "late_ignored": {("money_no_order", "approve")},
}


def found(engine, bug):
    return {(g["kind"], g["message"]) for g in engine.run_all([bug])["summary"]["groups"]}


def test_every_bug_is_listed_here():
    assert set(UPI) == set(upi_shop.BUGS) and set(RAZORPAY) == set(razorpay_shop.BUGS)


@pytest.mark.parametrize("bug", UPI)
def test_finds_upi_bug(upi, bug):
    assert found(upi, bug) == UPI[bug]


@pytest.mark.parametrize("bug", RAZORPAY)
def test_finds_razorpay_bug(rzp, bug):
    assert found(rzp, bug) == RAZORPAY[bug]


def test_two_at_once_is_what_catches_the_race(upi):
    group = upi.run_all(["check_then_save"])["summary"]["groups"][0]
    assert group["faults"] == ["together"] and "UNIQUE" in group["hint"]


@pytest.mark.parametrize("name", ["upi", "rzp"])
def test_no_false_alarms_even_with_two_failures(request, name):
    assert request.getfixturevalue(name).run_all([], deep=True)["summary"]["failed"] == 0


@pytest.mark.parametrize("name", ["upi", "rzp"])
def test_correct_shop_refunds_late_money(request, name):
    case = request.getfixturevalue(name).run_case("open", [("approve", "late")])
    assert [e["kind"] for e in case["bank"]] == ["debit", "refund"]
    assert case["shop"][0]["status"] == "refunded"


def test_real_browser_agrees_with_direct_calls(upi):
    pytest.importorskip("playwright")
    try:
        browser = upi.run_all(["late_ignored"], browser=True)
    except RuntimeError as problem:
        pytest.skip(str(problem))                # no browser on this computer
    direct = upi.run_all(["late_ignored"])
    assert [c["problems"] for c in browser["cases"]] == [c["problems"] for c in direct["cases"]]
    assert all(c["picture"] for c in browser["cases"])
