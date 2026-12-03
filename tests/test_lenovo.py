import json
import threading
import time
from datetime import date

import httpx
import pytest

from app import config, lenovo
from app.history import apply_changes
from app.models import Device, DeviceHistory
from fixtures import lenovo_mock  # tests/fixtures/lenovo_mock.py


@pytest.fixture
def mock_lenovo(monkeypatch):
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport())
    monkeypatch.setattr(config, "LENOVO_LOOKUP", True)


# ---------------------------------------------------------------- parser

def test_parse_newlines_commas_tabs_spaces():
    text = "PF0FAKE1\nsd0fake3, PF0FAKE2\tPF0FAKE4  PF0FAKE5;\r\n"
    assert lenovo.parse_serials(text) == ["PF0FAKE1", "SD0FAKE3", "PF0FAKE2", "PF0FAKE4", "PF0FAKE5"]


def test_parse_barcode_1s_prefix():
    assert lenovo.parse_serials("1S21HFS1D400PF0FAKE1") == ["PF0FAKE1"]
    assert lenovo.parse_serials("1s21hfs1d400pf0fake1") == ["PF0FAKE1"]


def test_parse_dedupes_keeping_order():
    assert lenovo.parse_serials("PF0FAKE1 1S21HFS1D400PF0FAKE1 pf0fake1 SD0FAKE3") == ["PF0FAKE1", "SD0FAKE3"]


def test_parse_empty_and_junk():
    assert lenovo.parse_serials("") == []
    assert lenovo.parse_serials(" \n,, \t") == []
    assert lenovo.parse_serials('"PF0FAKE1", S/N: SD0FAKE3 SN:PF0FAKE2') == ["PF0FAKE1", "SD0FAKE3", "PF0FAKE2"]


def test_parse_keeps_non_lenovo_serials():
    # Other makes have other lengths; only the 20-char 1S form is shortened.
    assert lenovo.parse_serials("CN0ABC12345678 5CG1234XYZ") == ["CN0ABC12345678", "5CG1234XYZ"]


@pytest.mark.parametrize("raw,expected", [
    ("SPF0FAKE1", "PF0FAKE1"),              # "S" + 8-char serial (ThinkPad label barcode)
    ("SPW0Q2JXT", "PW0Q2JXT"),
    ("SMZ0FAKE3", "MZ0FAKE3"),              # ThinkCentre
    ("SR90ABC12", "R90ABC12"),
    ("SSD00FAKE", "SD00FAKE"),              # "S" + a real serial that itself starts with S
    ("1S21QR001EUSPF0FAKE1", "PF0FAKE1"),   # "1S" + 10-char machine type/model + serial
    ("1s21hfs1d400pf0fake1", "PF0FAKE1"),
    ("  spf0fake1 \t", "PF0FAKE1"),         # lowercase and whitespace
    ("SD00FAKE", "SD00FAKE"),               # real 8-char serials starting with S stay as they are
    ("SD0113ND", "SD0113ND"),
    ("SD0FAKE3", "SD0FAKE3"),
    ("PF0FAKE1", "PF0FAKE1"),
    ("SABCDEFGH", "SABCDEFGH"),             # 9 letters: not a Lenovo serial, kept
    ("S12345678", "S12345678"),             # 9 digits: kept
    ("SPF6C7S0", "SPF6C7S0"),               # 8 chars: kept
    ("SPF0FAKE1X", "SPF0FAKE1X"),           # 10 chars (other makes): kept
    ("1S21QR001EUSPF6C7S0", "1S21QR001EUSPF6C7S0"),  # 19 chars: not the 1S form
    ("5CG1234XYZ", "5CG1234XYZ"),
    ("", ""),
])
def test_strip_barcode_prefix(raw, expected):
    assert lenovo.strip_barcode_prefix(raw) == expected


def test_parse_strips_s_prefix_everywhere():
    assert lenovo.parse_serials("SPF0FAKE1, smz0fake3\nSD00FAKE PF0FAKE1") == ["PF0FAKE1", "MZ0FAKE3", "SD00FAKE"]
    assert lenovo.normalize_serial(" S/N: SPF0FAKE1 ") == "PF0FAKE1"


# ---------------------------------------------------------------- mapping

