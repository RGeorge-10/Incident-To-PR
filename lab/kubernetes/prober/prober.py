"""Journey prober for Online Boutique (docs/PLAN.md, M3 task 1).

Walks the shop's key user journeys through the storefront every few seconds, as a shopper
would, and exports the outcome as Prometheus metrics on :9100/metrics. Each journey is chosen
to depend on one backing service, which is the `service` label. Standard library only.

    journey_up{journey,service}                1 if the last probe succeeded, else 0
    journey_duration_seconds{journey,service}  duration of the last probe
    journey_probes_total{journey,service}      probes made
    journey_failures_total{journey,service}    probes that failed
"""
from __future__ import annotations

import http.cookiejar
import os
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

FRONTEND = os.environ.get("FRONTEND_URL", "http://frontend:80").rstrip("/")
INTERVAL = float(os.environ.get("PROBE_INTERVAL_SECONDS", "10"))
TIMEOUT = float(os.environ.get("PROBE_TIMEOUT_SECONDS", "5"))
PRODUCT = "OLJCESPC7Z"
CURRENCIES = ("EUR", "USD", "JPY", "CAD", "GBP", "TRY")
ORDER = {"email": "prober@example.com", "street_address": "1600 Amphitheatre Parkway", "zip_code": "94043",
         "city": "Mountain View", "state": "CA", "country": "United States",
         "credit_card_number": "4432801561520454", "credit_card_expiration_month": "1",
         "credit_card_expiration_year": str(time.gmtime().tm_year + 2), "credit_card_cvv": "672"}


class Shopper:
    """One browser session: cookies are kept, redirects are followed, any HTTP error fails the step."""

    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(self, path: str) -> None:
        self.opener.open(FRONTEND + path, timeout=TIMEOUT).read()

    def post(self, path: str, form: dict[str, str]) -> None:
        self.opener.open(FRONTEND + path, urllib.parse.urlencode(form).encode(), timeout=TIMEOUT).read()


def home(shopper: Shopper) -> None:
    shopper.get("/")


def product(shopper: Shopper) -> None:
    shopper.get(f"/product/{PRODUCT}")


def currency(shopper: Shopper) -> None:
    for code in CURRENCIES:
        shopper.post("/setCurrency", {"currency_code": code})
        shopper.get(f"/product/{PRODUCT}")


def cart(shopper: Shopper) -> None:
    shopper.post("/cart", {"product_id": PRODUCT, "quantity": "1"})


def shipping(shopper: Shopper) -> None:
    shopper.post("/cart", {"product_id": PRODUCT, "quantity": "1"})
    shopper.get("/cart")


def checkout(shopper: Shopper) -> None:
    shopper.post("/cart", {"product_id": PRODUCT, "quantity": "1"})
    shopper.post("/cart/checkout", ORDER)


JOURNEYS = {"home": ("frontend", home), "product": ("productcatalogservice", product),
            "currency": ("currencyservice", currency), "cart": ("cartservice", cart),
            "shipping": ("shippingservice", shipping), "checkout": ("checkoutservice", checkout)}
state = {name: {"up": 0, "duration": 0.0, "probes": 0, "failures": 0} for name in JOURNEYS}
lock = threading.Lock()


def probe_once() -> None:
    """Run every journey once, each in a fresh session, and record the outcome."""
    for name, (_, journey) in JOURNEYS.items():
        started, ok = time.monotonic(), True
        try:
            journey(Shopper())
        except Exception:  # noqa: BLE001 - any failure of the journey is the measurement
            ok = False
        with lock:
            entry = state[name]
            entry.update(up=int(ok), duration=time.monotonic() - started)
            entry["probes"] += 1
            entry["failures"] += 0 if ok else 1


def render() -> str:
    """The metrics in Prometheus text format."""
    lines = []
    for metric, key, kind in (("journey_up", "up", "gauge"), ("journey_duration_seconds", "duration", "gauge"),
                              ("journey_probes_total", "probes", "counter"), ("journey_failures_total", "failures", "counter")):
        lines.append(f"# TYPE {metric} {kind}")
        with lock:
            lines += [f'{metric}{{journey="{name}",service="{JOURNEYS[name][0]}"}} {state[name][key]}' for name in JOURNEYS]
    return "\n".join(lines) + "\n"


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = render().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        return


def main() -> None:
    threading.Thread(target=HTTPServer(("", 9100), Metrics).serve_forever, daemon=True).start()
    while True:
        started = time.monotonic()
        probe_once()
        time.sleep(max(0.0, INTERVAL - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
