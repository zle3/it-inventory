"""Lifecycle rules (app/lifecycle.py): device status transitions, the assignment rule, review and lookup states.
Fake data only."""
from datetime import datetime, timezone

import pytest

from app import crypto
from app.history import apply_changes, record_assignment
from app.lifecycle import (GONE_STATUSES, STATUS_TRANSITIONS, DeviceStatus, IllegalTransition, LookupState,
                           ReviewState, allowed_statuses, check_status_change)
from app.models import STATUSES, Device, DeviceHistory, DeviceReview, Person


def _add(db, **kw):
    d = Device(**kw)
    db.add(d); db.flush()
    return d


def _person(db):
    p = Person(name_enc=crypto.encrypt("Test Person 1"))
    db.add(p); db.flush()
    return p


def test_table_covers_every_status_and_order_is_unchanged():
    assert STATUSES == ["New", "In stock", "Needs review", "Verified", "Imaged", "Domain joined", "Deployed", "Repair",
                        "Pulled for parts", "HDD pulled", "E-waste", "Disposed"]
    assert set(STATUS_TRANSITIONS) == set(DeviceStatus)
    assert STATUS_TRANSITIONS[DeviceStatus.DISPOSED] == frozenset({DeviceStatus.NEEDS_REVIEW})


@pytest.mark.parametrize("old,new", [("In stock", "Deployed"), ("New", "Disposed"), ("Repair", "Needs review"),
                                     ("Pulled for parts", "E-waste"), ("HDD pulled", "Disposed"),
                                     ("E-waste", "Needs review"), ("E-waste", "Disposed"), ("Disposed", "Needs review"), (None, "Disposed"),
                                     ("Spare", "In stock")])
def test_allowed_transitions(old, new):
    check_status_change(old, new, assigned=False)


@pytest.mark.parametrize("old,new", [("Disposed", "In stock"), ("Disposed", "E-waste"), ("E-waste", "Deployed"),
                                     ("E-waste", "HDD pulled"), ("Pulled for parts", "In stock"),
                                     ("In stock", "Bogus")])
def test_rejected_transitions(old, new):
    with pytest.raises(IllegalTransition):
        check_status_change(old, new, assigned=False)


def test_assigned_device_cannot_enter_disposal_path():
    for s in GONE_STATUSES:
        with pytest.raises(IllegalTransition, match="Unassign"):
            check_status_change("Deployed", s, assigned=True)
    check_status_change("Deployed", "Repair", assigned=True)


def test_allowed_statuses_for_form():
    assert allowed_statuses("Disposed") == ["Needs review", "Disposed"]
    assert allowed_statuses("E-waste") == ["Needs review", "E-waste", "Disposed"]
    assert allowed_statuses("In stock") == STATUSES
    assert allowed_statuses("Spare") == STATUSES


def test_apply_changes_rejects_without_changing_anything(db):
    d = _add(db, serial="LC1", status="Disposed")
    with pytest.raises(IllegalTransition):
        apply_changes(db, d, {"location": "Shelf", "status": "In stock"}, "admin", manual=True)
    assert d.status == "Disposed" and d.location is None and db.query(DeviceHistory).count() == 0


def test_locked_status_is_skipped_not_rejected_for_imports(db):
    d = _add(db, serial="LC2", status="Disposed", manual_fields=["status"])
    assert apply_changes(db, d, {"status": "In stock", "location": "X"}, "import") == ["location"]
    assert d.status == "Disposed"


def test_record_assignment_refuses_gone_device_but_allows_unassign(db):
    p = Person(name_enc=b"x")
    db.add(p); db.flush()
    d = _add(db, serial="LC3", status="E-waste")
    with pytest.raises(IllegalTransition):
        record_assignment(db, d, p.id, "admin")
    assert d.assigned_person_id is None
    d.assigned_person_id = p.id  # an old row assigned before the rule: unassigning still works
    record_assignment(db, d, None, "admin")
    assert d.assigned_person_id is None


def test_edit_form_rejects_illegal_status(client, db):
    d = _add(db, serial="LC4", status="Disposed")
    r = client.post(f"/devices/{d.id}", data={"serial": "LC4", "category": "Laptop", "status": "In stock"})
    assert r.status_code == 400 and "Needs review" in r.text
    db.refresh(d)
    assert d.status == "Disposed"
    page = client.get(f"/devices/{d.id}/edit").text
    assert '<option value="In stock"' not in page and '<option value="Disposed"' in page and '<option value="Needs review"' in page


