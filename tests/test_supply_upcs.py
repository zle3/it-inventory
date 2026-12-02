"""Supplies: stock per barcode (UPC, EAN, FNSKU; total = sum of rows), scan box, delete guard, history. SQLite fixtures, fake data only."""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import SupplyHistory, SupplyItem, SupplyUpc
from app.supplies import UpcError, add_upc, adjust_quantity, adjust_upc, no_upc_row, parse_upc, remove_upc


def _add(db, **kw):
    it = SupplyItem(**({"category": "Cables", "name": "FAKE cable", "links": []} | kw))
    db.add(it)
    db.commit()
    return it


def _hist(db, item):
    return [(h.field, h.old_value, h.new_value, h.note) for h in db.scalars(
        select(SupplyHistory).where(SupplyHistory.item_id == item.id).order_by(SupplyHistory.id))]


@pytest.mark.parametrize("raw, want", [(" 0123 4567 8905 ", "012345678905"), ("123456", "123456"),
                                       ("12345678901234", "12345678901234"), ("", None), ("  ", None),
                                       ("X004MO938B", "X004MO938B"), (" x004mo938b\n", "X004MO938B"),
                                       ("ab-12.3/4", "AB-12.3/4"), ("1234", "1234"), ("A" * 40, "A" * 40),
                                       ("123456789012345", "123456789012345")])
def test_parse_upc_ok(raw, want):
    assert parse_upc(raw) == want


@pytest.mark.parametrize("raw", ["123", "ABC", "A" * 41, "1" * 41, "12_456", "<script>", "X004 MO93#8B", "ÄBCD1",
                                 "12,456", "'; DROP"])
def test_parse_upc_rejects(raw):
    with pytest.raises(UpcError):
        parse_upc(raw)


def test_pre_upc_item_gets_no_upc_row_with_its_quantity(db):
    """Same result as migration 0013: an item counted before UPCs keeps its count on a No UPC row."""
    it = _add(db, quantity=7)
    row = no_upc_row(db, it)
    db.commit()
    assert (row.upc, row.quantity, it.quantity) == (None, 7, 7)
    assert no_upc_row(db, it) is row  # only one


def test_total_is_sum_of_rows_and_item_level_adjust(db):
    it = _add(db, quantity=2)
    a = add_upc(db, it, "111111111111", "admin", label="FAKE black", quantity=3)
    b = add_upc(db, it, "222222", "admin", quantity=4)
    db.commit()
    assert it.quantity == 9 == sum(r.quantity for r in it.upcs)
    assert [r.upc for r in it.upc_rows] == [None, "111111111111", "222222"]
    adjust_upc(db, a, "admin", delta=-1, note="FAKE used")
    assert it.quantity == 8
    adjust_quantity(db, it, "admin", delta=-5)  # No UPC 2 -> 0, then 3 from the first UPC row
    db.commit()
    assert (it.upc_rows[0].quantity, a.quantity, b.quantity, it.quantity) == (0, 0, 3, 3)
    adjust_quantity(db, it, "admin", delta=2)  # increases land on No UPC
    assert (it.upc_rows[0].quantity, it.quantity) == (2, 5)
    hist = _hist(db, it)
    assert ("upc_added", None, "111111111111", "label FAKE black; on hand 3") in hist
    assert ("upc_quantity", "3", "2", "Barcode 111111111111 (FAKE black); FAKE used") in hist
    assert ("quantity", "8", "3", "from Barcode 111111111111 (FAKE black) -2, Barcode 222222 -1") in hist


def test_upc_unique_across_items(db):
    a, b = _add(db, name="FAKE a"), _add(db, name="FAKE b")
    add_upc(db, a, "333333333", "admin")
    db.commit()
    with pytest.raises(UpcError, match="another item"):
        add_upc(db, b, "333333333", "admin")
    with pytest.raises(UpcError, match="this item"):
        add_upc(db, a, "333333333", "admin")
    db.rollback()
    db.add(SupplyUpc(item_id=b.id, upc="333333333", quantity=0))
    with pytest.raises(IntegrityError):  # the database enforces it too
        db.commit()
    db.rollback()


