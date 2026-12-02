"""Supplies: migration seed, CRUD, quantity adjust + history, low stock, bulk, CSV. SQLite fixtures, no people."""
import csv
import io
import re

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.db import get_db
from app.main import app
from app.migrate import upgrade_to_head
from app.models import (LEGACY_SUPPLY_CATEGORIES, SUPPLY_CATEGORIES, GuidelineMeta, GuidelineSection, SupplyHistory,
                        SupplyItem)

SEED_COUNT = 48  # 58 seeded by 0008, minus the 10 untouched Spares items 0009 deletes


@pytest.fixture
def seeded(tmp_path, client):
    """A database built by the migrations (so it holds the 0008 seed), served to the test client."""
    engine = create_engine(f"sqlite:///{tmp_path / 's.db'}")
    upgrade_to_head(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    session.close()


def _item(db, name):
    return db.scalar(select(SupplyItem).where(SupplyItem.name == name))


def _add(db, **kw):
    it = SupplyItem(**({"category": "Cables", "name": "FAKE cable", "links": []} | kw))
    db.add(it)
    db.commit()
    return it


# ---------------------------------------------------------------- migration seed

def test_seed_items_categories_and_defaults(seeded):
    items = list(seeded.scalars(select(SupplyItem).order_by(SupplyItem.id)))
    assert len(items) == SEED_COUNT
    cats = list(dict.fromkeys(i.category for i in items))
    # seeded in the list's order; Networking (added later) has no seeded items
    assert cats == [c for c in SUPPLY_CATEGORIES if c != "Networking"]
    assert all(i.quantity == 0 and i.reorder_at is None and i.active for i in items)
    assert not any("desktops and laptops" in i.name.lower() or i.name.upper() == "USER DEVICES" for i in items)

    dock = _item(seeded, "Regular dock")
    assert (dock.product_name, dock.part_number) == ("Example Thunderbolt 4 Dock", "EXAMPLE-DOCK-100")
    assert dock.links == ["https://www.example.com/products/thunderbolt-4-dock"]
    assert "MAC address pass-through" in dock.min_specs
    ws = _item(seeded, "Workstation dock")
    assert ws.part_number == "EXAMPLE-DOCK-170" and ws.links[0].startswith("https://www.example.com/")
    assert _item(seeded, "Workstation dock split cable").links == []
    mon = _item(seeded, 'Monitor, 24" QHD')
    assert mon.product_name == "Example 24-inch QHD monitor" and "VESA 100" in mon.min_specs

    names = {i.name for i in items}
    for split in ("Monitor arm, single", "Monitor arm, dual", 'Privacy screen, 14"', 'Privacy screen, 16"',
                  "Power cord, C13", "Power cord, C5", "Power cord, C7", "Label printer",
                  "Label printer tape", "External SSD", "Drive enclosure"):
        assert split in names, split
    assert sorted(n for n in names if n.startswith("Ethernet patch cable")) == sorted(
        f"Ethernet patch cable, Cat6, {x}" for x in ("6 in", "1 ft", "3 ft", "7 ft", "14 ft"))

    by_cat = {}
    for i in items:
        by_cat.setdefault(i.category, set()).add(i.in_guideline)
    for c in ("Monitors", "Docks", "Laptop accessories", "Cables", "Keyboard and mouse", "Audio and video", "Power"):
        assert by_cat[c] == {True}, c
    assert not any(i.category == "Spares" or i.name.startswith("Spare ") for i in items)  # dropped by 0009
    for c in ("Desktop support tools", "Supplies"):
        assert by_cat[c] == {False}, c
    # positions run 1..n inside each category
    for c in SUPPLY_CATEGORIES:
        if c == "Networking":
            continue
        pos = [i.position for i in items if i.category == c]
        assert pos == list(range(1, len(pos) + 1))


def test_seed_guideline_sections_and_version(seeded):
    heads = [s.heading for s in seeded.scalars(select(GuidelineSection).order_by(GuidelineSection.position))]
    assert heads[:7] == ["Purpose", "Categories", "Business-grade definition", "Preferred manufacturer", "Warranty and support",
                         "Minimum specifications for all devices", "Specifications by device"]
    assert "STANDARD LAPTOP (Standard user)" in heads and "PERFORMANCE LAPTOP (Power user)" in heads
    assert heads[-4:] == ["Bulk purchasing and refresh", "Shipping and delivery", "Pre-approved products",
                          "Default items"]  # Shipping and delivery: added by 0011
    meta = seeded.scalar(select(GuidelineMeta))
    assert (meta.title, meta.version) == ("IT Purchasing Guideline", "1.0.2")
    assert meta.change_note


def test_upgrade_from_0007_keeps_data_and_is_idempotent(tmp_path):
    from alembic import command
    from app.migrate import alembic_config
    engine = create_engine(f"sqlite:///{tmp_path / 'u.db'}")
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0007")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO devices (id, category, serial, status, disposition, manual_fields, created_at,"
                          " updated_at) VALUES (1, 'Dock', 'FAKEDOCK1', 'In stock', '', '[]', :t, :t)"), {"t": now})
    upgrade_to_head(engine)

    def counts():
        with engine.connect() as conn:
            return tuple(conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
                         for t in ("supply_items", "guideline_sections", "guideline_meta", "devices"))

    first = counts()
    assert first[0] == SEED_COUNT and first[2] == 1 and first[3] == 1
    with engine.begin() as conn:  # an owner's edits survive a re-run of 0008
        conn.execute(text("UPDATE supply_items SET quantity = 7 WHERE name = 'Regular dock'"))
        conn.execute(text("UPDATE alembic_version SET version_num = '0007'"))
    upgrade_to_head(engine)
    upgrade_to_head(engine)
    assert counts() == first
    with engine.connect() as conn:
        assert conn.execute(text("SELECT quantity FROM supply_items WHERE name = 'Regular dock'")).scalar_one() == 7
        assert conn.execute(text("SELECT serial FROM devices")).scalar_one() == "FAKEDOCK1"


