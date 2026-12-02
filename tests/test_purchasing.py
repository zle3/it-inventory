"""Purchasing: validation, vendor, paste parser, import preview/confirm, mark ordered + audit, copy payload,
pages. Generic made-up items only."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import PurchaseHistory, PurchaseItem
from app.purchasing import (classify, clean_link, copy_html, copy_text, parse_paste, validate_item, vendor_from_link)

TAB = "\t"


def add(db, name="Test cable", qty=2, purpose="Spare", link="https://example.com/p/1", **kw):
    it = PurchaseItem(name=name, quantity=qty, purpose=purpose, link=link, vendor=vendor_from_link(link),
                      **{"archived": False, **kw})
    db.add(it)
    db.commit()
    return it


# ---- validation -------------------------------------------------------------

@pytest.mark.parametrize("bad", ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "ftp://example.com/x",
                                 "//example.com/x", "https://", "https://exa mple.com", "example.com/x",
                                 "https://example.com/" + "a" * 2000])
def test_bad_links_rejected(bad):
    link, err = clean_link(bad)
    assert link is None and err


def test_good_links_and_blank():
    assert clean_link(" https://example.com/p?x=1 ") == ("https://example.com/p?x=1", None)
    assert clean_link("http://example.com")[1] is None
    assert clean_link("  ") == (None, None)


def test_vendor_derivation():
    assert vendor_from_link("https://www.amazon.com/dp/X1") == "Amazon"
    assert vendor_from_link("https://smile.amazon.com/dp/X1") == "Amazon"
    assert vendor_from_link("https://www.uline.com/Product/1") == "Uline"
    assert vendor_from_link("https://shop.example.com/a") == "shop.example.com"
    assert vendor_from_link(None) is None


def test_validate_item_limits():
    v, e = validate_item("Test cable", "", "", "")
    assert not e and v["quantity"] == 1 and v["vendor"] is None
    assert validate_item("", "1", "", "")[1]
    assert validate_item("x" * 201, "1", "", "")[1]
    assert validate_item("x", "0", "", "")[1]
    assert validate_item("x", "abc", "", "")[1]
    assert validate_item("x", "1", "p" * 501, "")[1]
    v, e = validate_item("x", "3", "", "https://example.com/a", vendor="  Custom ")
    assert not e and v["vendor"] == "Custom"


# ---- paste parser -----------------------------------------------------------

def test_parse_tabs_header_blank_lines():
    text = ("Item\tQuantity\tPurpose\tLink\n\n"
            f"Test cable{TAB}3{TAB}Spare stock{TAB}https://example.com/a\n"
            f"Test box{TAB}{TAB}{TAB}\n   \n")
    rows = parse_paste(text)
    assert [r.values["name"] for r in rows] == ["Test cable", "Test box"]
    assert rows[0].values["quantity"] == 3 and rows[0].values["vendor"] == "example.com"
    assert rows[1].values["quantity"] == 1 and not rows[1].errors


def test_parse_multi_space_fallback_and_quotes():
    rows = parse_paste('Test cable  4  For desks  https://example.com/a\n"Test, box"\t2\tx\t')
    assert rows[0].values["quantity"] == 4 and rows[0].values["purpose"] == "For desks"
    assert rows[0].values["link"] == "https://example.com/a"
    assert rows[1].values["name"] == "Test, box"


def test_parse_header_only_first_row_and_case():
    rows = parse_paste("ITEM  QTY  PURPOSE  LINK\nTest item  1  y  ")
    assert len(rows) == 1 and rows[0].line == 2
    assert len(parse_paste("Test item\t1\n" "Item\t1\n")) == 2  # not first row: kept


def test_parse_bad_rows_flagged():
    rows = parse_paste(f"Test a{TAB}zero{TAB}p{TAB}\nTest b{TAB}0\nTest c{TAB}1{TAB}p{TAB}javascript:x\n"
                       f"Test d{TAB}1{TAB}p{TAB}https://example.com{TAB}extra\n{TAB}1")
    assert all(r.errors for r in rows) and len(rows) == 5
    assert "Quantity" in rows[0].errors[0] and "Link" in rows[2].errors[0] and "columns" in rows[3].errors[0]
    assert "Item is required" in rows[4].errors[0]


# ---- import preview / confirm ----------------------------------------------

def test_classify_duplicates(db):
    add(db, "Test cable", link="https://example.com/a")
    add(db, "Test no link", link=None)
    rows = classify(db, parse_paste(
        f"Other name{TAB}1{TAB}{TAB}https://example.com/a/\n"  # same link (trailing slash, other name)
        f"TEST NO LINK{TAB}1\n"                                  # same name, no link
        f"Fresh{TAB}1{TAB}{TAB}https://example.com/new\n"
        f"Fresh again{TAB}1{TAB}{TAB}https://example.com/new\n"  # repeats earlier line
        f"Bad{TAB}x\n"))
    assert [r.status for r in rows] == ["duplicate", "duplicate", "new", "duplicate", "invalid"]
    assert rows[0].match_id is not None and rows[3].match_id is None


def test_preview_saves_nothing_confirm_adds(client, db):
    text = f"Test cable{TAB}3{TAB}Spare{TAB}https://example.com/a\nBad{TAB}x"
    r = client.post("/purchasing/import", data={"text": text})
    assert r.status_code == 200 and "Invalid" in r.text and "New" in r.text
    assert db.scalars(select(PurchaseItem)).all() == []
    r = client.post("/purchasing/import/confirm", data={"text": text}, follow_redirects=False)
    assert r.status_code == 303
    items = db.scalars(select(PurchaseItem)).all()
    assert [(i.name, i.quantity, i.vendor) for i in items] == [("Test cable", 3, "example.com")]
    h = db.scalars(select(PurchaseHistory)).all()
    assert [x.field for x in h] == ["created"] and h[0].actor == "admin"


def test_confirm_duplicates_skipped_or_updated(client, db):
    it = add(db, "Test cable", qty=1, purpose="Old", link="https://example.com/a")
    text = f"Test cable{TAB}9{TAB}New purpose{TAB}https://example.com/a"
    client.post("/purchasing/import/confirm", data={"text": text})
    db.refresh(it)
    assert (it.quantity, it.purpose) == (1, "Old")
    assert len(db.scalars(select(PurchaseItem)).all()) == 1
    client.post("/purchasing/import/confirm", data={"text": text, "update_duplicates": "1"})
    db.refresh(it)
    assert (it.quantity, it.purpose) == (9, "New purpose")
    assert {h.field for h in db.scalars(select(PurchaseHistory))} == {"quantity", "purpose"}


# ---- mark ordered, audit ----------------------------------------------------

def test_mark_ordered_selected_only_and_audited(client, db):
    a, b = add(db, "Test a"), add(db, "Test b", link=None)
    r = client.post("/purchasing/mark-ordered", data={"ids": [str(a.id)], "back": "/purchasing"}, follow_redirects=False)
    assert r.status_code == 303
    db.refresh(a), db.refresh(b)
    assert a.last_ordered_at is not None and b.last_ordered_at is None
    h = db.scalars(select(PurchaseHistory)).all()
    assert len(h) == 1 and (h[0].item_id, h[0].field, h[0].actor, h[0].note) == (a.id, "last_ordered_at", "admin", "Marked ordered")
    assert h[0].old_value is None and h[0].new_value


def test_mark_ordered_back_is_not_open_redirect(client, db):
    a = add(db)
    r = client.post("/purchasing/mark-ordered", data={"ids": [str(a.id)], "back": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"].startswith("/purchasing?")


def test_edit_audited_and_validated(client, db):
    it = add(db, "Test cable", qty=2)
    r = client.post(f"/purchasing/{it.id}", data={"name": "Test cable", "quantity": "5", "purpose": "x",
                                                  "link": "javascript:alert(1)"})
    assert r.status_code == 400 and "web address starting with https" in r.text
    db.refresh(it)
    assert it.quantity == 2
    client.post(f"/purchasing/{it.id}", data={"name": "Test cable", "quantity": "5", "purpose": "x",
                                              "link": "https://example.com/p/1"})
    db.refresh(it)
    assert it.quantity == 5
    fields = {h.field: (h.old_value, h.new_value) for h in db.scalars(select(PurchaseHistory))}
    assert fields["quantity"] == ("2", "5") and fields["purpose"] == ("Spare", "x")
    assert client.get(f"/purchasing/{it.id}/edit").text.count("<td>admin</td>") == 2


def test_qty_buttons_floor_at_one_and_archive(client, db):
    it = add(db, qty=1)
    client.post(f"/purchasing/{it.id}/qty", data={"delta": "-1"})
    db.refresh(it)
    assert it.quantity == 1
    client.post(f"/purchasing/{it.id}/qty", data={"delta": "1"})
    db.refresh(it)
    assert it.quantity == 2
    client.post(f"/purchasing/{it.id}/archive", data={"archived": "yes"})
    db.refresh(it)
    assert it.archived is True
    assert [h.field for h in db.scalars(select(PurchaseHistory))] == ["quantity", "archived"]


# ---- pages ------------------------------------------------------------------

def test_list_page_escapes_hides_archived_filters(client, db):
    add(db, "<script>alert(1)</script>", purpose="<b>x</b>")
    add(db, "Test hidden", link=None, archived=True)
    db.commit()
    html = client.get("/purchasing").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "<b>x</b>" not in html
    assert "Test hidden" not in html
    assert 'target="_blank" rel="noopener noreferrer"' in html
    assert "Test hidden" in client.get("/purchasing?show=archived").text
    assert "Test hidden" not in client.get("/purchasing?q=script").text
    assert 'href="/purchasing"' in html and ">Purchasing</a>" in html


def test_new_item_form_creates_and_rejects(client, db):
    r = client.post("/purchasing", data={"name": "Test cable", "quantity": "2", "link": "javascript:x"})
    assert r.status_code == 400 and db.scalars(select(PurchaseItem)).all() == []
    r = client.post("/purchasing", data={"name": "Test cable", "quantity": "2", "link": "https://www.uline.com/p/1"},
                    follow_redirects=False)
    assert r.status_code == 303 and db.scalars(select(PurchaseItem)).one().vendor == "Uline"


def test_pages_require_login(db):
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.main import app
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as c:
            assert c.get("/purchasing", follow_redirects=False).status_code in (303, 401)
            assert c.post("/purchasing/mark-ordered", data={}, follow_redirects=False).status_code in (303, 401)
    finally:
        app.dependency_overrides.clear()


# ---- copy payload -----------------------------------------------------------

def test_copy_text_and_html(db):
    it = add(db, 'Test "cable" <x>', purpose="Line1\nLine2\tTab", link="https://example.com/a?b=1&c=2")
    t = copy_text([it]).split("\n")
    assert t[0] == "Item\tQuantity\tPurpose\tLink"
    assert t[1].split("\t") == ['Test "cable" <x>', "2", "Line1 Line2 Tab", "https://example.com/a?b=1&c=2"]
    h = copy_html([it])
    assert h.startswith("<table") and "border:1px solid" in h and "<th" in h
    assert "&lt;x&gt;" in h and "<x>" not in h and "b=1&amp;c=2" in h


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_browser_payload_matches_server(db):
    items = [add(db, 'Test "cable" <x>', purpose="Line1\nLine2", link="https://example.com/a?b=1&c=2"),
             add(db, "Test box", qty=7, purpose=None, link=None)]
    rows = [{"name": i.name, "quantity": str(i.quantity), "purpose": i.purpose or "", "link": i.link or ""} for i in items]
    js = Path(__file__).parent.parent / "app" / "static" / "purchasing.js"
    out = subprocess.run(["node", "-e", f"const p=require({json.dumps(str(js))}).payload({json.dumps(rows)});"
                          "process.stdout.write(JSON.stringify(p))"], capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got["text"] == copy_text(items) and got["html"] == copy_html(items)


def test_copy_button_wiring(client, db):
    add(db)
    html = client.get("/purchasing").text
    assert "data-purchasing-copy" in html and "cb-ghost" in html and "/static/purchasing.js" in html
    assert 'data-name="Test cable"' in html
