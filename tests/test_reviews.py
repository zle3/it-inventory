"""Hardware review checklist. Fake devices only."""
import csv
import io
import zipfile

from app import checklist
from app.checklist import Area
from app.models import Device, DeviceHistory, DeviceReview


def _device(db, status="Needs review"):
    d = Device(serial="FAKE0001", manufacturer="Lenovo", model="ThinkPad Test", status=status)
    db.add(d); db.commit()
    return d


def _answer_all(value="pass", **overrides):
    form = {f"r_{k}": overrides.get(k, value) for k in checklist.ITEMS}
    return form


def test_needs_review_status_and_filter(client, db):
    _device(db)
    assert "Needs review" in client.get("/devices?status=Needs+review").text
    assert "FAKE0001" in client.get("/reviews").text


def test_start_reopens_open_review(client, db):
    d = _device(db)
    r1 = client.post(f"/devices/{d.id}/review", follow_redirects=False).headers["location"]
    r2 = client.post(f"/devices/{d.id}/review", follow_redirects=False).headers["location"]
    assert r1 == r2 and db.query(DeviceReview).count() == 1


def test_complete_requires_every_item(client, db):
    d = _device(db)
    client.post(f"/devices/{d.id}/review")
    r = client.post("/reviews/1", data={"action": "complete", "r_wifi": "pass"})
    assert r.status_code == 422 and "not answered" in r.text
    assert db.get(DeviceReview, 1).completed_at is None and db.get(Device, d.id).status == "Needs review"


def test_failed_item_shows_steps_and_sets_repair(client, db, monkeypatch):
    monkeypatch.setitem(checklist.TROUBLESHOOTING, "battery",
                        Area("Battery", ["Step one", "Step two"], ["https://pcsupport.lenovo.com/example"]))
    d = _device(db)
    client.post(f"/devices/{d.id}/review")
    form = _answer_all(battery_detected="fail") | {"n_battery_detected": "Not detected", "d_battery_detected": ["1"],
                                                   "diag_result_code": "ABC123", "action": "save"}
    client.post("/reviews/1", data=form)
    page = client.get("/reviews/1").text
    assert "Step one" in page and "Step two" in page
    sheet = client.get("/reviews/1/support").text
    assert "ABC123" in sheet and "Not detected" in sheet
    assert "Not done</strong>: Step one" in sheet and "Done: Step two" in sheet
    form["action"] = "complete"
    client.post("/reviews/1", data=form)
    rev = db.get(DeviceReview, 1)
    assert rev.completed_at is not None and db.get(Device, d.id).status == "Repair"
    assert db.query(DeviceHistory).filter_by(field="review").count() == 1
    # Completed reviews are read-only.
    assert client.post("/reviews/1", data=_answer_all() | {"action": "save"}).status_code == 409


def test_all_pass_sets_in_stock_only_from_needs_review(client, db):
    d = _device(db)
    client.post(f"/devices/{d.id}/review")
    client.post("/reviews/1", data=_answer_all() | {"action": "complete"})
    assert db.get(Device, d.id).status == "In stock"
    d.status = "Deployed"; db.commit()
    client.post(f"/devices/{d.id}/review")
    client.post("/reviews/2", data=_answer_all(memory="fail") | {"action": "complete"})
    assert db.get(Device, d.id).status == "Deployed"


def test_reviews_csv_and_export(client, db):
    d = _device(db)
    client.post(f"/devices/{d.id}/review")
    client.post("/reviews/1", data=_answer_all(wifi="fail") | {"action": "save", "lenovo_case": "=CASE1"})
    rows = list(csv.DictReader(io.StringIO(client.get("/reports/reviews.csv").content.decode("utf-8-sig"))))
    assert rows[0]["serial"] == "FAKE0001" and rows[0]["failed_items"] == "wifi" and rows[0]["item_wifi"] == "fail"
    assert rows[0]["lenovo_case"] == "'=CASE1"
    z = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip").content))
    assert "device_reviews.csv" in z.namelist()


def test_every_item_area_has_troubleshooting():
    missing = {i.area for i in checklist.ITEMS.values()} - set(checklist.TROUBLESHOOTING)
    assert not missing, f"checklist areas without Lenovo troubleshooting: {missing}"
    assert checklist.SERVICE_REQUEST is not None