# ---------------------------------------------------------------- pages and CRUD

def test_list_grouped_with_steppers(seeded, client):
    _add(seeded, name="FAKE switch", category="Networking")
    page = client.get("/supplies").text
    assert 'aria-current="page">Supplies</a>' in page
    positions = [page.index(f">{c} <span") for c in SUPPLY_CATEGORIES]
    assert positions == sorted(positions)
    dock = _item(seeded, "Regular dock")
    assert f'formaction="/supplies/{dock.id}/adjust" name="delta" value="1"' in page
    assert 'aria-label="Add one Regular dock"' in page
    # minus is disabled at 0
    assert re.search(rf'formaction="/supplies/{dock.id}/adjust" name="delta" value="-1" disabled', page)
    assert re.findall(r"<script[^>]*>", page) == ['<script src="/static/select.js">']


def test_create_edit_and_history(client, db):
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE USB-A cable", "min_specs": "USB 3.2",
                                       "product_name": "FAKE Cable Co", "part_number": "FC-1", "quantity": "4",
                                       "reorder_at": "2", "location": "Shelf A",
                                       "links": "https://example.com/fake-1\n\nhttps://example.com/fake-2",
                                       "in_guideline": "1"}, follow_redirects=False)
    assert r.status_code == 303
    it = _item(db, "FAKE USB-A cable")
    assert it.quantity == 4 and it.reorder_at == 2 and it.in_guideline and it.links == [
        "https://example.com/fake-1", "https://example.com/fake-2"]
    page = client.get(f"/supplies/{it.id}").text
    assert 'href="https://example.com/fake-1" target="_blank" rel="noopener noreferrer"' in page

    form = {"category": "Cables", "name": "FAKE USB-A cable", "min_specs": "USB 3.2 Gen 2", "product_name": "FAKE Cable Co",
            "part_number": "FC-2", "reorder_at": "", "location": "Shelf A", "links": "https://example.com/fake-1"}
    assert client.post(f"/supplies/{it.id}", data=form, follow_redirects=False).status_code == 303
    db.refresh(it)
    assert it.part_number == "FC-2" and it.reorder_at is None and not it.in_guideline
    hist = {h.field: (h.old_value, h.new_value, h.actor) for h in db.scalars(
        select(SupplyHistory).where(SupplyHistory.item_id == it.id))}
    assert hist["created"][1] == "FAKE USB-A cable"
    assert hist["part_number"] == ("FC-1", "FC-2", "admin")
    assert hist["reorder_at"] == ("2", None, "admin")
    assert hist["in_guideline"] == ("yes", "no", "admin")
    assert "quantity" not in hist  # the edit form does not change the count