def test_several_loose_rows_per_item_need_labels(db):
    """Since 0015 an item may have several No barcode rows; a further one needs a label. Barcodes stay unique."""
    it = _add(db)
    first = add_upc(db, it, None, "admin")
    db.commit()
    with pytest.raises(UpcError, match="needs a label"):
        add_upc(db, it, None, "admin")
    db.rollback()
    used = add_upc(db, it, None, "admin", label="FAKE used TB4 dock", quantity=3)
    other = add_upc(db, it, None, "admin", label="FAKE used USB-C dock")
    add_upc(db, it, "515151", "admin", quantity=2)
    db.commit()
    assert [(r.upc, r.label, r.quantity) for r in it.upc_rows] == [
        (None, None, 0), (None, "FAKE used TB4 dock", 3), (None, "FAKE used USB-C dock", 0), ("515151", None, 2)]
    assert it.quantity == 5 and no_upc_row(db, it) is first
    assert ("upc_added", None, "No barcode", "label FAKE used TB4 dock; on hand 3") in _hist(db, it)
    adjust_upc(db, other, "admin", delta=4)
    db.commit()
    assert ("upc_quantity", "0", "4", "No barcode (FAKE used USB-C dock)") in _hist(db, it)
    assert (used.quantity, other.quantity, it.quantity) == (3, 4, 9)
    db.add(SupplyUpc(item_id=it.id, upc=None, quantity=0))
    db.commit()  # the database allows several upc NULL rows
    db.add(SupplyUpc(item_id=it.id, upc="515151", quantity=0))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_item_level_adjust_routes_over_loose_rows(db):
    """Increases go to the first loose row; decreases take loose rows oldest first, then barcode rows."""
    it = _add(db)
    first = add_upc(db, it, None, "admin", quantity=1)
    second = add_upc(db, it, None, "admin", label="FAKE used", quantity=2)
    bar = add_upc(db, it, "525252", "admin", quantity=3)
    db.commit()
    adjust_quantity(db, it, "admin", delta=2)
    assert (first.quantity, second.quantity, bar.quantity, it.quantity) == (3, 2, 3, 8)
    adjust_quantity(db, it, "admin", delta=-6)
    db.commit()
    assert (first.quantity, second.quantity, bar.quantity, it.quantity) == (0, 0, 2, 2)
    assert _hist(db, it)[-1] == ("quantity", "8", "2", "from No barcode (FAKE used) -2, Barcode 525252 -1")
    adjust_quantity(db, it, "admin", set_to=5)
    assert (first.quantity, it.quantity) == (3, 5)


def test_item_without_loose_row_gets_one_on_increase(db):
    it = _add(db)
    bar = add_upc(db, it, "535353", "admin", quantity=1)
    db.commit()
    adjust_quantity(db, it, "admin", delta=2)
    db.commit()
    loose = [r for r in it.upcs if r.upc is None]
    assert len(loose) == 1 and loose[0].quantity == 2 and bar.quantity == 1 and it.quantity == 3


def test_add_loose_row_route_label_required_and_delete_guard(client, db):
    it = _add(db, quantity=2)
    no_upc_row(db, it)
    db.commit()
    r = client.post(f"/supplies/{it.id}/upcs", data={"upc": "", "label": " "}, follow_redirects=False)
    assert "upc_error=label" in r.headers["location"]
    assert "needs a label" in client.get(r.headers["location"]).text
    r = client.post(f"/supplies/{it.id}/upcs", data={"upc": "", "label": "FAKE used dock", "quantity": "4"},
                    follow_redirects=False)
    assert "upc_error" not in r.headers["location"]
    db.refresh(it)
    row = it.upc_rows[1]
    assert (row.upc, row.label, row.quantity, it.quantity) == (None, "FAKE used dock", 4, 6)
    page = client.get(f"/supplies/{it.id}").text
    assert "Add loose row" in page and 'value="FAKE used dock"' in page
    r = client.post(f"/supplies/{it.id}/upcs/{row.id}/delete", follow_redirects=False)
    assert "upc_error=notempty" in r.headers["location"]
    client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"set": "0"})
    client.post(f"/supplies/{it.id}/upcs/{row.id}/delete")
    db.refresh(it)
    assert [(r.upc, r.quantity) for r in it.upcs] == [(None, 2)] and it.quantity == 2
    assert ("upc_removed", "No barcode", None, "label FAKE used dock") in _hist(db, it)