@pytest.mark.parametrize("name,expected", [
    ("P14s Gen 4 (Type 21HF, 21HG) Laptop (ThinkPad) - Type 21HF", "ThinkPad P14s Gen 4"),
    ("E14 Gen 7 (Type 21T9, 21TA) Laptops (ThinkPad) - Type 21T9", "ThinkPad E14 Gen 7"),
    ("ThinkBook 16 G6 IRL - Type 21KH", "ThinkBook 16 G6 IRL"),
    ("Lenovo V15 G4 IRU - Type 83CC", "Lenovo V15 G4 IRU"),
    ("IdeaPad 5 2-in-1 16IAL10 - Type 83KS", "IdeaPad 5 2-in-1 16IAL10"),
    ("ThinkCentre M70q Gen 3 (Type 11T3, 11T4) Desktop (ThinkCentre) - Type 11T3", "ThinkCentre M70q Gen 3"),
    ("P16 Gen 2 (Type 21FA, 21FB) Laptop (ThinkPad®) - Type 21FA", "ThinkPad P16 Gen 2"),
    ("", ""),
])
def test_clean_model(name, expected):
    assert lenovo.clean_model(name) == expected


def test_category_for_group():
    assert lenovo.category_for("LAPTOPS-AND-NETBOOKS") == "Laptop"
    assert lenovo.category_for("DESKTOPS-AND-ALL-IN-ONES") == "Desktop"
    assert lenovo.category_for("WORKSTATIONS") == "Workstation"   # computer, form factor unknown: not guessed
    assert lenovo.category_for("WORKSTATIONS", "WORKSTATIONS/THINKSTATION-P-SERIES/THINKSTATION-P360/30FM") == "Desktop"
    assert lenovo.category_for("WORKSTATIONS", None, "P16 Gen 2 (Type 21FA) Laptop (ThinkPad)") == "Laptop"
    assert lenovo.category_for("MONITORS") == "Monitor"
    assert lenovo.category_for("ACCESSORIES") == "Other"
    assert lenovo.category_for(None) == "Other"


def test_map_ibase_p14s():
    data = lenovo_mock.load("lenovo_ibase_PF0FAKE1.json")["data"]
    assert lenovo.map_ibase(data) == {
        "manufacturer": "Lenovo", "category": "Laptop", "model": "ThinkPad P14s Gen 4",
        "cpu": "13th Generation Intel Core i5-1340P Processor", "memory": "16 GB DDR5-5600",
        "storage": "512 GB SSD PCIe", "os": "Windows 11 Pro",
        "warranty_start": date(2024, 12, 20), "warranty_end": date(2026, 12, 19),
    }


def test_map_ibase_two_memory_modules_and_latest_warranty():
    data = lenovo_mock.load("lenovo_ibase_PF0FAKE2.json")["data"]
    c = lenovo.map_ibase(data)
    assert c["model"] == "ThinkBook 16 G6 IRL"
    assert c["memory"] == "2x 8 GB DDR5-5200"
    assert c["warranty_start"] == date(2025, 3, 21)
    assert c["warranty_end"] == date(2027, 3, 20)  # upgrade warranty ends after base


def test_map_ibase_without_os_row():
    c = lenovo.map_ibase(lenovo_mock.load("lenovo_ibase_PF0FAKE4.json")["data"])
    # the fixture's ship-to country is blank (published repo): a blank country writes nothing
    assert "os" not in c and "ship_to" not in c and c["model"] == "Lenovo V15 G4 IRU"


def test_spec_strips_html_and_trademarks():
    spec = lenovo.parse_specification(
        "<table><tr><td>Processor</td><td>1x Intel&reg; Core™ i7 (R)<br>vPro®</td></tr>"
        "<tr><td>Wired Network</td><td>1x </td></tr></table>")
    assert spec == {"Processor": "Intel Core i7; vPro"}


# ---------------------------------------------------------------- HTTP

def test_fetch_success(mock_lenovo):
    r = lenovo.fetch("SD0FAKE3")
    assert r.error is None
    assert r.changes["model"] == "ThinkPad E14 Gen 7"
    assert r.changes["warranty_end"] == date(2026, 12, 1)


def test_fetch_not_found(mock_lenovo):
    r = lenovo.fetch("ZZZZ0000")
    assert r.error == "Serial not found at Lenovo" and r.changes == {}