@pytest.mark.parametrize("form, msg", [
    ({"category": "Cables", "name": ""}, "Name is required"),
    ({"category": "Nope", "name": "x"}, "Category"),
    ({"category": "Cables", "name": "x", "links": "javascript:alert(1)"}, "Purchase links"),
    ({"category": "Cables", "name": "x", "reorder_at": "-1"}, "Reorder at"),
    ({"category": "Cables", "name": "x", "quantity": "lots"}, "On hand"),
])
def test_create_validation(client, db, form, msg):
    r = client.post("/supplies", data=form)
    assert r.status_code == 400 and msg in r.text
    assert db.scalar(select(SupplyItem)) is None


def test_quick_adjust_and_history(client, db):
    it = _add(db)
    r = client.post(f"/supplies/{it.id}/adjust", data={"delta": "1", "back": "/supplies?category=Cables"},
                    follow_redirects=False)
    assert r.headers["location"] == f"/supplies?category=Cables&adjusted={it.id}#item-{it.id}"
    client.post(f"/supplies/{it.id}/adjust", data={"delta": "1", "back": "/supplies"})
    client.post(f"/supplies/{it.id}/adjust", data={"delta": "-1", "back": "/supplies"})
    db.refresh(it)
    assert it.quantity == 1
    assert "FAKE cable: 1 on hand." in client.get(f"/supplies?adjusted={it.id}").text
    client.post(f"/supplies/{it.id}/adjust", data={"set": "10", "note": "FAKE count", "back": f"/supplies/{it.id}"})
    client.post(f"/supplies/{it.id}/adjust", data={"delta": "-25"})  # floors at 0
    client.post(f"/supplies/{it.id}/adjust", data={"delta": "-1"})   # already 0: no row
    db.refresh(it)
    assert it.quantity == 0
    rows = [(h.field, h.old_value, h.new_value, h.note, h.actor) for h in db.scalars(
        select(SupplyHistory).where(SupplyHistory.item_id == it.id).order_by(SupplyHistory.id))]
    assert rows == [("quantity", "0", "1", None, "admin"), ("quantity", "1", "2", None, "admin"),
                    ("quantity", "2", "1", None, "admin"), ("quantity", "1", "10", "FAKE count", "admin"),
                    ("quantity", "10", "0", None, "admin")]
    page = client.get(f"/supplies/{it.id}").text
    assert "FAKE count" in page and "On hand" in page


def test_adjust_rejects_bad_input_and_foreign_back(client, db):
    it = _add(db)
    r = client.post(f"/supplies/{it.id}/adjust", data={"delta": "abc"}, follow_redirects=False)
    assert r.headers["location"] == f"/supplies/{it.id}?error=qty#adjust"
    for back in ("//evil.example/x", "https://evil.example/", "/devices"):
        r = client.post(f"/supplies/{it.id}/adjust", data={"delta": "1", "back": back}, follow_redirects=False)
        assert r.headers["location"].startswith(f"/supplies/{it.id}?adjusted=1"), back
    assert client.post("/supplies/999/adjust", data={"delta": "1"}).status_code == 404


def test_low_stock_pill_and_filter(client, db):
    low = _add(db, name="FAKE low", quantity=2, reorder_at=2)
    out = _add(db, name="FAKE out", quantity=0, reorder_at=1)
    ok = _add(db, name="FAKE ok", quantity=3, reorder_at=2)
    none = _add(db, name="FAKE none", quantity=0)
    assert low.low_stock and out.low_stock and not ok.low_stock and not none.low_stock
    page = client.get("/supplies").text
    assert '<span class="pill p-orange">Low stock</span>' in page and '<span class="pill p-red">Out of stock</span>' in page
    assert "2 item(s) low" in page
    page = client.get("/supplies?low=1").text
    assert "FAKE low" in page and "FAKE out" in page and "FAKE ok" not in page and "FAKE none" not in page


