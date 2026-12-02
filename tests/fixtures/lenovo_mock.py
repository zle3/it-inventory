"""Offline stand-in for Lenovo's support API, built from the recorded fixtures in tests/fixtures/."""
import json
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent
KNOWN = ["PF0FAKE1", "SD0FAKE3", "PF0FAKE2", "PF0FAKE4", "PF0FAKE5"]


def load(name):
    return json.loads((FIXTURES / name).read_text())


def handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("user-agent") != "Mozilla/5.0":
        return httpx.Response(403, text="Access Denied")
    if request.url.path.endswith("/mse/getproducts"):
        serial = request.url.params.get("productId", "")
        if serial in KNOWN:
            return httpx.Response(200, json=load(f"lenovo_products_{serial}.json"))
        return httpx.Response(200, json=[])
    if request.url.path.endswith("/getIbaseInfo"):
        serial = json.loads(request.content)["serialNumber"]
        if serial in KNOWN:
            return httpx.Response(200, json=load(f"lenovo_ibase_{serial}.json"))
        return httpx.Response(200, json=load("lenovo_ibase_notfound.json"))
    return httpx.Response(404)


def transport(fn=handler):
    return httpx.MockTransport(fn)
