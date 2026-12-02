"""Internal device number: stack numbers first, then next free number in creation/import order."""
import io

from app.models import Device


def _csv(text):
    return {"file": ("d.csv", io.BytesIO(text.encode()), "text/csv")}


def test_import_sets_numbers_then_continues(client, db):
    client.post("/imports/csv", files=_csv("internal_number,serial\n2,FAKEA\n1,FAKEB\n"))
    client.post("/imports/serials", data={"serials": "FAKEC FAKED"})
    nums = {d.serial: d.internal_number for d in db.query(Device)}
    assert nums == {"FAKEA": 2, "FAKEB": 1, "FAKEC": 3, "FAKED": 4}


def test_import_duplicate_number_rejected(client, db):
    r = client.post("/imports/csv", files=_csv("internal_number,serial\n5,FAKEA\n5,FAKEB\n"))
    assert "internal_number is already used by another device" in r.text
    assert db.query(Device).count() == 1


def test_manual_create_edit_and_search(client, db):
    client.post("/devices", data={"serial": "FAKEX", "category": "Laptop", "status": "In stock"})
    d = db.query(Device).one()
    assert d.internal_number == 1
    client.post(f"/devices/{d.id}", data={"serial": "FAKEX", "category": "Laptop", "status": "In stock"})
    assert db.get(Device, d.id).internal_number == 1  # empty box keeps it
    client.post(f"/devices/{d.id}", data={"serial": "FAKEX", "category": "Laptop", "status": "In stock",
                                          "internal_number": "40"})
    assert db.get(Device, d.id).internal_number == 40
    assert "FAKEX" in client.get("/devices?q=40").text and "FAKEX" in client.get("/devices?q=%2340").text
    r = client.post(f"/devices/{d.id}", data={"serial": "FAKEX", "category": "Laptop", "status": "In stock",
                                              "internal_number": "0"})
    assert r.status_code == 400


def test_migration_numbers_existing_devices_in_id_order(tmp_path):
    from alembic import command
    from sqlalchemy import create_engine, text
    from app.migrate import alembic_config
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")

    def upgrade(rev):
        cfg = alembic_config()
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, rev)

    upgrade("0002")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as c:
        for i, sn in ((5, "FAKEB"), (2, "FAKEA")):
            c.execute(text("INSERT INTO devices (id, category, serial, status, disposition, manual_fields, created_at,"
                           " updated_at) VALUES (:i, 'Workstation', :s, 'In stock', '', '[]', :t, :t)"),
                      {"i": i, "s": sn, "t": now})
    upgrade("head")
    with engine.connect() as c:
        assert dict(c.execute(text("SELECT serial, internal_number FROM devices")).all()) == {"FAKEA": 1, "FAKEB": 2}


def test_list_shows_number_in_its_column(client, db):
    db.add(Device(serial="FAKELIST", internal_number=17, model="ThinkPad Test")); db.commit()
    page = client.get("/devices").text
    row = page[page.index('name="ids"'):]
    row = row[:row.index("</tr>")]
    cells = [c.split("</td>")[0] for c in row.split("<td>")[1:]]
    assert cells[0] == "17" and "FAKELIST" in cells[1] and cells.count("FAKELIST") == 0
