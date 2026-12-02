from datetime import date
from decimal import Decimal

import pytest

from app import config, lenovo
from app.history import apply_changes
from app.models import DEVICE_FIELDS, Device, DeviceHistory
from fixtures import lenovo_mock  # tests/fixtures/lenovo_mock.py


@pytest.fixture
def mock_lenovo(monkeypatch):
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport())
    monkeypatch.setattr(config, "LENOVO_LOOKUP", True)


def _device(db, serial, **kw):
    kw = {"category": "Workstation", "status": "In stock", "disposition": "", "manual_fields": []} | kw
    d = Device(serial=serial, **kw)
    db.add(d)
    db.commit()
    return d


def _by_serial(db, serial):
    db.expire_all()
    return db.query(Device).filter_by(serial=serial).one_or_none()


def _csv(client, text, lookup=False, bom=False):
    data = (("﻿" if bom else "") + text).encode("utf-8")
    form = {"lookup": "1"} if lookup else {}
    return client.post("/imports/csv", files={"file": ("devices.csv", data, "text/csv")}, data=form)


# ---------------------------------------------------------------- page

def test_import_page(client):
    r = client.get("/imports")
    assert r.status_code == 200
    assert 'action="/imports/serials"' in r.text and 'action="/imports/csv"' in r.text
    assert "/imports/template.csv" in r.text


