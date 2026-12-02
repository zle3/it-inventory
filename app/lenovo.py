"""Lenovo warranty/spec lookup and serial-number parsing.

Uses Lenovo's public support API (the same one pcsupport.lenovo.com uses):
  1. GET  .../mse/getproducts?productId=SERIAL      -> product id path; machine type = 4th path part
  2. POST .../upsell/redport/getIbaseInfo           -> product name, spec table, ship-to, warranties

Lookups never raise to the caller: failures end up as a short message in Device.lookup_error.
Only device data (serials, specs, warranty) is sent to or received from Lenovo.
"""
import html
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx

from app import config
from app.categories import computer_category
from app.history import apply_changes
from app.models import UNCLASSIFIED_COMPUTER

BASE_URL = "https://pcsupport.lenovo.com/us/en/api/v4"
PRODUCTS_URL = BASE_URL + "/mse/getproducts"
IBASE_URL = BASE_URL + "/upsell/redport/getIbaseInfo"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
TIMEOUT = 20.0
MAX_CONCURRENT = 5
ACTOR = "lenovo-lookup"

# Tests replace this with an httpx.MockTransport; None means the real network.
transport: httpx.BaseTransport | None = None


# ---------------------------------------------------------------- serial parsing

_SPLIT = re.compile(r"[\s,;]+")
_SN_PREFIX = re.compile(r"^(?:S/?N|SERIAL)[:#=]?", re.I)
_VALID = re.compile(r"^[A-Z0-9][A-Z0-9-]*$")


# Lenovo serial labels print the serial as a barcode with a prefix, and scanners type the prefix too:
#   "S"  + 8-char serial                                  SPF0FAKE1            -> PF0FAKE1
#   "1S" + 10-char machine type/model + 8-char serial     1S21QR001EUSPF0FAKE1 -> PF0FAKE1
# Lenovo PC serials are exactly 8 letters and digits (PF.., PW.., MZ.., R9.., SD..), so a 9-char token that is
# "S" + such a serial is the barcode form; 8-char serials that start with S (SD00FAKE) are real and kept.
# Checked against Lenovo with a real serial: getproducts finds "S<serial>" as product .../<serial> (fuzzy match),
# but getIbaseInfo (warranty/specs) only knows "<serial>". (Example serials in this file are made up.)
_BARCODE_S = re.compile(r"^S([A-Z0-9]{8})$")
_BARCODE_1S = re.compile(r"^1S[A-Z0-9]{10}([A-Z0-9]{8})$")
_LETTER_AND_DIGIT = re.compile(r"^(?=.*[A-Z])(?=.*[0-9])")


def strip_barcode_prefix(serial: str) -> str:
    """The one place Lenovo barcode prefixes are removed. Upper-cases and trims; other serials are unchanged.

    'SPF0FAKE1' -> 'PF0FAKE1', '1S21QR001EUSPF0FAKE1' -> 'PF0FAKE1', 'SD00FAKE' -> 'SD00FAKE' (real serial).
    For the short 'S' form the remainder must mix letters and digits, like Lenovo serials, so a 9-letter word
    or a 9-digit number from another make is left alone.
    """
    s = (serial or "").strip().upper()
    if m := _BARCODE_1S.match(s):
        return m.group(1)
    if (m := _BARCODE_S.match(s)) and _LETTER_AND_DIGIT.match(m.group(1)):
        return m.group(1)
    return s


def normalize_serial(token: str) -> str:
    """One scanned/typed token -> serial ('' if it is not serial-like). Lenovo barcode prefixes are removed
    (see strip_barcode_prefix)."""
    s = (token or "").strip().strip("\"'`").upper()
    s = _SN_PREFIX.sub("", s).strip(":#=")
    s = strip_barcode_prefix(s)
    return s if _VALID.match(s) else ""


def parse_serials(text: str) -> list[str]:
    """Pasted text with serials separated by newlines/commas/semicolons/whitespace -> unique serials, input order."""
    out, seen = [], set()
    for token in _SPLIT.split(text or ""):
        s = normalize_serial(token)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


# ---------------------------------------------------------------- mapping Lenovo data to Device fields

_TM = re.compile(r"[®™©]|\((?:R|TM|C)\)", re.I)
_TAG = re.compile(r"<[^>]+>")


def _clean_text(s: str | None) -> str:
    s = html.unescape(s or "")
    s = _TM.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([;,])", r"\1", s)
    s = re.sub(r"^1x\s*", "", s, flags=re.I)
    return s.strip()


