"""Tickets module: import sync, encrypted storage, list, search, sort, edits. Fake tickets only."""
from datetime import datetime, timedelta, timezone

from app import crypto
from app.models import Ticket
from app.tickets import age

TSV = "Recid\tTicket #\tSummary Description\tContact\n1\t123456\tUnlock account for Jane Fake\tJane Fake\n2\t9\tPrinter jam\tJohn Fake\n"


def upload(client, text, name="export.tsv"):
    return client.post("/tickets/import", files={"file": (name, text.encode(), "text/plain")}, follow_redirects=False)


def test_import_adds_removes_and_keeps_notes(client, db):
    r = upload(client, TSV)
    assert r.status_code == 303 and r.headers["location"] == "/tickets?added=2&removed=0"
    client.post("/tickets/9", data={"summary": "my words", "owner": "Fake Owner", "back": "/tickets"})
    first_seen = db.get(Ticket, "9").first_seen
    r = upload(client, "Ticket #,Summary Description\n9,Printer jam again\n10,VPN down\n", "export.csv")
    assert r.headers["location"] == "/tickets?added=1&removed=1"
    db.expire_all()
    assert db.get(Ticket, "123456") is None
    kept = db.get(Ticket, "9")
    assert crypto.decrypt(kept.summary_enc) == "my words" and crypto.decrypt(kept.owner_enc) == "Fake Owner"
    assert kept.first_seen == first_seen
    assert crypto.decrypt(db.get(Ticket, "10").summary_enc) == "VPN down"


def test_ticket_text_is_never_plaintext_in_db(client, db):
    upload(client, TSV)
    client.post("/tickets/9", data={"owner": "Fake Owner"}, headers={"X-Autosave": "1"})
    raw = b"".join(v for t in db.query(Ticket) for v in (t.summary_enc or b"", t.owner_enc or b""))
    assert b"Jane Fake" not in raw and b"Fake Owner" not in raw and b"Printer" not in raw


def test_bad_export_changes_nothing(client, db):
    upload(client, TSV)
    for text in ("foo,bar\n1,2\n", "Ticket #,Summary Description\n"):
        r = upload(client, text)
        assert r.status_code == 400 and 'role="alert"' in r.text
    assert db.query(Ticket).count() == 2


def test_columns_come_from_settings(client, db):
    from app import site_settings
    site_settings.save(db, {"tickets_number_column": "Case ID", "tickets_summary_column": "Title"})
    db.commit()
    assert upload(client, "Case ID,Title\nC-1,Disk full\n", "x.csv").status_code == 303
    assert crypto.decrypt(db.get(Ticket, "C-1").summary_enc) == "Disk full"
    assert upload(client, TSV).status_code == 400


def test_list_search_and_sort(client, db):
    now = datetime.now(timezone.utc)
    for n, days, s in (("10", 1, "Printer jam"), ("9", 5, "VPN down"), ("100", 0, "Disk full")):
        db.add(Ticket(number=n, first_seen=now - timedelta(days=days), summary_enc=crypto.encrypt(s)))
    db.commit()

    def order(query):
        page = client.get("/tickets" + query).text
        return sorted(("100", "10", "9"), key=lambda n: page.index(f'<td class="num">{n}\n'))

    assert order("") == ["9", "10", "100"]
    assert order("?sort=number&dir=desc") == ["100", "10", "9"]
    assert order("?sort=age&dir=desc") == ["9", "10", "100"]  # oldest first
    assert order("?sort=age&dir=asc") == ["100", "10", "9"]
    page = client.get("/tickets?q=printer").text
    assert "Printer jam" in page and "VPN down" not in page


def test_autosave_and_form_save(client, db):
    upload(client, TSV)
    r = client.post("/tickets/9", data={"blocker": "vendor"}, headers={"X-Autosave": "1"})
    assert r.status_code == 204 and crypto.decrypt(db.get(Ticket, "9").blocker_enc) == "vendor"
    r = client.post("/tickets/9", data={"resolution": "replace", "back": "https://evil.example/"}, follow_redirects=False)
    assert r.headers["location"] == "/tickets"
    assert client.post("/tickets/nope", data={"owner": "x"}, headers={"X-Autosave": "1"}).status_code == 404


def test_locked_refuses(client):
    crypto.set_key(None)
    assert client.get("/tickets").status_code == 423
    assert client.post("/tickets/9", data={"owner": "x"}, headers={"X-Autosave": "1"}).status_code == 423
    assert upload(client, TSV).status_code == 423


def test_upload_size_limit(client, monkeypatch):
    from app.routers import tickets
    monkeypatch.setattr(tickets, "MAX_UPLOAD", 10)
    r = upload(client, TSV)
    assert r.status_code == 400 and "larger than" in r.text


def test_age_format():
    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    assert age(now - timedelta(minutes=5), now) == "<1h"
    assert age(now - timedelta(hours=5), now) == "5h"
    assert age(now - timedelta(days=3, hours=2), now) == "3d"
    assert age((now - timedelta(hours=2)).replace(tzinfo=None), now) == "2h"
