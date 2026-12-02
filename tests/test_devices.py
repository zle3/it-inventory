"""Device pages. Fake data only."""
from datetime import date
from decimal import Decimal

from app import crypto
from app.history import record_assignment
from app.models import Device, DeviceHistory, Person


def _add(db, **kw):
    d = Device(**kw)
    db.add(d); db.flush()
    return d


def test_create_device_normalizes_and_logs(client, db):
    r = client.post("/devices", data={"serial": "  pf0abc12 ", "category": "Laptop", "status": "In stock",
                                      "asset_tag": "", "warranty_end": "2027-03-01", "purchase_cost": "1234.5",
                                      "release_year": "2023", "model": "ThinkPad T14"}, follow_redirects=False)
    assert r.status_code == 303
    d = db.query(Device).one()
    assert d.serial == "PF0ABC12" and d.asset_tag is None
    assert d.warranty_end == date(2027, 3, 1) and d.purchase_cost == Decimal("1234.50") and d.release_year == 2023
    assert "model" in d.manual_fields and "serial" not in d.manual_fields
    rows = db.query(DeviceHistory).all()
    assert [h.field for h in rows] == ["created"]
    assert r.headers["location"] == f"/devices/{d.id}?saved=1"


def test_device_form_strips_lenovo_barcode_prefix(client, db):
    form = {"category": "Laptop", "status": "In stock"}
    client.post("/devices", data={**form, "serial": " spf0abc12 "})
    client.post("/devices", data={**form, "serial": "SD00FAKE"})
    assert sorted(d.serial for d in db.query(Device)) == ["PF0ABC12", "SD00FAKE"]
    r = client.post("/devices", data={**form, "serial": "1S21QR001EUSPF0ABC12"})
    assert r.status_code == 400 and db.query(Device).count() == 2   # same device, prefix removed


def test_new_device_form_defaults_to_in_stock(client, db):
    from app.models import STATUSES
    assert STATUSES[0] == "New"
    assert '<option value="In stock" selected>' in client.get("/devices/new").text
    client.post("/devices", data={"serial": "FAKE0009", "category": "Laptop"})
    assert db.query(Device).filter_by(serial="FAKE0009").one().status == "In stock"


def test_create_validation_errors(client, db):
    _add(db, serial="DUP1", asset_tag="AT-1")
    r = client.post("/devices", data={"serial": ""})
    assert r.status_code == 400 and "Serial is required" in r.text
    r = client.post("/devices", data={"serial": "dup1"})
    assert r.status_code == 400 and "already used" in r.text
    r = client.post("/devices", data={"serial": "NEW1", "asset_tag": "AT-1"})
    assert r.status_code == 400 and "Asset tag" in r.text
    r = client.post("/devices", data={"serial": "NEW1", "warranty_end": "01/02/2027", "purchase_cost": "abc"})
    assert r.status_code == 400 and "date like" in r.text and "amount like" in r.text
    assert db.query(Device).count() == 1


def test_edit_uses_history_and_manual(client, db):
    d = _add(db, serial="ED1", model="Old", cpu="i5")
    form = {"serial": "ED1", "category": "Workstation", "status": "Deployed", "model": "New", "cpu": "i5"}
    r = client.post(f"/devices/{d.id}", data=form, follow_redirects=False)
    assert r.status_code == 303
    db.refresh(d)
    assert d.model == "New" and d.status == "Deployed"
    assert set(d.manual_fields) == {"model", "status"}
    assert {h.field for h in db.query(DeviceHistory).all()} == {"model", "status"}
    assert client.get(f"/devices/{d.id}/edit").status_code == 200


def test_edit_serial_conflict(client, db):
    _add(db, serial="A1")
    d = _add(db, serial="B1")
    r = client.post(f"/devices/{d.id}", data={"serial": "a1"})
    assert r.status_code == 400 and "already used" in r.text
    r = client.post(f"/devices/{d.id}", data={"serial": "b1", "notes": "fine"}, follow_redirects=False)
    assert r.status_code == 303


def test_unlock_field(client, db):
    d = _add(db, serial="UL1", model="X", manual_fields=["model", "cpu"])
    r = client.post(f"/devices/{d.id}/unlock-field", data={"field": "model"}, follow_redirects=False)
    assert r.status_code == 303
    db.refresh(d)
    assert d.manual_fields == ["cpu"]
    h = db.query(DeviceHistory).one()
    assert h.field == "manual_unlock" and h.new_value == "model"
    assert client.post(f"/devices/{d.id}/unlock-field", data={"field": "bogus"}).status_code == 400


def test_list_filter_sort_and_export_link(client, db):
    _add(db, serial="S1", manufacturer="Lenovo", location="HQ", status="Deployed", model="B")
    _add(db, serial="S2", manufacturer="Dell", location="Lab", status="In stock", model="A")
    r = client.get("/devices", params={"manufacturer": "Lenovo"})
    assert r.status_code == 200 and "S1" in r.text and ">S2<" not in r.text
    assert "/reports/devices.csv?manufacturer=Lenovo" in r.text
    assert '<option selected>Dell</option>' not in r.text and "<option>Dell</option>" in r.text
    r = client.get("/devices", params={"sort": "model", "dir": "asc"})
    assert r.text.index(">S2<") < r.text.index(">S1<")
    r = client.get("/devices", params={"sort": "model", "dir": "desc"})
    assert r.text.index(">S1<") < r.text.index(">S2<")
    assert client.get("/devices", params={"sort": "id; drop table"}).status_code == 200