def test_template_csv(client):
    r = client.get("/imports/template.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.strip() == ",".join(DEVICE_FIELDS)


# ---------------------------------------------------------------- serials

def test_serials_create_skip_existing_lookup_off(client, db):
    _device(db, "SD0FAKE3")
    r = client.post("/imports/serials", data={"serials": "1S21HFS1D400PF0FAKE1\nsd0fake3, PF0FAKE1"})
    assert r.status_code == 200
    assert "1 created, 1 already existed" in r.text
    assert "skipped" in r.text
    d = _by_serial(db, "PF0FAKE1")
    assert d.category == "Workstation" and d.status == "In stock" and d.looked_up_at is None
    assert db.query(DeviceHistory).filter_by(device_id=d.id, field="created", actor="import").count() == 1


def test_serials_lookup_new_only(client, db, mock_lenovo):
    _device(db, "SD0FAKE3")
    r = client.post("/imports/serials", data={"serials": "PF0FAKE1 SD0FAKE3 ZZZZ0000"})
    assert r.status_code == 200
    assert "ThinkPad P14s Gen 4" in r.text
    assert "Serial not found at Lenovo" in r.text
    assert _by_serial(db, "PF0FAKE1").warranty_end == date(2026, 12, 19)
    assert _by_serial(db, "SD0FAKE3").looked_up_at is None  # existing, no refresh asked
    assert _by_serial(db, "ZZZZ0000").lookup_error == "Serial not found at Lenovo"


def test_serials_refresh_existing(client, db, mock_lenovo):
    _device(db, "SD0FAKE3")
    client.post("/imports/serials", data={"serials": "SD0FAKE3", "refresh_existing": "1"})
    assert _by_serial(db, "SD0FAKE3").model == "ThinkPad E14 Gen 7"


def test_serials_empty_text(client):
    r = client.post("/imports/serials", data={"serials": "  \n "})
    assert r.status_code == 200 and "No serial numbers found" in r.text


# ---------------------------------------------------------------- CSV

def test_csv_upsert_with_bom_and_header_normalisation(client, db):
    _device(db, "EXIST001", location="Old")
    text = ("Serial,Asset Tag,LOCATION,purchase_date,Purchase Cost,release_year,status,Category,Extra Column\n"
            "exist001,AT-1,Shelf 2,3/15/2024,\"$1,234.50\",2023,deployed,workstation,x\n"
            "NEW00001,,Room 5,2024-01-02,10,,,monitor,\n")
    r = _csv(client, text, bom=True)
    assert r.status_code == 200, r.text
    assert "1 created, 1 updated" in r.text and "extra_column" in r.text
    e = _by_serial(db, "EXIST001")
    assert (e.location, e.asset_tag, e.status, e.purchase_date, e.purchase_cost, e.release_year) == (
        "Shelf 2", "AT-1", "Deployed", date(2024, 3, 15), Decimal("1234.50"), 2023)
    assert e.manual_fields == []
    assert {h.actor for h in db.query(DeviceHistory).filter_by(device_id=e.id)} == {"import"}
    n = _by_serial(db, "NEW00001")
    assert n.category == "Monitor" and n.status == "In stock" and n.location == "Room 5"


def test_csv_row_errors_do_not_block_other_rows(client, db):
    text = ("serial,purchase_date,release_year,purchase_cost,status\n"
            "GOOD0001,2024-05-01,,,\n"
            "BAD00001,31/31/2024,,,\n"
            "BAD00002,,twenty,,\n"
            "BAD00003,,,abc,\n"
            "BAD00004,,,,Lost\n"
            ",2024-01-01,,,\n"
            "GOOD0002,,,,\n"
            "GOOD0002,,,,\n")
    r = _csv(client, text)
    assert r.status_code == 200
    assert "2 created" in r.text and "6 rows with errors" in r.text
    assert "purchase_date is not a valid date" in r.text
    assert "release_year must be a whole number" in r.text
    assert "purchase_cost must be a number" in r.text
    assert "status must be one of" in r.text
    assert "serial is missing" in r.text and "more than once" in r.text
    assert "31/31/2024" not in r.text  # values are never echoed
    assert _by_serial(db, "GOOD0001") and _by_serial(db, "GOOD0002")
    assert _by_serial(db, "BAD00001") is None


def test_csv_respects_manual_fields(client, db):
    d = _device(db, "LOCK0001")
    apply_changes(db, d, {"location": "Hand set"}, actor="admin", manual=True)
    db.commit()
    _csv(client, "serial,location,notes\nLOCK0001,From CSV,note\n")
    d = _by_serial(db, "LOCK0001")
    assert d.location == "Hand set" and d.notes == "note"


def test_csv_duplicate_asset_tag(client, db):
    _device(db, "HAS00001", asset_tag="TAG-1")
    r = _csv(client, "serial,asset_tag\nNEW00002,TAG-1\nNEW00003,TAG-2\nNEW00004,TAG-2\n")
    assert "asset_tag is already used" in r.text
    assert _by_serial(db, "NEW00002") is None and _by_serial(db, "NEW00003").asset_tag == "TAG-2"
    assert _by_serial(db, "NEW00004") is None


def test_csv_too_long_value(client, db):
    r = _csv(client, "serial,ship_to\nLONG0001,ABCDEFGHIJKLMNOP\n")
    assert "ship_to is longer than 10 characters" in r.text


def test_csv_without_serial_column_or_bad_encoding(client):
    assert "needs a &#39;serial&#39; column" in _csv(client, "model\nX\n").text
    r = client.post("/imports/csv", files={"file": ("x.csv", "serial\nä\n".encode("latin-1"), "text/csv")})
    assert "UTF-8" in r.text


def test_csv_lookup_after_import_only_lenovo_or_unknown(client, db, mock_lenovo):
    text = "serial,manufacturer\nPF0FAKE1,\nSD0FAKE3,Lenovo\nPF0FAKE2,Dell\n"
    r = _csv(client, text, lookup=True)
    assert r.status_code == 200
    assert _by_serial(db, "PF0FAKE1").model == "ThinkPad P14s Gen 4"
    assert _by_serial(db, "SD0FAKE3").model == "ThinkPad E14 Gen 7"
    other = _by_serial(db, "PF0FAKE2")
    assert other.model is None and other.looked_up_at is None


# ---------------------------------------------------------------- lookups

def test_lookup_one_redirects(client, db, mock_lenovo):
    d = _device(db, "PF0FAKE5")
    r = client.post(f"/devices/{d.id}/lookup", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/devices/{d.id}"
    assert _by_serial(db, "PF0FAKE5").model == "IdeaPad 5 2-in-1 16IAL10"


def test_lookup_one_404(client):
    assert client.post("/devices/999/lookup", follow_redirects=False).status_code == 404


def test_lookup_one_never_raises(client, db, monkeypatch):
    import httpx
    monkeypatch.setattr(config, "LENOVO_LOOKUP", True)

    def boom(req):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(lenovo, "transport", lenovo_mock.transport(boom))
    d = _device(db, "PF0FAKE1")
    assert client.post(f"/devices/{d.id}/lookup", follow_redirects=False).status_code == 303
    assert _by_serial(db, "PF0FAKE1").lookup_error == "Could not reach Lenovo"


def test_lookup_pending(client, db, mock_lenovo):
    from datetime import datetime, timezone
    never = _device(db, "PF0FAKE1")
    failed = _device(db, "SD0FAKE3", manufacturer="Lenovo", lookup_error="timeout",
                     looked_up_at=datetime.now(timezone.utc))
    done = _device(db, "PF0FAKE2", manufacturer="Lenovo", looked_up_at=datetime.now(timezone.utc))
    dell = _device(db, "DELL0001", manufacturer="Dell")
    assert "2 pending Lenovo lookup(s)" in client.get("/imports").text
    tab = client.get("/imports/pending").text
    assert "2 device(s)" in tab and "PF0FAKE1" in tab and "SD0FAKE3" in tab and "DELL0001" not in tab
    assert 'aria-label="2 pending"' in tab and 'aria-current="page">Add devices</a>' in tab
    assert "Retry pending" not in client.get("/imports").text and 'action="/imports/lookup-pending"' not in client.get("/imports").text
    r0 = client.post("/imports/lookup-pending", follow_redirects=False)
    assert r0.status_code == 303 and r0.headers["location"] == "/imports/pending?done=2&ok=2"
    r = client.get(r0.headers["location"])
    assert r.status_code == 200 and "2 pending devices, 2 looked up successfully" in r.text
    db.expire_all()
    assert never.lookup_error is None and never.model == "ThinkPad P14s Gen 4"
    assert failed.lookup_error is None and failed.model == "ThinkPad E14 Gen 7"
    assert done.model is None and dell.looked_up_at is None


# ---------------------------------------------------------------- Lenovo barcode "S" prefix

def test_scan_strips_lenovo_s_prefix_and_lookup_works(client, db, mock_lenovo):
    client.post("/scan", data={"serial": "SPF0FAKE1\r\n"})
    d = _by_serial(db, "PF0FAKE1")
    assert d is not None and _by_serial(db, "SPF0FAKE1") is None
    client.post("/scan", data={"serial": "PF0FAKE1"})          # same device when typed without the prefix
    assert db.query(Device).count() == 1
    r = client.post("/imports/serials", data={"serials": "SPF0FAKE1", "refresh_existing": "1"})
    assert "existing" in r.text
    d = _by_serial(db, "PF0FAKE1")
    assert d.lookup_error is None and d.warranty_end is not None


def test_scan_keeps_real_serial_starting_with_s(client, db):
    client.post("/scan", data={"serial": "SD0FAKE3"})
    assert _by_serial(db, "SD0FAKE3") is not None


def test_serial_import_strips_s_prefix(client, db, mock_lenovo):
    r = client.post("/imports/serials", data={"serials": "SPF0FAKE1\nsSD0FAKE3\n1S21HFS1D400PF0FAKE2"})
    assert r.status_code == 200
    assert sorted(d.serial for d in db.query(Device)) == ["PF0FAKE1", "PF0FAKE2", "SD0FAKE3"]
    assert all(d.lookup_error is None for d in db.query(Device))


def test_csv_strips_s_prefix(client, db):
    _device(db, "FAKE0001")
    r = _csv(client, "serial,location\nSFAKE0001,Shelf A\nsfake0002,Shelf B\nSD00FAKE,Shelf C\n")
    assert r.status_code == 200
    assert _by_serial(db, "FAKE0001").location == "Shelf A"
    assert _by_serial(db, "FAKE0002") is not None and _by_serial(db, "SD00FAKE") is not None
    assert db.query(Device).count() == 3


# ---------------------------------------------------------------- status for new devices (Scan / serial import)

def test_scan_default_status_is_needs_review(client, db):
    page = client.get("/scan").text
    assert 'class="pill p-orange">Needs review' in page and "Status for new devices" in page
    client.post("/scan", data={"serial": "FAKE0001"})
    assert _by_serial(db, "FAKE0001").status == "Needs review"


def test_scan_choose_new_persists_across_scans(client, db):
    r = client.post("/scan/status", data={"new_status": "New"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scan"
    page = client.get("/scan").text
    assert 'value="New" class="primary" aria-pressed="true"' in page
    assert 'New devices are added as <span class="pill p-pink">New</span>' in page
    assert 'name="new_status" value="New"' in page        # carried with every scan
    for s in ("FAKE0001", "FAKE0002", "FAKE0003"):        # no status sent: the remembered choice applies
        client.post("/scan", data={"serial": s})
    assert {d.status for d in db.query(Device)} == {"New"}
    assert [h.actor for h in db.query(DeviceHistory).filter_by(field="created")] == ["scan"] * 3
    client.post("/scan", data={"serial": "FAKE0004", "new_status": "Needs review"})  # switch back
    client.post("/scan", data={"serial": "FAKE0005"})
    assert _by_serial(db, "FAKE0004").status == "Needs review" and _by_serial(db, "FAKE0005").status == "Needs review"


def test_scan_existing_device_status_unchanged(client, db):
    _device(db, "FAKE0001", status="Deployed")
    page = client.post("/scan", data={"serial": "FAKE0001", "new_status": "New"}).text
    assert "already in the inventory (Deployed)" in page
    assert _by_serial(db, "FAKE0001").status == "Deployed"
    assert db.query(DeviceHistory).count() == 0


def test_scan_unknown_status_falls_back_to_default(client, db):
    client.post("/scan", data={"serial": "FAKE0001", "new_status": "Disposed"})
    assert _by_serial(db, "FAKE0001").status == "Needs review"


@pytest.mark.parametrize("choice,expected", [(None, "In stock"), ("Needs review", "Needs review"), ("New", "New"),
                                             ("Disposed", "In stock")])
def test_serial_import_status_for_new_devices(client, db, choice, expected):
    _device(db, "FAKE0001", status="Deployed")
    form = {"serials": "FAKE0001 FAKE0002"} | ({"new_status": choice} if choice else {})
    r = client.post("/imports/serials", data=form)
    assert r.status_code == 200
    assert _by_serial(db, "FAKE0002").status == expected
    assert _by_serial(db, "FAKE0001").status == "Deployed"     # existing device not changed
    assert f'<option selected>{expected}</option>' in client.get("/imports").text   # remembered for the next batch


def test_new_status_pill_and_filter(client, db):
    _device(db, "FAKE0001", status="New")
    page = client.get("/devices").text
    assert '<span class="pill p-pink">New</span>' in page
    assert "FAKE0001" in client.get("/devices?status=New").text
    assert "FAKE0001" not in client.get("/devices?hide=New").text


def test_new_status_not_touched_by_reviews(client, db):
    from app import checklist
    d = _device(db, "FAKE0001", status="New", manufacturer="Lenovo")
    assert "FAKE0001" not in client.get("/reviews").text
    client.post(f"/devices/{d.id}/review")
    client.post("/reviews/1", data={f"r_{k}": "pass" for k in checklist.ITEMS} | {"action": "complete"})
    assert _by_serial(db, "FAKE0001").status == "New"


# ---------------------------------------------------------------- Workstation split (Desktop / Laptop)

def test_scan_creates_unclassified_and_lookup_sets_laptop(client, db, mock_lenovo):
    client.post("/scan", data={"serial": "PF0FAKE1"})
    d = _by_serial(db, "PF0FAKE1")
    assert d.category == "Workstation"          # form factor unknown until the lookup
    client.post("/imports/serials", data={"serials": "PF0FAKE1", "refresh_existing": "1"})
    d = _by_serial(db, "PF0FAKE1")
    assert d.category == "Laptop"
    assert db.query(DeviceHistory).filter_by(device_id=d.id, field="category", actor="lenovo-lookup",
                                             old_value="Workstation", new_value="Laptop").count() == 1


def test_csv_legacy_workstation_mapped_from_model(client, db):
    _device(db, "OLD00001", model="OptiPlex 7010")
    text = ("serial,category,model\n"
            "NEWLAP01,Workstation,ThinkPad T14 Gen 3\n"
            "NEWDSK01,workstation,ThinkCentre M70q\n"
            "NEWUNK01,Workstation,Mystery 9000\n"
            "OLD00001,Workstation,\n"            # model taken from the existing device
            "NEWEXP01,Laptop,OptiPlex 7010\n")   # an explicit Desktop/Laptop is kept as given
    r = _csv(client, text)
    assert r.status_code == 200 and "0 rows with errors" in r.text, r.text
    got = {s: _by_serial(db, s).category for s in ("NEWLAP01", "NEWDSK01", "NEWUNK01", "OLD00001", "NEWEXP01")}
    assert got == {"NEWLAP01": "Laptop", "NEWDSK01": "Desktop", "NEWUNK01": "Workstation",
                   "OLD00001": "Desktop", "NEWEXP01": "Laptop"}


def test_csv_bad_category_lists_current_ones_only(client, db):
    r = _csv(client, "serial,category\nBADCAT01,Server\n")
    assert "category must be one of: Desktop, Laptop, Monitor" in r.text


def test_tabs_on_all_add_device_pages(client):
    for url in ("/scan", "/imports", "/imports/pending"):
        page = client.get(url).text
        assert 'href="/scan"' in page and 'href="/imports"' in page and 'href="/imports/pending"' in page
        assert "Pending lookups" in page and 'aria-current="page">Add devices</a>' in page


# ---------------------------------------------------------------- scan device type

def test_scan_ipad_type_sets_category_and_skips_lenovo(client, db, mock_lenovo):
    client.post("/scan", data={"serial": "DMPFAKE0001", "scan_type": "iPad"})
    d = _by_serial(db, "DMPFAKE0001")
    assert d.category == "Tablet" and d.manufacturer == "Apple"
    assert d.looked_up_at is None and d.lookup_error is None
    client.post("/imports/lookup-pending")
    d = _by_serial(db, "DMPFAKE0001")
    assert d.looked_up_at is None and d.lookup_error is None
    assert "DMPFAKE0001" not in client.get("/imports/pending").text


def test_scan_default_type_unchanged(client, db):
    client.post("/scan", data={"serial": "PF0FAKE9"})
    d = _by_serial(db, "PF0FAKE9")
    assert d.category == "Workstation" and d.manufacturer is None


def test_scan_type_stays_selected(client, db):
    r = client.post("/scan/type", data={"scan_type": "iPad"}, follow_redirects=False)
    assert r.status_code == 303
    client.post("/scan", data={"serial": "DMPFAKE0002"})   # no field: cookie keeps iPad
    assert _by_serial(db, "DMPFAKE0002").category == "Tablet"
    page = client.get("/scan").text
    assert 'name="scan_type" value="iPad"' in page
    client.post("/scan/type", data={"scan_type": "bogus"})
    assert 'name="scan_type" value="Computer"' in client.get("/scan").text


def test_bulk_sets_category_and_manufacturer(client, db):
    a = _device(db, "DMPFAKE0003")
    client.post("/devices/bulk", data={"ids": [a.id], "category": "Tablet", "manufacturer": "Apple"})
    a = _by_serial(db, "DMPFAKE0003")
    assert a.category == "Tablet" and a.manufacturer == "Apple"


# ---------------------------------------------------------------- Scan: Deployed (field audit)

def test_scan_deployed_choice_offered_and_persists(client, db):
    assert 'name="new_status" value="Deployed"' in client.get("/scan").text
    client.post("/scan/status", data={"new_status": "Deployed"})
    page = client.get("/scan").text
    assert 'value="Deployed" class="primary" aria-pressed="true"' in page
    client.post("/scan", data={"serial": "FAKE0001"})
    assert _by_serial(db, "FAKE0001").status == "Deployed"


def test_scan_existing_moved_to_deployed(client, db):
    _device(db, "FAKE0001", status="In stock")
    page = client.post("/scan", data={"serial": "FAKE0001", "new_status": "Deployed"}).text
    assert "now set to" in page and _by_serial(db, "FAKE0001").status == "Deployed"
    assert [(h.actor, h.new_value) for h in db.query(DeviceHistory).filter_by(field="status")] == [("scan", "Deployed")]


def test_scan_existing_already_deployed(client, db):
    _device(db, "FAKE0001", status="Deployed")
    page = client.post("/scan", data={"serial": "FAKE0001", "new_status": "Deployed"}).text
    assert "already Deployed" in page and db.query(DeviceHistory).count() == 0


def test_scan_existing_disposed_cannot_be_deployed(client, db):
    _device(db, "FAKE0001", status="Disposed")
    page = client.post("/scan", data={"serial": "FAKE0001", "new_status": "Deployed"}).text
    assert "not changed" in page and _by_serial(db, "FAKE0001").status == "Disposed"


def test_bulk_sets_model_only_on_selected_blank_unchanged_history(client, db):
    from app.models import DeviceHistory
    a, b = _device(db, "DMPFAKE0101"), _device(db, "DMPFAKE0102")
    client.post("/devices/bulk", data={"ids": [a.id], "model": "Fake Model X"})
    assert _by_serial(db, "DMPFAKE0101").model == "Fake Model X"
    assert _by_serial(db, "DMPFAKE0102").model != "Fake Model X"
    assert "model" in _by_serial(db, "DMPFAKE0101").manual_fields
    db.expire_all()
    assert db.query(DeviceHistory).filter_by(device_id=a.id, field="model", new_value="Fake Model X").count() == 1
    client.post("/devices/bulk", data={"ids": [a.id], "model": "", "comment": "c"})
    assert _by_serial(db, "DMPFAKE0101").model == "Fake Model X"