def test_fetch_ibase_missing_keeps_partial(monkeypatch):
    def h(req):
        if req.url.path.endswith("/getproducts"):
            return httpx.Response(200, json=lenovo_mock.load("lenovo_products_PF0FAKE1.json"))
        return httpx.Response(200, json=lenovo_mock.load("lenovo_ibase_notfound.json"))
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(h))
    r = lenovo.fetch("PF0FAKE1")
    assert r.error and "not found" in r.error
    assert r.changes == {"manufacturer": "Lenovo", "category": "Laptop", "model": "ThinkPad P14s Gen 4"}


def test_fetch_sends_user_agent_and_machine_type(monkeypatch):
    seen = []

    def h(req):
        seen.append(req)
        return lenovo_mock.handler(req)
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(h))
    assert lenovo.fetch("PF0FAKE1").error is None
    assert all(r.headers["user-agent"] == "Mozilla/5.0" for r in seen)
    body = json.loads(seen[1].content)
    assert body == {"serialNumber": "PF0FAKE1", "machineType": "21HF", "country": "us", "language": "en"}


@pytest.mark.parametrize("exc,msg", [
    (httpx.ReadTimeout("t"), "Lenovo lookup timed out"),
    (httpx.ConnectError("c"), "Could not reach Lenovo"),
])
def test_fetch_network_errors_never_raise(monkeypatch, exc, msg):
    def h(req):
        raise exc
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(h))
    assert lenovo.fetch("PF0FAKE1").error == msg


def test_fetch_http_error_and_garbage(monkeypatch):
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(lambda r: httpx.Response(403, text="Access Denied")))
    assert lenovo.fetch("PF0FAKE1").error == "Lenovo returned HTTP 403"
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(lambda r: httpx.Response(200, text="<html>")))
    assert lenovo.fetch("PF0FAKE1").error == "Lenovo response not understood"


def test_fetch_many_limits_concurrency(monkeypatch):
    lock, active, peak = threading.Lock(), [0], [0]

    def h(req):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.02)
        with lock:
            active[0] -= 1
        return httpx.Response(200, json=[])
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(h))
    serials = [f"SER{i:05d}" for i in range(20)]
    results = lenovo.fetch_many(serials)
    assert set(results) == set(serials)
    assert 1 < peak[0] <= lenovo.MAX_CONCURRENT


# ---------------------------------------------------------------- applying

def _device(db, serial, **kw):
    d = Device(serial=serial, category="Workstation", status="In stock", disposition="", manual_fields=[], **kw)
    db.add(d)
    db.flush()
    return d


def test_lookup_devices_applies_and_logs_history(db, mock_lenovo):
    d = _device(db, "PF0FAKE1")
    status = lenovo.lookup_devices(db, [d])
    db.commit()
    assert status == {d.id: "ok"}
    assert d.model == "ThinkPad P14s Gen 4" and d.manufacturer == "Lenovo"
    assert d.lookup_source == "lenovo" and d.looked_up_at is not None and d.lookup_error is None
    actors = {h.actor for h in db.query(DeviceHistory).filter_by(device_id=d.id)}
    assert actors == {"lenovo-lookup"}


def test_lookup_skips_manual_fields(db, mock_lenovo):
    d = _device(db, "PF0FAKE1")
    apply_changes(db, d, {"model": "Custom name"}, actor="admin", manual=True)
    lenovo.lookup_devices(db, [d])
    assert d.model == "Custom name" and d.cpu.startswith("13th Generation")


def test_lookup_failure_records_error(db, mock_lenovo):
    d = _device(db, "ZZZZ0000")
    assert lenovo.lookup_devices(db, [d]) == {d.id: "error"}
    assert d.lookup_error == "Serial not found at Lenovo" and d.looked_up_at is not None


def test_lookup_disabled_leaves_pending(db, monkeypatch):
    monkeypatch.setattr(config, "LENOVO_LOOKUP", False)
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(lambda r: pytest.fail("network used")))
    d = _device(db, "PF0FAKE1")
    assert lenovo.lookup_devices(db, [d]) == {d.id: "skipped"}
    assert d.looked_up_at is None and d.model is None


def test_map_ibase_ship_to_country():
    import json
    data = json.loads(json.dumps(lenovo_mock.load("lenovo_ibase_PF0FAKE4.json")["data"]).replace(
        '"shipToCountry": ""', '"shipToCountry": "ZZ"'))
    assert lenovo.map_ibase(data)["ship_to"] == "ZZ"
