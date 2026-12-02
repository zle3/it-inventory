"""Service links on the device page; comment (list) vs notes (device page only)."""
from app import lenovo
from app.models import Device


def test_comment_in_list_notes_only_on_device_page(client, db):
    d = Device(serial="FAKECOM1"); db.add(d); db.commit()
    client.post(f"/devices/{d.id}/comment", data={"comment": "Cracked bezel", "notes": "Secret detail"})
    assert "Cracked bezel" in client.get("/devices").text and "Secret detail" not in client.get("/devices").text
    page = client.get(f"/devices/{d.id}").text
    assert "Cracked bezel" in page and "Secret detail" in page
    assert set(db.get(Device, d.id).manual_fields) == {"comment", "notes"}
    ids = [str(d.id)]
    client.post("/devices/bulk", data={"ids": ids, "comment": "Bulk note", "back": "/devices"})
    assert db.get(Device, d.id).comment == "Bulk note"


def test_support_links(client, db):
    db.add_all([Device(serial="FAKELEN1", manufacturer="Lenovo",
                       vendor_product_id="LAPTOPS-AND-NETBOOKS/THINKPAD-P-SERIES/21HF/21HFS1D400/FAKELEN1"),
                Device(serial="FAKELEN2", manufacturer="Lenovo"), Device(serial="FAKEDELL", manufacturer="Dell")])
    db.commit()
    p1 = client.get("/devices/1").text
    assert "https://pcsupport.lenovo.com/us/en/products/laptops-and-netbooks/thinkpad-p-series/21hf/21hfs1d400/fakelen1" in p1
    p2 = client.get("/devices/2").text
    assert "warrantylookup" in p2 and "Refresh from Lenovo" in p2 and "/products/" not in p2
    assert "servicetag/FAKEDELL/overview" in client.get("/devices/3").text


def test_lookup_stores_product_id(db):
    d = Device(serial="FAKELEN3"); db.add(d); db.flush()
    lenovo.apply_result(db, d, lenovo.LookupResult("FAKELEN3", {"manufacturer": "Lenovo"}, product_id="A/B/C/D/FAKELEN3"))
    assert d.vendor_product_id == "A/B/C/D/FAKELEN3"
