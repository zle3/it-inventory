"""People + assignment. Fake people only."""
from sqlalchemy import select, text

from app import crypto
from app.models import Device, DeviceHistory, Person


def _make(client, name="Test Person 1", **kw):
    r = client.post("/people", data={"name": name, **kw}, follow_redirects=False)
    assert r.status_code == 303
    return int(r.headers["location"].split("/")[2].split("?")[0])


def test_create_and_list(client, db):
    pid = _make(client, email="tp1@example.test", employee_id="E001", department="Test Dept")
    r = client.get("/people")
    assert r.status_code == 200
    assert "Test Person 1" in r.text and "tp1@example.test" in r.text and "E001" in r.text
    assert client.get(f"/people/{pid}").status_code == 200
    assert client.get("/people/new").status_code == 200


def test_name_required(client, db):
    r = client.post("/people", data={"name": "  "})
    assert r.status_code == 400 and "required" in r.text
    assert db.query(Person).count() == 0


def test_name_not_plaintext_in_db(client, db):
    pid = _make(client, name="Test Person Zeta", email="zeta@example.test")
    d = Device(serial="SER1")
    db.add(d); db.commit()
    client.post(f"/devices/{d.id}/assign", data={"person_id": str(pid)})
    raw = db.execute(text("SELECT * FROM people")).all()
    blob = repr(raw).encode() + b"".join(v for row in raw for v in row if isinstance(v, bytes))
    assert b"Zeta" not in blob and b"zeta@example" not in blob
    hist = db.execute(text("SELECT * FROM device_history")).all()
    assert hist and "Zeta" not in repr(hist)
    assert any(h.new_value == f"person:{pid}" for h in db.scalars(select(DeviceHistory)))


def test_search_case_insensitive_and_inactive(client, db):
    a = _make(client, name="Test Person Alpha", department="Lab")
    _make(client, name="Test Person Beta")
    r = client.get("/people", params={"q": "alpha"})
    assert "Test Person Alpha" in r.text and "Test Person Beta" not in r.text
    r = client.post("/people/search", data={"q": "LAB"})
    assert "Test Person Alpha" in r.text and "Test Person Beta" not in r.text
    client.post(f"/people/{a}/active", data={"active": "0"})
    assert "Test Person Alpha" not in client.get("/people").text
    assert "Test Person Alpha" in client.get("/people", params={"inactive": "1"}).text


def test_edit(client, db):
    pid = _make(client)
    r = client.post(f"/people/{pid}", data={"name": "Test Person 2", "email": "tp2@example.test"},
                    follow_redirects=False)
    assert r.status_code == 303
    p = db.get(Person, pid)
    assert crypto.decrypt(p.name_enc) == "Test Person 2" and crypto.decrypt(p.email_enc) == "tp2@example.test"
    assert client.post(f"/people/{pid}", data={"name": ""}).status_code == 400
    assert client.get("/people/9999").status_code == 404