def test_bulk_skips_illegal_devices_and_reports_them(client, db):
    p = _person(db)
    a = _add(db, serial="LC5", status="In stock")
    b = _add(db, serial="LC6", status="Disposed")
    c = _add(db, serial="LC7", status="Deployed", assigned_person_id=p.id)
    r = client.post("/devices/bulk", data={"ids": [a.id, b.id, c.id], "status": "E-waste", "back": "/devices"},
                    follow_redirects=False)
    assert r.headers["location"] == f"/devices?updated=1&refused=2&skipped={b.id},{c.id}&to=E-waste"
    for d in (a, b, c):
        db.refresh(d)
    assert (a.status, b.status, c.status) == ("E-waste", "Disposed", "Deployed")
    page = client.get(r.headers["location"]).text
    assert "2 device(s) left unchanged" in page and "LC6" in page and "LC7" in page and "LC5" not in page.split("left unchanged")[1].split("</div>")[0]
    assert "Unassign it" in page and "and 0 more" not in page


def test_bulk_names_at_most_20_skipped_then_counts_the_rest(client, db):
    ds = [_add(db, serial=f"BK{i:02d}", status="Disposed") for i in range(23)]
    r = client.post("/devices/bulk", data={"ids": [d.id for d in ds], "status": "In stock", "back": "/devices"},
                    follow_redirects=False)
    page = client.get(r.headers["location"]).text
    msg = page.split("left unchanged")[1].split("</div>")[0]
    assert "23 device(s) left unchanged" in page and "BK19" in msg and "BK20" not in msg and "and 3 more" in msg


def test_disposed_can_go_back_to_needs_review_in_bulk(client, db):
    d = _add(db, serial="LC20", status="Disposed")
    client.post("/devices/bulk", data={"ids": [d.id], "status": "Needs review", "back": "/devices"})
    db.refresh(d)
    assert d.status == "Needs review"


def test_csv_import_reports_illegal_status_as_row_error(client, db):
    d = _add(db, serial="LC8", status="Disposed")
    r = client.post("/imports/csv", files={"file": ("d.csv", b"serial,status\nLC8,In stock\nLC9,New\n", "text/csv")})
    assert r.status_code == 200 and "Needs review" in r.text
    db.refresh(d)
    assert d.status == "Disposed" and db.query(Device).filter_by(serial="LC9").one().status == "New"


def test_assign_routes_refuse_gone_device(client, db):
    p = _person(db)
    d = _add(db, serial="LC10", status="HDD pulled")
    r = client.post(f"/devices/{d.id}/assign", data={"person_id": str(p.id)}, follow_redirects=False)
    assert r.headers["location"] == f"/devices/{d.id}?assign=refused#person"
    r = client.post(f"/devices/{d.id}/assign", data={"person_name": "Test Person 2"}, follow_redirects=False)
    assert r.headers["location"] == f"/devices/{d.id}?assign=refused#person"
    assert db.query(Person).count() == 1  # the typed name did not add a person
    r = client.post(f"/people/{p.id}/assign-serial", data={"serial": "LC10"})
    assert r.status_code == 409 and "cannot be assigned" in r.text
    db.refresh(d)
    assert d.assigned_person_id is None
    assert "cannot be assigned" in client.get(f"/devices/{d.id}?assign=refused").text


def test_review_state_and_complete_is_final(db):
    d = _add(db, serial="LC11")
    r = DeviceReview(device_id=d.id, reviewer="admin", results={})
    db.add(r); db.flush()
    assert r.state is ReviewState.IN_PROGRESS
    assert db.query(DeviceReview).filter(DeviceReview.state == "in progress").count() == 1
    r.complete(datetime.now(timezone.utc))
    assert r.state is ReviewState.COMPLETED
    with pytest.raises(IllegalTransition):
        r.complete(datetime.now(timezone.utc))


def test_lookup_state(db):
    now = datetime.now(timezone.utc)
    _add(db, serial="LK1")
    _add(db, serial="LK2", looked_up_at=now, lookup_error="not found")
    _add(db, serial="LK3", looked_up_at=now)
    states = {d.serial: d.lookup_state for d in db.query(Device)}
    assert states == {"LK1": LookupState.NOT_RUN, "LK2": LookupState.FAILED, "LK3": LookupState.OK}
    assert {d.serial for d in db.query(Device).filter(Device.lookup_state == "ok")} == {"LK3"}
