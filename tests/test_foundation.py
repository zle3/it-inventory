from datetime import date

from app import crypto
from app.filters import DeviceFilter
from app.history import apply_changes
from app.models import Device, DeviceHistory


def test_manual_fields_survive_lookup(db):
    d = Device(serial="PF0FAKE1")
    db.add(d); db.flush()
    apply_changes(db, d, {"model": "Hand typed"}, "admin", manual=True)
    apply_changes(db, d, {"model": "From Lenovo", "cpu": "i5-1340P"}, "lenovo-lookup")
    assert (d.model, d.cpu) == ("Hand typed", "i5-1340P")
    assert d.manual_fields == ["model"]
    assert db.query(DeviceHistory).count() == 2


def test_filter_warranty(db):
    db.add_all([Device(serial="A", warranty_end=date(2027, 1, 1)), Device(serial="B", warranty_end=date(2025, 1, 1)),
                Device(serial="C")])
    db.flush()
    f = lambda **kw: [d.serial for d in db.scalars(DeviceFilter(**kw).query(today=date(2026, 11, 2)))]
    assert f(warranty="active") == ["A"] and f(warranty="expired") == ["B"] and f(warranty="unknown") == ["C"]
    assert f(warranty="expiring") == ["A"]


def test_crypto_roundtrip():
    crypto.set_key(b"k" * 32)
    blob = crypto.encrypt("Fake Person")
    assert b"Fake" not in blob and crypto.decrypt(blob) == "Fake Person"
    crypto.set_key(None)
