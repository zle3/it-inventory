"""Shared look (app/templates/_ui.html): self-contained, accessible, consistent status pills."""
import re

from app.models import STATUSES, Device


def test_pages_load_nothing_external(client, db):
    db.add(Device(serial="FAKEUI1", status="Repair")); db.commit()
    for url in ("/devices", "/devices/1", "/scan", "/imports", "/reviews", "/reports", "/people", "/account"):
        page = client.get(url).text
        assert "<link" not in page and "@import" not in page and "url(" not in page
        assert re.findall(r"<script[^>]*>", page) in ([], ['<script src="/static/select.js">'])
        assert "prefers-reduced-motion" in page and "prefers-contrast" in page


def test_status_pills_for_every_status(client, db):
    db.add_all([Device(serial=f"FAKEPILL{i}", status=s) for i, s in enumerate(STATUSES)]); db.commit()
    page = client.get("/devices").text
    for s in STATUSES:
        assert re.search(r'<span class="pill p-[a-z]+( dim)?">' + re.escape(s) + "</span>", page), s
    assert 'aria-current="page">Devices</a>' in page
