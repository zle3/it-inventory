"""Select all + bulk update, e.g. every E-Waste device to status Verified."""
from app.models import Device


def test_select_all_and_bulk_verify(client, db):
    db.add_all([Device(serial="FAKE1", disposition="E-Waste"), Device(serial="FAKE2", disposition="E-Waste"),
                Device(serial="FAKE3", disposition="Keep")]); db.commit()
    page = client.get("/devices?disposition=E-Waste").text
    assert "Select all 2" in page and " checked" not in page.split("<tbody>")[1]
    page = client.get("/devices?disposition=E-Waste&sort=id&dir=asc&select=all").text
    assert page.split("<tbody>")[1].count(" checked") == 2 and "Select none" in page
    assert page.index("Bulk update") < page.index("<tbody>")
    ids = [str(d.id) for d in db.query(Device).filter_by(disposition="E-Waste")]
    r = client.post("/devices/bulk", data={"ids": ids, "status": "Verified",
                                           "back": "/devices?disposition=E-Waste&sort=id&dir=asc&select=all"},
                    follow_redirects=False)
    assert "updated=2" in r.headers["location"] and "select=all" not in r.headers["location"]
    assert {d.serial: d.status for d in db.query(Device)} == {"FAKE1": "Verified", "FAKE2": "Verified", "FAKE3": "In stock"}


def test_new_statuses_available(client):
    page = client.get("/devices").text
    for s in ("Verified", "Imaged", "Domain joined", "HDD pulled", "Pulled for parts"):
        assert f"<option>{s}</option>" in page