def test_bulk_update(client, db):
    a = _add(db, serial="B1"); b = _add(db, serial="B2"); c = _add(db, serial="B3")
    r = client.post("/devices/bulk", data={"ids": [a.id, b.id], "status": "E-waste", "disposition": "E-Waste",
                                           "location": "", "category": "", "back": "/devices?status=Deployed"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/devices?status=Deployed&updated=2"
    for d in (a, b, c):
        db.refresh(d)
    assert (a.status, b.status, c.status) == ("E-waste", "E-waste", "In stock")
    assert a.disposition == "E-Waste" and "status" in a.manual_fields
    assert db.query(DeviceHistory).filter_by(device_id=a.id).count() == 2
    r = client.post("/devices/bulk", data={"ids": [a.id], "status": "Bogus"})
    assert r.status_code == 400
    r = client.post("/devices/bulk", data={"ids": [a.id], "status": "Deployed", "back": "https://evil.example"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/devices?")


def test_detail_shows_assignment_without_names_in_history(client, db):
    p = Person(name_enc=crypto.encrypt("Test Person 1"))
    db.add(p); db.flush()
    d = _add(db, serial="DT1", manual_fields=["model"], model="M", lookup_error="not found")
    record_assignment(db, d, p.id, "admin")
    db.flush()
    r = client.get(f"/devices/{d.id}")
    assert r.status_code == 200
    assert "Test Person 1" in r.text  # current assignment + assign dropdown
    assert f'href="/people/{p.id}">person #{p.id}' in r.text  # history link, no name
    assert f'action="/devices/{d.id}/lookup"' in r.text and f'action="/devices/{d.id}/assign"' in r.text
    assert "unlock-field" in r.text and "not found" in r.text
    assert client.get("/devices/99999").status_code == 404


def test_pages_render_while_locked(client, db):
    p = Person(name_enc=crypto.encrypt("Test Person 2"))
    db.add(p); db.flush()
    d = _add(db, serial="LK1", assigned_person_id=p.id)
    crypto.set_key(None)
    assert client.get(f"/devices/{d.id}").status_code == 200
    r = client.get("/devices")
    assert r.status_code == 200 and "Test Person 2" not in r.text
    assert client.get("/devices/new").status_code == 200


# ---------------------------------------------------------------- Workstation split (Desktop / Laptop)

def _cat_options(html, name="category"):
    import re
    form = html.split('class="filters', 1)[1].split("</form>", 1)[0]
    sel = re.search(r'<select name="%s">(.*?)</select>' % name, form, re.S).group(1)
    return re.findall(r"<option[^>]*>([^<]*)</option>", sel)


def test_new_device_offers_desktop_laptop_not_workstation(client, db):
    html = client.get("/devices/new").text
    assert '<option value="Desktop"' in html and '<option value="Laptop"' in html
    assert '<option value="Workstation"' not in html
    r = client.post("/devices", data={"serial": "WS1", "category": "Workstation"})
    assert r.status_code == 400 and db.query(Device).count() == 0


def test_legacy_workstation_kept_on_edit_until_changed(client, db):
    d = _add(db, serial="WS2", category="Workstation", status="In stock", disposition="", manual_fields=[])
    assert '<option value="Workstation" selected>' in client.get(f"/devices/{d.id}/edit").text
    other = _add(db, serial="WS3", category="Laptop", status="In stock", disposition="", manual_fields=[])
    r = client.post(f"/devices/{other.id}", data={"serial": "WS3", "category": "Workstation"})
    assert r.status_code == 400                       # cannot move a device back to the legacy category
    r = client.post(f"/devices/{d.id}", data={"serial": "WS2", "category": "Desktop"}, follow_redirects=False)
    assert r.status_code == 303
    db.refresh(d)
    assert d.category == "Desktop"


def test_workstation_filter_option_only_while_rows_have_it(client, db):
    d = _add(db, serial="WS4", category="Laptop", status="In stock", disposition="", manual_fields=[])
    db.commit()
    opts = _cat_options(client.get("/devices?view=all").text)
    assert "Desktop" in opts and "Laptop" in opts and "Workstation" not in opts
    assert "Workstation" not in _cat_options(client.get("/reports").text)
    d.category = "Workstation"
    db.commit()
    assert "Workstation" in _cat_options(client.get("/devices?view=all").text)
    assert "Workstation" in _cat_options(client.get("/reports").text)


def test_multi_category_filter_and_bulk_fix_of_leftovers(client, db):
    from app.filters import DeviceFilter
    w = _add(db, serial="WS5", category="Workstation", status="In stock", disposition="", manual_fields=[])
    lap = _add(db, serial="WS6", category="Laptop", status="In stock", disposition="", manual_fields=[])
    _add(db, serial="WS7", category="Monitor", status="In stock", disposition="", manual_fields=[])
    db.commit()
    flt = DeviceFilter.from_params({"category": "Desktop,Laptop,Workstation"})
    assert [x.serial for x in db.scalars(flt.query())] == ["WS5", "WS6"]
    html = client.get("/devices?category=Desktop%2CLaptop%2CWorkstation").text
    assert "Desktop + Laptop + Workstation" in html and "WS5" in html and "WS7" not in html
    r = client.post("/devices/bulk", data={"ids": [w.id], "category": "Desktop",
                                           "back": "/devices?category=Workstation"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("updated=1")
    db.refresh(w)
    assert w.category == "Desktop"
    assert db.query(DeviceHistory).filter_by(device_id=w.id, field="category", old_value="Workstation",
                                             new_value="Desktop").count() == 1
    assert client.post("/devices/bulk", data={"ids": [lap.id], "category": "Workstation"}).status_code == 400
