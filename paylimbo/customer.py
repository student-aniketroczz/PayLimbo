"""The customer. CodeCustomer calls the shop directly and is fast.
BrowserCustomer clicks through the shop's real web page and takes a picture of what it says.
"""
import base64

from .net import http


class CodeCustomer:
    name = "code"

    def __init__(self, wire_url, gateway, price, customer):
        self.wire_url, self.gateway = wire_url, gateway
        self.cart = {"customer": customer, "cart_key": "cart-1", "amount": price}
        self.picture = None

    def start(self):
        self.proof = {}                          # Razorpay's checkout gives the app proof of payment

    def _ask_shop(self, path, body, tries):
        for _ in range(tries):
            reply = http.post(f"{self.wire_url}/shop/{path}", json=body)
            if reply.is_success:
                return reply.json()
        return None

    def checkout(self):
        """Tap Pay. On an error, tap again, up to three times. Returns the order, or None."""
        return self._ask_shop("checkout", self.cart, tries=3)

    def approve(self, order):
        """Enter the UPI PIN for every payment request on the phone."""
        for path in self.gateway.approvals(order):
            reply = http.post(f"{self.wire_url}/bank/{path}")
            if reply.is_success and "razorpay_signature" in reply.json():
                self.proof = reply.json()

    def confirm(self, order):
        """Ask the shop whether it worked. Returns the status, or "error"."""
        answer = self._ask_shop("confirm", {"order_id": order["order_id"], **self.proof}, tries=2)
        return answer["status"] if answer else "error"

    def finish(self):
        pass

    def quit(self):
        pass


class BrowserCustomer(CodeCustomer):
    name = "browser"

    def __init__(self, *args, show=False):
        super().__init__(*args)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError("Browser tests need Playwright. Run: pip install playwright")
        self.playwright = sync_playwright().start()
        self.browser = None
        for channel in ("msedge", "chrome", None):     # use the browser already on this computer
            try:
                self.browser = self.playwright.chromium.launch(
                    channel=channel, headless=not show, slow_mo=350 if show else 0)
                break
            except Exception:
                continue
        if self.browser is None:
            self.playwright.stop()
            raise RuntimeError("No browser found. Install Microsoft Edge or Chrome, or run: playwright install chromium")

    def start(self):
        super().start()
        self.picture = None
        self.context = self.browser.new_context(viewport={"width": 390, "height": 560})
        self.page = self.context.new_page()
        self.page.goto(self.wire_url + "/shop/")

    def _click(self, button):
        """Click, wait for the page to settle, and return the state it shows."""
        self.page.click(button)
        self.page.wait_for_selector("body:not([data-state=busy])")
        return self.page.get_attribute("body", "data-state")

    def checkout(self):
        for _ in range(3):
            if self._click("#pay") != "error":
                return {"order_id": self.page.get_attribute("body", "data-order")}
        return None

    def approve(self, order):
        phone = self.context.new_page()
        phone.goto(f"{self.wire_url}/bank/upi?customer={self.cart['customer']}")
        phone.wait_for_selector("body[data-ready]")
        for button in phone.query_selector_all("button.pin"):
            button.click()
            phone.wait_for_selector("body:not([data-busy])")
        phone.close()

    def confirm(self, order):
        for _ in range(2):
            state = self._click("#check")
            if state != "error":
                break
        return state

    def finish(self):
        self.picture = "data:image/jpeg;base64," + base64.b64encode(
            self.page.screenshot(type="jpeg", quality=60)).decode()
        self.context.close()

    def quit(self):
        self.browser.close()
        self.playwright.stop()