def parse_specification(spec_html: str | None) -> dict[str, str]:
    """Lenovo's <table class='ModelSpecification'> -> {label: value}. Several cells for one label
    (e.g. two memory modules) are joined; identical ones are counted ('2x 8 GB DDR5-5200')."""
    result: dict[str, str] = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", spec_html or "", flags=re.I | re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.I | re.S)
        if len(cells) < 2:
            continue
        label = _clean_text(_TAG.sub(" ", cells[0]))
        values = []
        for c in cells[1:]:
            c = re.sub(r"<br\s*/?>", "; ", c, flags=re.I)
            v = _clean_text(_TAG.sub(" ", c)).strip("; ").strip()
            if v:
                values.append(v)
        if not label or not values:
            continue
        if len(values) > 1 and len(set(values)) == 1:
            result[label] = f"{len(values)}x {values[0]}"
        else:
            result[label] = " + ".join(values)
    return result


def clean_model(product_name: str | None) -> str:
    """'P14s Gen 4 (Type 21HF, 21HG) Laptop (ThinkPad) - Type 21HF' -> 'ThinkPad P14s Gen 4'.
    'ThinkBook 16 G6 IRL - Type 21KH' -> 'ThinkBook 16 G6 IRL'."""
    name = _clean_text(product_name)
    if not name:
        return ""
    name = re.sub(r"\s+-\s+Type\s+\w+\s*$", "", name, flags=re.I)
    # Brand in parentheses, e.g. "(ThinkPad)"; ignore "(Type ...)" groups.
    brand = ""
    for group in re.findall(r"\(([^()]*)\)", name):
        if not re.match(r"\s*type\b", group, re.I) and re.fullmatch(r"[A-Za-z][A-Za-z ]{1,30}", group.strip()):
            brand = group.strip()
    m = re.search(r"\s*\(Type\b", name, flags=re.I)
    base = name[:m.start()] if m else re.sub(r"\s*\([^()]*\)", "", name)
    base = re.sub(r"\s+(Laptops?|Notebooks?|Desktops?|Workstations?)$", "", base.strip(), flags=re.I).strip()
    if brand and not base.lower().startswith(brand.lower()):
        base = f"{brand} {base}"
    return base[:200]