def test_filters_category_guideline_and_inactive(client, db):
    _add(db, name="FAKE in guide", in_guideline=True)
    _add(db, name="FAKE headset", category="Audio and video")
    gone = _add(db, name="FAKE retired")
    client.post(f"/supplies/{gone.id}/active", data={"active": "no"})
    db.refresh(gone)
    assert gone.active is False
    assert db.scalar(select(SupplyHistory.new_value).where(SupplyHistory.field == "active")) == "no"
    page = client.get("/supplies").text
    assert "FAKE retired" not in page and "FAKE headset" in page
    assert "FAKE retired" in client.get("/supplies?status=inactive").text
    page = client.get("/supplies?guideline=yes").text
    assert "FAKE in guide" in page and "FAKE headset" not in page
    page = client.get("/supplies?category=Audio+and+video").text
    assert "FAKE headset" in page and "FAKE in guide" not in page
    client.post(f"/supplies/{gone.id}/active", data={"active": "yes"})
    db.refresh(gone)
    assert gone.active


def test_bulk_adjust(client, db):
    a, b, c = _add(db, name="FAKE a", quantity=1), _add(db, name="FAKE b", quantity=5), _add(db, name="FAKE c")
    r = client.post("/supplies/bulk", data={"ids": [str(a.id), str(b.id)], "bulk_delta": "3", "bulk_note": "FAKE PO",
                                            "bulk_location": "Closet", "bulk_guideline": "yes",
                                            "back": "/supplies?select=all"}, follow_redirects=False)
    assert r.headers["location"] == "/supplies?updated=2"
    for it in (a, b, c):
        db.refresh(it)
    assert (a.quantity, b.quantity, c.quantity) == (4, 8, 0)
    assert a.location == b.location == "Closet" and a.in_guideline and not c.in_guideline
    notes = set(db.scalars(select(SupplyHistory.note).where(SupplyHistory.field == "quantity")))
    assert notes == {"FAKE PO"}
    client.post("/supplies/bulk", data={"ids": [str(a.id)], "bulk_set": "0", "bulk_active": "no"})
    db.refresh(a)
    assert a.quantity == 0 and a.active is False
    assert client.post("/supplies/bulk", data={"ids": [str(a.id)], "bulk_delta": "x"}).status_code == 400


