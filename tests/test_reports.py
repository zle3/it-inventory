"""Reports area: CSV exports and the migration zip. Fake people only."""
import csv
import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app import crypto
from app.history import apply_changes, record_assignment
from app.models import DEVICE_FIELDS, AdminAccount, Device, Person


def _rows(resp):
    assert resp.content.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))


def _seed(db):
    p = Person(name_enc=crypto.encrypt("Test Person 1"), email_enc=crypto.encrypt("test1@example.invalid"),
               employee_id_enc=crypto.encrypt("E-0001"), department_enc=crypto.encrypt("Test Dept"))
    p2 = Person(name_enc=crypto.encrypt("Test Person 2"), active=False)
    d1 = Device(serial="SER001", category="Workstation", model="ThinkPad T14", status="Deployed",
                location="HQ", purchase_cost=Decimal("1234.50"), warranty_end=date.today() + timedelta(days=30),
                purchase_date=date(2024, 1, 15), looked_up_at=datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc),
                lookup_source="lenovo", notes="=HYPERLINK(\"http://evil\")")
    d2 = Device(serial="SER002", category="Monitor", status="In stock", location="Storage")
    db.add_all([p, p2, d1, d2])
    db.commit()
    apply_changes(db, d1, {"location": "Branch"}, actor="admin", manual=True)
    record_assignment(db, d1, p.id, actor="admin")
    db.commit()
    return p, p2, d1, d2


def test_reports_page_lists_exports(client):
    r = client.get("/reports")
    assert r.status_code == 200
    for href in ("/reports/devices.csv", "/reports/people.csv", "/reports/history.csv", "/reports/export.zip"):
        assert href in r.text
    for name in ("q", "category", "manufacturer", "status", "location", "disposition", "warranty", "assigned"):
        assert f'name="{name}"' in r.text