def _strip_paren_suffix(s: str) -> str:
    """'Windows 11 Pro(EN:English)' -> 'Windows 11 Pro'; 'i5-1340P Processor(Core i5-1340P)' -> '... Processor'."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", s).strip() or s


def category_for(group: str | None, *texts: str | None) -> str:
    """Lenovo product group (first part of the product path) -> category. Computers become Laptop or Desktop via
    app.categories.computer_category on the group, product path and product name (e.g. LAPTOPS-AND-NETBOOKS ->
    Laptop, DESKTOPS-AND-ALL-IN-ONES -> Desktop, WORKSTATIONS/THINKSTATION-... -> Desktop); a computer it cannot
    place stays "Workstation" (unclassified)."""
    g = (group or "").upper()
    if any(k in g for k in ("LAPTOP", "DESKTOP", "WORKSTATION")):
        return computer_category(group, *texts) or UNCLASSIFIED_COMPUTER
    if "MONITOR" in g:
        return "Monitor"
    return "Other"


def _date(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def map_ibase(data: dict, product_id: str = "") -> dict:
    """getIbaseInfo 'data' object -> Device field changes (only fields Lenovo actually gave)."""
    info = data.get("machineInfo") or {}
    spec = parse_specification(info.get("specification"))
    changes: dict = {"manufacturer": "Lenovo"}
    group = info.get("group") or (product_id.split("/")[0] if product_id else "")
    if group:
        changes["category"] = category_for(group, product_id, info.get("productName"))
    if model := clean_model(info.get("productName")):
        changes["model"] = model
    if cpu := spec.get("Processor"):
        changes["cpu"] = _strip_paren_suffix(cpu)[:200]
    if mem := spec.get("Memory"):
        changes["memory"] = mem[:120]
    if storage := spec.get("Hard Drive") or spec.get("Storage"):
        changes["storage"] = storage[:120]
    if os_ := spec.get("Operating System"):
        changes["os"] = _strip_paren_suffix(os_)[:120]
    if ship := (info.get("shipToCountry") or "").strip():
        changes["ship_to"] = ship[:10]
    warranties = (data.get("baseWarranties") or []) + (data.get("upgradeWarranties") or [])
    starts = [d for w in warranties if (d := _date(w.get("startDate")))]
    ends = [d for w in warranties if (d := _date(w.get("endDate")))]
    if starts:
        changes["warranty_start"] = min(starts)
    if ends:
        changes["warranty_end"] = max(ends)
    return changes


# ---------------------------------------------------------------- HTTP

@dataclass
class LookupResult:
    serial: str
    changes: dict = field(default_factory=dict)
    error: str | None = None   # None = full success
    product_id: str = ""       # Lenovo product path, e.g. "LAPTOPS-AND-NETBOOKS/.../21HFS1D400/PF0FAKE1"


def _client() -> httpx.Client:
    return httpx.Client(transport=transport, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)


def fetch(serial: str, client: httpx.Client | None = None) -> LookupResult:
    """Look one serial up at Lenovo. Never raises."""
    own = client is None
    client = client or _client()
    try:
        return _fetch(serial, client)
    except httpx.TimeoutException:
        return LookupResult(serial, error="Lenovo lookup timed out")
    except httpx.HTTPError:
        return LookupResult(serial, error="Could not reach Lenovo")
    except Exception:  # unexpected response shape; keep message generic
        return LookupResult(serial, error="Lenovo response not understood")
    finally:
        if own:
            client.close()


def _fetch(serial: str, client: httpx.Client) -> LookupResult:
    r = client.get(PRODUCTS_URL, params={"productId": serial})
    if r.status_code != 200:
        return LookupResult(serial, error=f"Lenovo returned HTTP {r.status_code}")
    items = r.json() or []
    item = next((i for i in items if str(i.get("Id", "")).upper().endswith("/" + serial)), None)
    if item is None:
        item = next((i for i in items if i.get("Type") == "Product.Serial"), None)
    if item is None:
        return LookupResult(serial, error="Serial not found at Lenovo")
    product_id = str(item.get("Id", ""))
    parts = product_id.split("/")
    machine_type = parts[3] if len(parts) > 3 else ""
    # Fallback data from the product search alone, used if the warranty call fails.
    partial = {"manufacturer": "Lenovo", "category": category_for(parts[0], product_id, item.get("Name"))}
    found = {"product_id": product_id}
    if model := clean_model(item.get("Name")):
        partial["model"] = model
    if not machine_type:
        return LookupResult(serial, partial, error="Lenovo did not return a machine type", **found)
    r = client.post(IBASE_URL, json={"serialNumber": serial, "machineType": machine_type,
                                     "country": "us", "language": "en"})
    if r.status_code != 200:
        return LookupResult(serial, partial, error=f"Warranty lookup: Lenovo returned HTTP {r.status_code}", **found)
    body = r.json() or {}
    data = body.get("data")
    if body.get("code") not in (0, None) or not data or not data.get("machineInfo"):
        return LookupResult(serial, partial, error="Warranty/specs not found at Lenovo", **found)
    changes = map_ibase(data, product_id)
    for k, v in partial.items():
        changes.setdefault(k, v)
    return LookupResult(serial, changes, **found)


def fetch_many(serials: list[str]) -> dict[str, LookupResult]:
    """Look serials up concurrently (at most MAX_CONCURRENT at a time)."""
    if not serials:
        return {}
    with _client() as client, ThreadPoolExecutor(max_workers=MAX_CONCURRENT) as pool:
        results = list(pool.map(lambda s: fetch(s, client), serials))
    return {r.serial: r for r in results}


# ---------------------------------------------------------------- applying to devices

def apply_result(db, device, result: LookupResult) -> list[str]:
    changed = apply_changes(db, device, result.changes, actor=ACTOR) if result.changes else []
    device.lookup_source = "lenovo"
    if result.product_id:
        device.vendor_product_id = result.product_id[:300]
    device.looked_up_at = datetime.now(timezone.utc)
    device.lookup_error = result.error[:500] if result.error else None
    return changed


def lookup_devices(db, devices) -> dict[int, str]:
    """Look devices up at Lenovo and apply the results. Returns {device.id: 'ok'|'error'|'skipped'}.

    With config.LENOVO_LOOKUP off nothing is fetched and devices stay pending ('skipped').
    The caller commits.
    """
    devices = list(devices)
    if not config.LENOVO_LOOKUP:
        return {d.id: "skipped" for d in devices}
    results = fetch_many(list(dict.fromkeys(d.serial for d in devices)))
    status = {}
    for d in devices:
        r = results.get(d.serial) or LookupResult(d.serial, error="Lookup did not run")
        apply_result(db, d, r)
        status[d.id] = "error" if r.error else "ok"
    return status