def test_supplies_csv_and_export_zip(client, db):
    import zipfile
    _add(db, name="=FAKE formula", quantity=1, reorder_at=1, links=["https://example.com/a", "https://example.com/b"])
    _add(db, name="FAKE headset", category="Audio and video")
    r = client.get("/reports/supplies.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][:4] == ["id", "category", "name", "min_specs"]
    by_name = {row[2]: dict(zip(rows[0], row)) for row in rows[1:]}
    f = by_name["'=FAKE formula"]  # formula injection neutralised
    assert f["links"] == "https://example.com/a;https://example.com/b" and f["low_stock"] == "yes"
    rows = list(csv.reader(io.StringIO(client.get("/reports/supplies.csv?category=Audio+and+video").content
                                       .decode("utf-8-sig"))))
    assert [r[2] for r in rows[1:]] == ["FAKE headset"]
    z = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip").content))
    assert "FAKE headset" in z.read("supplies.csv").decode("utf-8-sig")
    assert "supplies.csv" in z.read("README.txt").decode()
    assert "Supplies CSV" in client.get("/reports").text


def test_names_are_escaped(client, db):
    it = _add(db, name="<script>alert(1)</script>", in_guideline=True)
    for url in ("/supplies", f"/supplies/{it.id}", "/templates/guideline/draft"):
        page = client.get(url).text
        assert "<script>alert(1)" not in page and "&lt;script&gt;" in page, url


def test_supply_pages_load_nothing_external(seeded, client):
    it = _item(seeded, "Regular dock")
    for url in ("/supplies", f"/supplies/{it.id}", f"/supplies/{it.id}/edit", "/supplies/new", "/templates/guideline",
                "/templates/guideline/draft", "/templates/guideline/edit", "/templates/guideline/publish",
                "/templates/guideline/sections/1", "/templates/guideline/sections/new"):
        r = client.get(url)
        assert r.status_code == 200, url
        page = r.text
        assert "<link" not in page and "@import" not in page and "url(" not in page, url
        assert re.findall(r"<script[^>]*>", page) in ([], ['<script src="/static/select.js">'], ['<script src="/static/upc-label.js">']), url
        assert "script-src 'self';" in r.headers["content-security-policy"]
        # every outside link opens without referrer or opener
        for a in re.findall(r'<a [^>]*href="https?://[^"]*"[^>]*>', page):
            assert 'rel="noopener noreferrer"' in a, (url, a)


# ---------------------------------------------------------------- dropped category "Spares" (migration 0009)

def test_spares_not_offered_for_new_items(seeded, client):
    assert "Spares" not in SUPPLY_CATEGORIES and "Spares" in LEGACY_SUPPLY_CATEGORIES
    assert "<option>Spares</option>" not in client.get("/supplies/new?category=Spares").text
    assert ">Spares</option>" not in client.get("/supplies").text  # no Spares items: no filter option
    r = client.post("/supplies", data={"category": "Spares", "name": "FAKE spare"})
    assert r.status_code == 400 and "Category: choose one of the listed categories." in r.text
    assert _item(seeded, "FAKE spare") is None
    page = client.get("/supplies").text
    assert "Reorder at is the amount to keep on hand" in page


def test_leftover_spares_item_shows_edits_and_filters(seeded, client):
    it = SupplyItem(category="Spares", position=1, name="FAKE kept spare", links=[], quantity=2, active=False,
                    in_guideline=False)
    seeded.add(it)
    seeded.commit()
    assert "<option selected>Spares</option>" in client.get(f"/supplies/{it.id}/edit").text
    assert "FAKE kept spare" in client.get(f"/supplies/{it.id}").text
    r = client.post(f"/supplies/{it.id}", data={"category": "Spares", "name": "FAKE kept spare", "reorder_at": "1"},
                    follow_redirects=False)
    assert r.status_code == 303
    seeded.refresh(it)
    assert (it.category, it.reorder_at) == ("Spares", 1)
    page = client.get("/supplies?category=Spares&status=all").text
    assert "<option selected>Spares</option>" in page and "FAKE kept spare" in page
    # moving it to a current category works; it cannot come back to Spares afterwards
    client.post(f"/supplies/{it.id}", data={"category": "Power", "name": "FAKE kept spare"})
    seeded.refresh(it)
    assert it.category == "Power"
    assert client.post(f"/supplies/{it.id}", data={"category": "Spares", "name": "x"}).status_code == 400
    assert ">Spares</option>" not in client.get("/supplies").text


def test_guideline_draft_has_no_spares(seeded, client):
    page = client.get("/templates/guideline/draft").text
    assert "SPARES" not in page.upper() and "Spare dock" not in page


# ---------------------------------------------------------------- typical price (migration 0010)

@pytest.mark.parametrize("raw, expected", [
    ("$1,234.50", "1234.50"), ("1234.5", "1234.50"), ("12", "12.00"), ("0", "0.00"), (" $ 9.99 ", "9.99"),
    ("1,000,000", "1000000.00"), (".5", "0.50"), ("", None), ("   ", None), (None, None),
])
def test_parse_price_accepts(raw, expected):
    from decimal import Decimal
    from app.supplies import parse_price
    assert parse_price(raw) == (None if expected is None else Decimal(expected))


@pytest.mark.parametrize("raw, msg", [
    ("-5", "cannot be negative"), ("$-5", "cannot be negative"), ("-$5", "cannot be negative"),
    ("abc", "enter an amount"), ("12,34", "enter an amount"), ("1e3", "enter an amount"), ("NaN", "enter an amount"),
    ("$", "enter an amount"), ("1.2.3", "enter an amount"), ("1.234", "2 decimal places"),
    ("100000000", "at most $99,999,999.99"),
])
def test_parse_price_rejects(raw, msg):
    from app.supplies import PriceError, parse_price
    with pytest.raises(PriceError, match=re.escape(msg)):
        parse_price(raw)


def test_usd_and_stock_value():
    from decimal import Decimal
    from app.supplies import stock_value, usd
    assert usd(Decimal("1234.5")) == "$1,234.50" and usd(None) == "" and usd(Decimal("0")) == "$0.00"
    a = SupplyItem(name="a", quantity=3, typical_price=Decimal("10.50"))
    b = SupplyItem(name="b", quantity=0, typical_price=Decimal("99.00"))
    c = SupplyItem(name="c", quantity=7, typical_price=None)
    assert stock_value([a, b, c]) == (Decimal("31.50"), 2)
    assert stock_value([c]) == (None, 0)


def test_price_on_form_item_page_and_history(client, db):
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE priced cable", "quantity": "2",
                                       "typical_price": "$1,234.5"}, follow_redirects=False)
    assert r.status_code == 303
    it = _item(db, "FAKE priced cable")
    assert str(it.typical_price) == "1234.50"
    assert "$1,234.50" in client.get(f"/supplies/{it.id}").text
    assert 'value="1234.50"' in client.get(f"/supplies/{it.id}/edit").text
    base = {"category": "Cables", "name": "FAKE priced cable"}
    # garbage and negatives: 400 with a clear message, value kept in the form, nothing saved
    for bad, msg in (("twelve", "Typical price: enter an amount"), ("-3", "Typical price: cannot be negative.")):
        r = client.post(f"/supplies/{it.id}", data=base | {"typical_price": bad})
        assert r.status_code == 400 and msg in r.text and f'value="{bad}"' in r.text
    client.post(f"/supplies/{it.id}", data=base | {"typical_price": "1234.50"})  # same value: no history row
    client.post(f"/supplies/{it.id}", data=base | {"typical_price": "19.99"})
    client.post(f"/supplies/{it.id}", data=base | {"typical_price": ""})  # blank = none
    db.refresh(it)
    assert it.typical_price is None
    rows = [(h.old_value, h.new_value, h.actor) for h in db.scalars(
        select(SupplyHistory).where(SupplyHistory.item_id == it.id, SupplyHistory.field == "typical_price")
        .order_by(SupplyHistory.id))]
    assert rows == [("1234.50", "19.99", "admin"), ("19.99", None, "admin")]
    page = client.get(f"/supplies/{it.id}").text
    assert "Typical price" in page and "Not set" in page
    r = client.post("/supplies", data={"category": "Cables", "name": "FAKE bad", "typical_price": "-1"})
    assert r.status_code == 400 and "Typical price: cannot be negative." in r.text
    assert _item(db, "FAKE bad") is None