def test_devices_csv_all_columns_and_formatting(client, db):
    p, _, d1, _ = _seed(db)
    r = client.get("/reports/devices.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert f'devices-{date.today().isoformat()}.csv' in r.headers["content-disposition"]
    assert "attachment" in r.headers["content-disposition"]
    rows = _rows(r)
    header = rows[0]
    assert header == ["id"] + DEVICE_FIELDS + ["manual_fields", "lookup_source", "looked_up_at",
                                               "assigned_person_id", "assigned_person_name", "assigned_person_email"]
    row = dict(zip(header, rows[1]))
    assert row["serial"] == "SER001"
    assert row["purchase_cost"] == "1234.50"
    assert row["purchase_date"] == "2024-01-15"
    assert row["looked_up_at"].startswith("2025-03-01T12:00:00")
    assert row["manual_fields"] == "location"
    assert row["location"] == "Branch"
    assert row["assigned_person_id"] == str(p.id)
    assert row["assigned_person_name"] == "Test Person 1"
    assert row["assigned_person_email"] == "test1@example.invalid"
    assert row["notes"].startswith("'=")
    assert len(rows) == 3


def test_devices_csv_uses_filter(client, db):
    _seed(db)
    rows = _rows(client.get("/reports/devices.csv", params={"category": "Monitor"}))
    assert [r[DEVICE_FIELDS.index("serial") + 1] for r in rows[1:]] == ["SER002"]
    rows = _rows(client.get("/reports/devices.csv", params={"assigned": "yes", "warranty": "expiring"}))
    assert [r[DEVICE_FIELDS.index("serial") + 1] for r in rows[1:]] == ["SER001"]


def test_people_csv(client, db):
    p, p2, _, _ = _seed(db)
    rows = _rows(client.get("/reports/people.csv"))
    assert rows[0] == ["id", "name", "email", "employee_id", "department", "active", "device_count"]
    assert rows[1] == [str(p.id), "Test Person 1", "test1@example.invalid", "E-0001", "Test Dept", "yes", "1"]
    assert rows[2] == [str(p2.id), "Test Person 2", "", "", "", "no", "0"]


def test_history_csv_keeps_person_ids(client, db):
    p, _, d1, _ = _seed(db)
    r = client.get("/reports/history.csv")
    rows = _rows(r)
    assert rows[0] == ["id", "device_id", "serial", "at", "actor", "field", "old_value", "new_value"]
    fields = {row[5]: row for row in rows[1:]}
    assert fields["location"][6:] == ["HQ", "Branch"]
    assert fields["assigned_person"][7] == f"person:{p.id}"
    assert fields["assigned_person"][2] == "SER001"
    assert "Test Person" not in r.content.decode("utf-8-sig")


def test_export_zip(client, db):
    _seed(db)
    db.add(AdminAccount(username="admin", password_hash=b"h", password_salt=b"s", key_salt=b"k",
                        wrapped_data_key=b"w"))
    db.commit()
    r = client.get("/reports/export.zip")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert f"inventory-export-{date.today().isoformat()}.zip" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(n for n in z.namelist() if "/" not in n) == [
        "README.txt", "data.json", "device_history.csv", "device_reviews.csv", "devices.csv", "people.csv", "supplies.csv",
        "supply_history.csv"]  # plus tables/<table>.csv (tests/test_export.py)
    for name in ("devices.csv", "people.csv", "device_history.csv"):
        assert z.read(name).startswith(b"\xef\xbb\xbf")
    people = list(csv.reader(io.StringIO(z.read("people.csv").decode("utf-8-sig"))))
    assert people[1][1] == "Test Person 1"
    devices = list(csv.reader(io.StringIO(z.read("devices.csv").decode("utf-8-sig"))))
    assert "assigned_person_id" in devices[0] and "lookup_error" in devices[0]
    assert len(devices) == 3
    readme = z.read("README.txt").decode()
    assert "devices.csv" in readme and "admin" in readme
    blob = b"".join(z.read(n) for n in z.namelist())
    assert b"wrapped_data_key" not in blob and b"password_hash" not in blob


def test_locked_personal_exports_refuse(client, db):
    _seed(db)
    crypto.set_key(None)
    for url in ("/reports/devices.csv", "/reports/people.csv", "/reports/export.zip"):
        r = client.get(url)
        assert r.status_code == 423
        assert "attachment" not in r.headers.get("content-disposition", "")
    assert client.get("/reports/history.csv").status_code == 200


def test_cell_injection_protection():
    from app.routers.reports import cell
    for bad in ("=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx"):
        assert cell(bad) == "'" + bad
    assert cell("normal") == "normal"
    assert cell(None) == ""
    assert cell(Decimal("10.00")) == "10.00"


def test_supplies_executive_view(client, db):
    from app.models import SupplyItem
    db.add(SupplyItem(category="Cables", name="HDMI 2m", quantity=7))
    db.commit()
    full = _rows(client.get("/reports/supplies.csv"))
    assert full[0][:3] == ["id", "category", "name"] and len(full[0]) == 17
    ex = _rows(client.get("/reports/supplies.csv?view=executive"))
    assert ex[0] == ["category", "name", "quantity"]
    assert ex[1] == ["Cables", "HDMI 2m", "7"]
    assert _rows(client.get("/reports/supplies.csv?view=full")) == full


def test_executive_other_reports_and_zip(client, db):
    _seed(db)
    dev = _rows(client.get("/reports/devices.csv?view=executive"))
    assert dev[0] == ["category", "manufacturer", "model", "in_stock", "deployed", "other", "total"]
    assert "SER001" not in client.get("/reports/devices.csv?view=executive").text
    assert _rows(client.get("/reports/people.csv?view=executive"))[0] == ["name", "department", "active", "device_count"]
    for url in ("history", "reviews"):
        assert client.get(f"/reports/{url}.csv?view=executive").status_code == 200
    for view in ("full", "executive"):
        r = client.get(f"/reports/export.zip?view={view}")
        assert r.status_code == 200
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert "supplies.csv" in z.namelist() and "README.txt" in z.namelist()
        sup = list(csv.reader(io.StringIO(z.read("supplies.csv").decode("utf-8-sig"))))[0]
        assert (sup == ["category", "name", "quantity"]) == (view == "executive")


def test_reports_page_offers_executive(client):
    assert "view=executive" in client.get("/reports").text


def test_devices_executive_summary_counts(client, db):
    def dv(n, cat, man, model, status):
        return Device(serial=f"SUM{n}", category=cat, manufacturer=man, model=model, status=status)
    db.add_all([dv(1, "Laptop", "Lenovo", "T14", "In stock"), dv(2, "Laptop", "Lenovo", "T14", "In stock"),
                dv(3, "Laptop", "Lenovo", "T14", "Deployed"), dv(4, "Laptop", "Lenovo", "T14", "Repair"),
                dv(5, "Laptop", "Lenovo", "T14", "E-waste"), dv(6, "Laptop", "Dell", "L5", "Deployed"),
                dv(7, "Monitor", "Dell", "U24", "In stock"), dv(8, "Monitor", "Dell", "U24", "Disposed")])
    db.commit()
    rows = _rows(client.get("/reports/devices.csv?view=executive"))
    assert rows == [["category", "manufacturer", "model", "in_stock", "deployed", "other", "total"],
                    ["Laptop", "Dell", "L5", "0", "1", "0", "1"],
                    ["Laptop", "Lenovo", "T14", "2", "1", "1", "4"],
                    ["Monitor", "Dell", "U24", "1", "0", "0", "1"]]
    filt = _rows(client.get("/reports/devices.csv?view=executive&category=Monitor"))
    assert [r[:3] for r in filt[1:]] == [["Monitor", "Dell", "U24"]]
    z = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip?view=executive").content))
    assert list(csv.reader(io.StringIO(z.read("devices.csv").decode("utf-8-sig")))) == rows