def test_assign_unassign_status_and_referer(client, db):
    pid = _make(client)
    d = Device(serial="SER2", status="In stock")
    db.add(d); db.commit()
    r = client.post(f"/devices/{d.id}/assign", data={"person_id": str(pid)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/devices/{d.id}"
    assert d.assigned_person_id == pid and d.status == "Deployed"
    assert "status" not in (d.manual_fields or [])
    r = client.get(f"/people/{pid}")
    assert "SER2" in r.text and f"/devices/{d.id}" in r.text
    assert ">1<" in client.get("/people").text.replace(" ", "")
    r = client.post(f"/devices/{d.id}/assign", data={"person_id": ""},
                    headers={"referer": f"http://testserver/people/{pid}"}, follow_redirects=False)
    assert r.headers["location"] == f"/people/{pid}"
    assert d.assigned_person_id is None and d.status == "In stock"
    r = client.post(f"/devices/{d.id}/assign", data={"person_id": ""},
                    headers={"referer": "http://evil.example/x"}, follow_redirects=False)
    assert r.headers["location"] == f"/devices/{d.id}"
    fields = [h.field for h in db.scalars(select(DeviceHistory))]
    assert fields.count("assigned_person") == 2 and fields.count("status") == 2


def test_assign_keeps_other_status(client, db):
    pid = _make(client)
    d = Device(serial="SER3", status="Repair")
    db.add(d); db.commit()
    client.post(f"/devices/{d.id}/assign", data={"person_id": str(pid)})
    assert d.status == "Repair"
    assert client.post(f"/devices/{d.id}/assign", data={"person_id": "999"}).status_code == 404
    assert client.post("/devices/999/assign", data={"person_id": ""}).status_code == 404


def test_assign_by_serial_and_inactive_warning(client, db):
    pid = _make(client)
    d = Device(serial="PF0ABCDE")
    db.add(d); db.commit()
    r = client.post(f"/people/{pid}/assign-serial", data={"serial": "pf0abcde"})
    assert r.status_code == 200 and d.assigned_person_id == pid
    assert client.post(f"/people/{pid}/assign-serial", data={"serial": "NOPE"}).status_code == 400
    r = client.post(f"/people/{pid}/active", data={"active": "0"})
    assert r.status_code == 200 and "still has 1 device" in r.text
    assert db.get(Person, pid).active is False


def test_import_csv(client, db):
    _make(client, email="dup@example.test")
    csv_bytes = ("﻿Name,EMAIL,Employee_ID,Department\r\n"
                 "Test Person 3,tp3@example.test,E003,Ops\r\n"
                 "Test Person 4,DUP@example.test,E004,Ops\r\n"
                 ",nobody@example.test,E005,Ops\r\n"
                 "Test Person 6,tp6@example.test,E003,Ops\r\n"
                 "Test Person 7,,,\r\n").encode("utf-8")
    r = client.post("/people/import", files={"file": ("people.csv", csv_bytes, "text/csv")})
    assert r.status_code == 200
    assert "Added 2" in r.text and "Skipped 2" in r.text
    assert "Row 3" in r.text and "Row 4" in r.text and "Row 5" in r.text and "Row 6" not in r.text
    assert "Test Person 4" not in r.text and "DUP@" not in r.text
    names = sorted(crypto.decrypt(p.name_enc) for p in db.scalars(select(Person)))
    assert names == ["Test Person 1", "Test Person 3", "Test Person 7"]


def test_import_bad_header(client, db):
    r = client.post("/people/import", files={"file": ("p.csv", b"foo,bar\n1,2\n", "text/csv")})
    assert r.status_code == 400 and db.query(Person).count() == 0


def test_locked_shows_friendly_page(client, db):
    _make(client)
    crypto.set_key(None)
    r = client.get("/people")
    assert r.status_code == 423 and "locked" in r.text.lower() and "Traceback" not in r.text
    assert client.post("/people", data={"name": "Test Person 9"}).status_code == 423


# --- Device page: assign by typing a name (bug: "i cant type in a name for assigned person") ---

def _device(db, serial="SERTYPE", status="In stock"):
    d = Device(serial=serial, status=status)
    db.add(d)
    db.commit()
    return d


def test_device_page_has_text_box_for_person_name(client, db):
    """Regression: the card offered only a <select> of existing people, empty when there were none."""
    d = _device(db)
    _make(client, "Test Person Datalist")
    html = client.get(f"/devices/{d.id}").text
    card = html[html.index('id="person"'):]
    card = card[:card.index("</section>")]
    assert '<input name="person_name" list="people-names"' in card
    assert '<option value="Test Person Datalist">' in card
    assert '<select name="person_id"' not in card


def test_assign_existing_person_by_typed_name(client, db):
    d = _device(db)
    pid = _make(client, "Test Person Exact")
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "  test person   EXACT "},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/devices/{d.id}?assign=assigned#person"
    db.refresh(d)
    assert d.assigned_person_id == pid and d.status == "Deployed"
    assert db.query(Person).count() == 1
    h = db.scalar(select(DeviceHistory).where(DeviceHistory.field == "assigned_person"))
    assert h.new_value == f"person:{pid}"
    assert "Device assigned." in client.get(r.headers["location"]).text


def test_typed_new_name_creates_encrypted_person(client, db):
    d = _device(db)
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "Test  Person New"}, follow_redirects=False)
    assert r.status_code == 303 and "Test" not in r.headers["location"]
    assert r.headers["location"] == f"/devices/{d.id}?assign=created#person"
    p = db.scalar(select(Person))
    assert crypto.decrypt(p.name_enc) == "Test Person New" and p.active
    raw = db.execute(text("SELECT name_enc FROM people")).scalar()
    assert b"Test Person New" not in bytes(raw)
    db.refresh(d)
    assert d.assigned_person_id == p.id
    hist = [h.new_value or "" for h in db.scalars(select(DeviceHistory))]
    assert f"person:{p.id}" in hist and not any("Test Person" in v for v in hist)
    page = client.get(r.headers["location"]).text
    assert "New person added" in page and 'value="Test Person New"' in page


def test_typed_name_ambiguous_and_unassign(client, db):
    d = _device(db)
    _make(client, "Test Person Twin")
    _make(client, "Test Person Twin")
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "Test Person Twin"}, follow_redirects=False)
    assert r.headers["location"].endswith("assign=ambiguous#person")
    db.refresh(d)
    assert d.assigned_person_id is None and db.query(Person).count() == 2
    pid = _make(client, "Test Person Solo")
    client.post(f"/devices/{d.id}/assign", data={"person_name": "Test Person Solo"})
    db.refresh(d)
    assert d.assigned_person_id == pid
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "Test Person Solo", "unassign": "1"},
                    follow_redirects=False)
    assert r.headers["location"].endswith("assign=unassigned#person")
    db.refresh(d)
    assert d.assigned_person_id is None and d.status == "In stock"


def test_device_page_locked_shows_message_not_dead_field(client, db):
    d = _device(db)
    _make(client, "Test Person Hidden")
    crypto.set_key(None)
    html = client.get(f"/devices/{d.id}").text
    card = html[html.index('id="person"'):]
    card = card[:card.index("</section>")]
    assert "Personal data is locked" in card and '<a href="/logout">Log in again</a>' in card
    assert "person_name" not in card and "datalist" not in card and "Test Person Hidden" not in html
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "Test Person Other"})
    assert r.status_code == 423
    assert db.query(Person).count() == 1
