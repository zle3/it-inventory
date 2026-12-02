"""Saved views and the hide-status filter."""
import csv
import io

from app.models import Device, SavedView


def _serials(page):
    body = page.split("<tbody>")[1].split("</tbody>")[0]
    return {s for s in ("FAKEOK", "FAKEEW", "FAKEDIS") if s in body}


def _devices(db):
    db.add_all([Device(serial="FAKEOK", status="In stock"), Device(serial="FAKEEW", status="E-waste"),
                Device(serial="FAKEDIS", status="Disposed")]); db.commit()


def test_hide_statuses_in_list_and_export(client, db):
    _devices(db)
    assert _serials(client.get("/devices?hide=E-waste&hide=Disposed").text) == {"FAKEOK"}
    assert _serials(client.get("/devices?hide=E-waste%2CDisposed").text) == {"FAKEOK"}
    rows = list(csv.DictReader(io.StringIO(client.get("/reports/devices.csv?hide=E-waste,Disposed").content.decode("utf-8-sig"))))
    assert [r["serial"] for r in rows] == ["FAKEOK"]


def test_save_default_view_and_all_devices(client, db):
    _devices(db)
    r = client.post("/views", data={"name": "Active", "query": "hide=E-waste%2CDisposed&sort=serial&dir=asc&junk=1",
                                    "is_default": "1"}, follow_redirects=False)
    v = db.query(SavedView).one()
    assert v.is_default and v.query == "hide=E-waste%2CDisposed&sort=serial&dir=asc"
    r = client.get("/devices", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/devices?{v.query}&view={v.id}"
    page = client.get(r.headers["location"]).text
    assert _serials(page) == {"FAKEOK"} and "Hiding status: E-waste, Disposed" in page
    assert _serials(client.get("/devices?view=all").text) == {"FAKEOK", "FAKEEW", "FAKEDIS"}
    # Same name replaces; default can be turned off; delete removes.
    client.post("/views", data={"name": "Active", "query": "hide=E-waste"})
    assert db.query(SavedView).count() == 1 and db.query(SavedView).one().query == "hide=E-waste"
    client.post(f"/views/{v.id}/default")
    assert client.get("/devices", follow_redirects=False).status_code == 200
    client.post(f"/views/{v.id}/delete")
    assert db.query(SavedView).count() == 0


def test_view_needs_a_name(client, db):
    r = client.post("/views", data={"name": " ", "query": "status=E-waste"}, follow_redirects=False)
    assert r.status_code == 303 and db.query(SavedView).count() == 0


def test_migration_seeds_active_default(tmp_path):
    from sqlalchemy import create_engine, text
    from app.migrate import upgrade_to_head
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    upgrade_to_head(engine)
    with engine.connect() as c:
        rows = c.execute(text("SELECT name, query, is_default FROM saved_views ORDER BY name")).all()
    assert [tuple(r) for r in rows] == [("Active", "hide=E-waste%2CDisposed", 1), ("E-waste", "status=E-waste", 0),
                                        ("Needs review", "status=Needs+review", 0)]