def test_delete_guard(db):
    it = _add(db)
    row = add_upc(db, it, "444444", "admin", quantity=2)
    db.commit()
    with pytest.raises(UpcError):
        remove_upc(db, row, "admin")
    adjust_upc(db, row, "admin", set_to=0)
    remove_upc(db, row, "admin")
    db.commit()
    assert db.scalar(select(SupplyUpc).where(SupplyUpc.upc == "444444")) is None
    assert ("upc_removed", "444444", None, None) in _hist(db, it)


def test_create_item_with_upc_puts_quantity_on_it(client, db):
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE HDMI", "upc": " 5555 5555 ",
                                       "quantity": "6"}, follow_redirects=False)
    assert r.status_code == 303
    it = db.scalar(select(SupplyItem).where(SupplyItem.name == "FAKE HDMI"))
    assert [(u.upc, u.quantity) for u in it.upcs] == [("55555555", 6)] and it.quantity == 6
    assert _hist(db, it) == [("created", None, "FAKE HDMI", "Barcode 55555555; on hand 6")]
    client.post("/supplies", data={"category": "Cables", "name": "FAKE plain", "quantity": "2"})
    plain = db.scalar(select(SupplyItem).where(SupplyItem.name == "FAKE plain"))
    assert [(u.upc, u.quantity) for u in plain.upcs] == [(None, 2)]
    # duplicate or bad UPC: form shown again, nothing created
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE dup", "upc": "55555555"})
    assert r.status_code == 400 and "already on another item" in r.text
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE bad", "upc": "12@ab"})
    assert r.status_code == 400 and "letters, digits and - . / only" in r.text
    assert db.scalar(select(SupplyItem).where(SupplyItem.name.in_(["FAKE dup", "FAKE bad"]))) is None
    assert 'value="777777"' in client.get("/supplies/new?upc=777777").text


def test_scan_known_upc_opens_item_with_row_highlighted(client, db):
    it = _add(db)
    row = add_upc(db, it, "666666666666", "admin", quantity=1)
    db.commit()
    assert 'action="/supplies/scan"' in client.get("/supplies").text
    r = client.get("/supplies/scan", params={"upc": " 666666666666\n"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/supplies/{it.id}?upc=666666666666#upc-{row.id}"
    page = client.get(r.headers["location"]).text
    assert f'id="upc-{row.id}" class="upc-hl"' in page
    r = client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"delta": "1"}, follow_redirects=False)
    assert r.headers["location"] == f"/supplies/{it.id}?adjusted=1&upc=666666666666#upc-{row.id}"
    db.refresh(it)
    assert (row.quantity, it.quantity) == (2, 2)