def test_price_column_and_stock_value_on_list(client, db):
    from decimal import Decimal
    _add(db, name="FAKE priced", quantity=3, typical_price=Decimal("1200.50"))
    _add(db, name="FAKE unpriced", quantity=5)
    _add(db, name="FAKE headset", category="Audio and video", quantity=2)
    page = client.get("/supplies").text
    assert "Typical price</th>" in page
    row = re.search(r'<tr id="item-\d+">(?:(?!</tr>).)*FAKE priced<(?:(?!</tr>).)*</tr>', page, re.S).group(0)
    assert '<td class="num nowrap">$1,200.50</td>' in row
    row = re.search(r'<tr id="item-\d+">(?:(?!</tr>).)*FAKE unpriced<(?:(?!</tr>).)*</tr>', page, re.S).group(0)
    assert '<td class="num nowrap"></td>' in row and "$" not in row
    # Cables: 3 x 1200.50, unpriced item not counted; Audio and video has no price: no stock value shown
    assert "Stock value (priced items): $3,601.50" in page and "(1 of 2 priced)" in page
    assert page.count("Stock value (priced items):") == 1
    assert '<td class="num nowrap stock-value">$3,601.50</td>' in page and "1 of 3 priced" in page


def test_list_without_prices_shows_no_stock_value(client, db):
    _add(db, name="FAKE unpriced", quantity=5)
    page = client.get("/supplies").text
    assert "Stock value" not in page and "<tfoot>" not in page


def test_bulk_set_and_clear_price(client, db):
    from decimal import Decimal
    a, b, c = _add(db, name="FAKE a"), _add(db, name="FAKE b", typical_price=Decimal("5")), _add(db, name="FAKE c")
    r = client.post("/supplies/bulk", data={"ids": [str(a.id), str(b.id)], "bulk_price": "$1,050.00",
                                            "back": "/supplies"}, follow_redirects=False)
    assert r.headers["location"] == "/supplies?updated=2"
    for it in (a, b, c):
        db.refresh(it)
    assert (str(a.typical_price), str(b.typical_price), c.typical_price) == ("1050.00", "1050.00", None)
    hist = {(h.item_id, h.old_value, h.new_value) for h in db.scalars(
        select(SupplyHistory).where(SupplyHistory.field == "typical_price"))}
    assert hist == {(a.id, None, "1050.00"), (b.id, "5.00", "1050.00")}
    r = client.post("/supplies/bulk", data={"ids": [str(a.id)], "bulk_price": "-2"})
    assert r.status_code == 400 and "cannot be negative" in r.text
    client.post("/supplies/bulk", data={"ids": [str(a.id)], "bulk_price_clear": "1"})
    db.refresh(a)
    assert a.typical_price is None
    assert 'name="bulk_price"' in client.get("/supplies").text


