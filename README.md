# PayLimbo

PayLimbo finds "money debited, order not placed" bugs in a checkout before customers do.

It records one normal purchase, then repeats it many times and breaks a different step each time. After every run it compares three records: what the bank debited, what the shop saved, and what the customer saw. If they disagree, it shows a replay and a likely fix.

No real money, bank or payment service is involved. Everything runs on your own computer.

![The PayLimbo dashboard: two of 49 checkouts failed, and the replay shows ₹499 debited after the order was cancelled](docs/dashboard.png)

[Watch the two-minute video](docs/paylimbo-explainer.mp4) or [see a sample report](docs/sample-report.html) (download it to open it).

## Start it

You need Python 3.10 or newer.

**Windows:** double-click `start.bat`. The first start downloads a few libraries.

**Mac or Linux:**

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    python -m paylimbo

The dashboard opens at http://127.0.0.1:8000

On Windows, to use the commands further down, open a terminal in this folder and run `.venv\Scripts\activate` first.

## Show it to someone in five minutes

1. Choose **UPI shop**, press **All off**, then **Run tests**. All 49 checkouts end correctly.
2. Tick only **Late payment is ignored** and run again. Two checkouts fail. In the replay the order is cancelled, then the bank debits ₹499. The customer has no order and no refund.
3. Tick only **Believes fake messages** and run again. A cheat gets the item without paying.
4. Tick **Use a real browser** and **Let me watch**, then run. A browser window opens and buys the bottle again and again.
5. Choose **Razorpay shop** and run with all bugs on. This shop uses Razorpay's official Python library.
6. Press **Open the report** for a page you can share or print to PDF.

With every bug on, the number of rows does not match the number of bugs. Some bugs hide each other, and some combine into an extra problem.

## What was measured

Run `python -m paylimbo selfcheck --deep` to repeat this.

| | UPI shop | Razorpay shop |
|---|---|---|
| Planted bugs found, one at a time | 8 of 8 | 4 of 4 |
| False alarms on the correct shop, one step broken | 0 of 49 | 0 of 46 |
| False alarms, including two steps broken at once | 0 of 482 | 0 of 428 |

These bugs were planted by the makers of PayLimbo. The result shows that the method works on known mistakes. It does not prove that it finds every possible bug.

## Commands

| Command | What it does |
|---|---|
| `python -m paylimbo` | Opens the dashboard |
| `python -m paylimbo test` | Tests the UPI shop with all bugs on |
| `python -m paylimbo test --gateway razorpay` | Tests the Razorpay shop |
| `python -m paylimbo test --bugs double_tap` | Tests with one bug switched on |
| `python -m paylimbo test --browser` | Clicks through the shop's page in a real browser |
| `python -m paylimbo test --report report.html` | Also saves a shareable report |
| `python -m paylimbo selfcheck` | Checks that each planted bug is found |
| `python -m pytest` | Runs the 33 automatic tests (about two minutes) |

`test` finishes with exit code 1 when it finds a problem, so GitHub Actions can use it to block a release.

## How it is built

    customer (code or real browser)  <-->  WIRE  <-->  shop
                                            ^
                                            v
                                     fake bank and gateway

| File | Job |
|---|---|
| `paylimbo/compare.py` | Compares the three records and names the problem |
| `paylimbo/shops/store.py` | The order book used by both practice shops |
| `paylimbo/shops/upi_shop.py` | Practice shop with eight bugs you can switch on and off |
| `paylimbo/shops/razorpay_shop.py` | Practice shop with four bugs, using Razorpay's library |
| `paylimbo/wire.py` | Sits between everyone, writes down each message and breaks it on request |
| `paylimbo/gateway.py` | The fake bank, with a simple UPI gateway and a Razorpay-style one |
| `paylimbo/customer.py` | The customer, played by code or by a real browser |
| `paylimbo/engine.py` | Builds the test plan and runs it |
| `paylimbo/history.py`, `report.py` | Saved runs, comparison with the last run, report file |
| `paylimbo/server.py`, `web/` | The dashboard |

If you are new to the code, read the files in this order.

Test runs are saved in `paylimbo-data/history.db`. Delete that folder to clear the history.

### Seven ways to break a step

| Failure | Real-life cause |
|---|---|
| Message lost | The network drops before the message arrives |
| Reply lost | The work was done, but the answer never came back |
| Sent twice | The customer taps again, or the bank resends its message |
| Two at once | Two taps reach the shop at the same moment |
| 30 min late | A bank or network is stuck and delivers later |
| Slow reply | The customer pays while the shop is still waiting |
| Fake message | A cheat claims that a payment happened |

PayLimbo tries each one on every step where it makes sense, once with the app open and once with the app closed after paying.

## Test your own shop

Only test a shop you own or have permission to test, and use a local copy. It can be written in any language. It needs these addresses:

| Address | Receives | Returns |
|---|---|---|
| `POST /checkout` | `customer`, `cart_key`, `amount` in rupees | `order_id`, `status`, and `razorpay_order_id` if you use Razorpay |
| `POST /confirm` | `order_id`, plus Razorpay's three payment fields if you use it | `status`: paid, pending, failed or refunded |
| `POST /webhooks/...` | the gateway's payment message | any success code |
| `GET /orders?customer=` | | list of `id`, `status`, `amount`, `shipments` |
| `POST /test/reset` | | clears all test data |
| `POST /test/time-passes` | `minutes` | moves the clock and runs the clean-up job |

The two `/test` addresses must exist only in your test copy, never in the live shop.

Then:

1. Point the shop's payment gateway address at `http://127.0.0.1:8100/bank`. In Razorpay's Python library this is `razorpay.Client(auth=..., base_url="http://127.0.0.1:8100/bank")`.
2. Use the test key and webhook secret at the top of `paylimbo/gateway.py`.
3. Start the shop, then run one of these:

       python -m paylimbo test --shop-url http://127.0.0.1:9000 --wire-port 8100
       python -m paylimbo test --gateway razorpay --shop-url http://127.0.0.1:9000 --wire-port 8100 --webhook-path webhooks/razorpay

To practise, run `python -m paylimbo shop` in another terminal first. It starts the UPI shop on its own. Add `--gateway razorpay` for the other one.

## Limits

- The Razorpay-style gateway covers orders, captured payments, full refunds and the `payment.captured` message. It is not made or approved by Razorpay, and it does not include failed payments, part refunds, cards or Razorpay's checkout window.
- Real-browser tests work with the UPI practice shop only.
- During a slow reply, the UPI approval is made by code, even in a real-browser run.
- Every run buys one item for ₹499.
- The planted "two taps at once" bug has a short pause in it, so that the two taps overlap every time.

## Ideas for later

1. Run it on local copies of open-source shops and record what it finds.
2. Add failed payments and part refunds.
3. Add a PhonePe or Cashfree style gateway.

The Mukta font by Ek Type is included under the SIL Open Font License (`paylimbo/web/fonts/LICENSE.txt`).