def test_scan_unknown_upc_offers_attach_or_create(client, db):
    it = _add(db, name="FAKE dock")
    _add(db, name="FAKE mouse")
    page = client.get("/supplies/scan", params={"upc": "888888888"}).text
    assert "Unknown barcode" in page and "/supplies/new?upc=888888888" in page and "FAKE mouse" in page
    page = client.get("/supplies/scan", params={"upc": "888888888", "q": "dock"}).text
    assert "FAKE dock" in page and "FAKE mouse" not in page
    r = client.post("/supplies/scan/attach", data={"upc": "888888888", "item": str(it.id), "quantity": "3",
                                                   "label": "FAKE grey"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/supplies/{it.id}?adjusted=1&upc=888888888")
    db.refresh(it)
    assert it.quantity == 3 and [(u.upc, u.label) for u in it.upcs] == [("888888888", "FAKE grey")]
    # now known
    assert client.get("/supplies/scan", params={"upc": "888888888"}, follow_redirects=False).status_code == 303


def test_scan_invalid_input_is_rejected_and_escaped(client, db):
    r = client.get("/supplies/scan", params={"upc": "<b>x</b>"})
    assert r.status_code == 400 and "4 to 40 characters" in r.text
    assert "<b>x</b>" not in r.text and "&lt;b&gt;" in r.text
    assert client.get("/supplies/scan", params={"upc": ""}, follow_redirects=False).status_code == 303


def test_item_page_upc_routes_label_delete_and_errors(client, db):
    it = _add(db, quantity=4)
    other = _add(db, name="FAKE other")
    add_upc(db, other, "999999", "admin")
    db.commit()
    r = client.post(f"/supplies/{it.id}/upcs", data={"upc": "999999"}, follow_redirects=False)
    assert "upc_error=taken" in r.headers["location"]
    assert "already on another item" in client.get(r.headers["location"]).text
    r = client.post(f"/supplies/{it.id}/upcs", data={"upc": "12"}, follow_redirects=False)
    assert "upc_error=invalid" in r.headers["location"]
    client.post(f"/supplies/{it.id}/upcs", data={"upc": "121212", "label": "FAKE 6 ft"})
    db.refresh(it)
    assert it.quantity == 4 and [r.upc for r in it.upc_rows] == [None, "121212"]  # old stock kept on No UPC
    row = it.upc_rows[1]
    client.post(f"/supplies/{it.id}/upcs/{row.id}/label", data={"label": "FAKE 10 ft"})
    client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"set": "2", "note": "FAKE count"})
    r = client.post(f"/supplies/{it.id}/upcs/{row.id}/delete", follow_redirects=False)
    assert "upc_error=notempty" in r.headers["location"]
    client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"delta": "-2"})
    client.post(f"/supplies/{it.id}/upcs/{row.id}/delete")
    assert client.post(f"/supplies/{other.id}/upcs/{it.upc_rows[0].id}/adjust",
                       data={"delta": "1"}).status_code == 404  # row of another item
    db.refresh(it)
    assert [r.upc for r in it.upcs] == [None] and it.quantity == 4
    hist = [h[:3] for h in _hist(db, it)]
    assert hist == [("upc_added", None, "121212"), ("upc_label", "FAKE 6 ft", "FAKE 10 ft"),
                    ("upc_quantity", "0", "2"), ("upc_quantity", "2", "0"), ("upc_removed", "121212", None)]
    assert all(h[3] and "121212" in h[3] for h in _hist(db, it)[1:4])
    page = client.get(f"/supplies/{it.id}").text
    assert "On hand by barcode" in page and "Barcode removed" in page


def test_low_stock_and_list_use_total(client, db):
    it = _add(db, reorder_at=3)
    add_upc(db, it, "131313", "admin", quantity=2)
    add_upc(db, it, "141414", "admin", quantity=2)
    db.commit()
    assert it.quantity == 4 and not it.low_stock
    adjust_upc(db, it.upc_rows[0], "admin", delta=-1)
    db.commit()
    assert it.quantity == 3 and it.low_stock
    assert "FAKE cable" in client.get("/supplies?low=1").text