def test_price_in_csv_and_export_zip(client, db):
    import zipfile
    from decimal import Decimal
    _add(db, name="FAKE priced", typical_price=Decimal("1234.5"))
    _add(db, name="FAKE unpriced")
    rows = list(csv.reader(io.StringIO(client.get("/reports/supplies.csv").content.decode("utf-8-sig"))))
    assert "typical_price" in rows[0]
    by_name = {row[2]: dict(zip(rows[0], row)) for row in rows[1:]}
    assert by_name["FAKE priced"]["typical_price"] == "1234.50" and by_name["FAKE unpriced"]["typical_price"] == ""
    z = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip").content))
    assert "typical_price" in z.read("supplies.csv").decode("utf-8-sig").splitlines()[0]
    assert "typical_price" in z.read("README.txt").decode()


def test_networking_category_sits_between_power_and_support_tools():
    assert SUPPLY_CATEGORIES.index("Networking") == SUPPLY_CATEGORIES.index("Power") + 1
    assert SUPPLY_CATEGORIES.index("Networking") < SUPPLY_CATEGORIES.index("Desktop support tools")


# ---------------------------------------------------------------- duplicate

def _src(db, **kw):
    return _add(db, name="FAKE <b>src</b>", category="Power", min_specs="12V", product_name="FAKE Brand",
                part_number="PN-9", links=["https://example.com/fake-d"], reorder_at=3, typical_price=12.5,
                location="Shelf Z", notes="FAKE note", in_guideline=True, quantity=7, **kw)


def test_duplicate_form_prefilled(client, db):
    src = _src(db)
    page = client.get(f"/supplies/{src.id}").text
    assert f'href="/supplies/new?from={src.id}"' in page
    r = client.get(f"/supplies/new?from={src.id}")
    assert r.status_code == 200
    t = r.text
    assert "copy of FAKE &lt;b&gt;src&lt;/b&gt;" in t and "<b>src</b>" not in t
    for s in ("12V", "FAKE Brand", "PN-9", "https://example.com/fake-d", 'value="3"', "12.50", "Shelf Z", "FAKE note"):
        assert s in t
    assert re.search(r'<option selected>Power</option>', t) and "checked" in t
    assert re.search(r'name="quantity"[^>]*value="0"', t)
    assert re.search(r'name="upc"[^>]*value=""', t)
    assert f'name="from_id" value="{src.id}"' in t
    assert db.scalar(select(SupplyItem).where(SupplyItem.id != src.id)) is None  # nothing saved


def test_duplicate_post_creates_separate_item_with_note(client, db):
    src = _src(db)
    form = {"category": "Power", "name": "FAKE copy", "from_id": str(src.id), "quantity": "0"}
    r = client.post("/supplies", data=form, follow_redirects=False)
    assert r.status_code == 303
    new = _item(db, "FAKE copy")
    assert new.id != src.id and new.quantity == 0 and src.quantity == 7
    h = db.scalar(select(SupplyHistory).where(SupplyHistory.item_id == new.id, SupplyHistory.field == "created"))
    assert h.note == f"Duplicated from #{src.id} FAKE <b>src</b>"


@pytest.mark.parametrize("raw", ["abc", "999999", "-1", "", "1.5", "99999999999999999999"])
def test_duplicate_bad_from_ignored(client, db, raw):
    _src(db)
    r = client.get("/supplies/new", params={"from": raw})
    assert r.status_code == 200 and "copy of" not in r.text and "from_id" not in r.text
    client.post("/supplies", data={"category": "Power", "name": "FAKE plain", "from_id": raw})
    h = db.scalar(select(SupplyHistory).where(SupplyHistory.item_id == _item(db, "FAKE plain").id))
    assert h.note is None


def test_duplicate_inactive_source_blank(client, db):
    src = _src(db, active=False)
    r = client.get(f"/supplies/new?from={src.id}")
    assert r.status_code == 200 and "copy of" not in r.text and "PN-9" not in r.text
