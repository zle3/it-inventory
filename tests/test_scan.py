"""Scan page: each scan adds the device at once and shows its final internal number."""
from app.models import Device


def test_scan_adds_device_and_shows_number(client, db):
    db.add(Device(serial="FAKEOLD", internal_number=41)); db.commit()
    r = client.post("/scan", data={"serial": "fakenew1\r\n"}, follow_redirects=False)
    assert r.status_code == 303
    page = client.get(r.headers["location"]).text
    d = db.query(Device).filter_by(serial="FAKENEW1").one()
    assert d.internal_number == 42 and d.status == "Needs review"
    assert "#42" in page and "added" in page and "autofocus" in page


def test_scan_existing_and_barcode_form(client, db):
    client.post("/scan", data={"serial": "1S21HFS1D400FAKE0001"})
    page = client.post("/scan", data={"serial": "FAKE0001"}).text
    assert db.query(Device).count() == 1
    assert "#1" in page and "already in the inventory" in page


def test_scan_errors(client, db):
    assert "No serial number found" in client.post("/scan", data={"serial": "  "}).text
    assert "More than one serial" in client.post("/scan", data={"serial": "FAKEA FAKEB"}).text
    assert db.query(Device).count() == 0