def test_fnsku_barcode_scannable_and_lowercase_normalised(client, db):
    """Amazon FNSKU (letters and digits): accepted from the item page in lower case, stored upper case, scannable."""
    it = _add(db, name="FAKE charger")
    r = client.post(f"/supplies/{it.id}/upcs", data={"upc": " x004mo938b ", "quantity": "2"}, follow_redirects=False)
    assert "upc_error" not in r.headers["location"]
    db.refresh(it)
    row = it.upcs[0]
    assert (row.upc, it.quantity) == ("X004MO938B", 2)
    assert ("upc_added", None, "X004MO938B", "on hand 2") in _hist(db, it)
    for raw in ("X004MO938B", "x004mo938b"):
        r = client.get("/supplies/scan", params={"upc": raw}, follow_redirects=False)
        assert r.headers["location"] == f"/supplies/{it.id}?upc=X004MO938B#upc-{row.id}"
    page = client.get(f"/supplies/{it.id}?upc=X004MO938B").text
    assert f'id="upc-{row.id}" class="upc-hl"' in page and "<code>X004MO938B</code>" in page
    client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"delta": "-1"})
    assert ("upc_quantity", "2", "1", "Barcode X004MO938B") in _hist(db, it)
    # same code in another case is the same barcode: unique across items
    other = _add(db, name="FAKE other")
    r = client.post(f"/supplies/{other.id}/upcs", data={"upc": "X004mo938B"}, follow_redirects=False)
    assert "upc_error=taken" in r.headers["location"]
    # unknown FNSKU: scan page offers attach / new item; new item form takes it
    page = client.get("/supplies/scan", params={"upc": "x00fake01z"}).text
    assert "Unknown barcode <code>X00FAKE01Z</code>" in page and "/supplies/new?upc=X00FAKE01Z" in page
    client.post("/supplies", data={"category": "Cables", "name": "FAKE fnsku item", "upc": "x00fake01z",
                                   "quantity": "1"})
    new = db.scalar(select(SupplyItem).where(SupplyItem.name == "FAKE fnsku item"))
    assert [(u.upc, u.quantity) for u in new.upcs] == [("X00FAKE01Z", 1)]


@pytest.mark.parametrize("raw", ["X004MO938B<", "x004 mo938b!", "ab", "A" * 41])
def test_scan_rejects_bad_barcodes(client, db, raw):
    r = client.get("/supplies/scan", params={"upc": raw})
    assert r.status_code == 400 and "Barcode: letters, digits and - . / only, 4 to 40 characters." in r.text
    assert "<" not in raw or raw not in r.text


def test_label_autosave_and_free_text(client, db):
    it = _add(db)
    client.post(f"/supplies/{it.id}/upcs", data={"upc": "343434"})
    row = db.scalars(select(SupplyUpc).where(SupplyUpc.upc == "343434")).one()
    r = client.post(f"/supplies/{it.id}/upcs/{row.id}/label", data={"label": "FAKE 6 ft black"},
                    headers={"X-Requested-With": "autosave"}, follow_redirects=False)
    assert r.status_code == 204
    db.refresh(row)
    assert row.label == "FAKE 6 ft black"
    page = client.get(f"/supplies/{it.id}").text
    assert "data-autosave" in page and "/static/upc-label.js" in page
    client.post(f"/supplies/{it.id}/upcs/{row.id}/adjust", data={"delta": "1", "note": "FAKE count"})
    assert ("upc_quantity", "0", "1", "Barcode 343434 (FAKE 6 ft black); FAKE count") in _hist(db, it)
    r = client.post(f"/supplies/{it.id}/upcs/{row.id}/label", data={"label": "FAKE 12"}, follow_redirects=False)
    assert r.status_code == 303  # no-JS fallback still redirects


def test_label_autosave_pages_and_csp(client, db):
    """Every page with a barcode label input on an existing row autosaves; CSP must allow the fetch (connect-src)."""
    it = _add(db)
    client.post(f"/supplies/{it.id}/upcs", data={"upc": "565656", "label": "FAKE"})
    for url in (f"/supplies/{it.id}", f"/supplies/{it.id}?upc=565656"):
        r = client.get(url)
        page = r.text
        assert page.count("data-autosave") == 1  # the one barcode row
        assert '<script src="/static/upc-label.js"></script>' in page
        assert "connect-src 'self'" in r.headers["content-security-policy"]
    r = client.get("/static/upc-label.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript") and "autosave" in r.text
    # only the detail page edits an existing row's label: the edit/new/scan forms have no such input
    for url in (f"/supplies/{it.id}/edit", "/supplies/new", "/supplies/scan", "/supplies"):
        assert "/label\"" not in client.get(url).text, url
