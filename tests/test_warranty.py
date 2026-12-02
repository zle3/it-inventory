"""Warranty color levels (app/warranty.py) and their pills on device pages. Fake data only."""
from datetime import date, timedelta

import pytest

from app import warranty
from app.models import Device, DeviceReview
from app.warranty import warranty_info

TODAY = date(2026, 11, 3)


@pytest.mark.parametrize("offset, level, short", [
    (-400, "red", "Expired"),
    (-1, "red", "Expired"),
    (0, "red", "Ends today"),
    (1, "red", "1 day left"),
    (30, "red", "30 days left"),
    (31, "yellow", "< 1 year"),
    (365, "yellow", "< 1 year"),
    (366, "green", "> 1 year"),
    (2000, "green", "> 1 year"),
])
def test_levels_and_boundaries(offset, level, short):
    w = warranty_info(TODAY + timedelta(days=offset), TODAY)
    assert (w.level, w.days, w.short) == (level, offset, short)


def test_titles_say_days():
    assert warranty_info(TODAY - timedelta(days=12), TODAY).title == "Warranty expired 12 days ago"
    assert warranty_info(TODAY + timedelta(days=30), TODAY).title == "Less than 1 month: 30 days left"
    assert warranty_info(TODAY + timedelta(days=200), TODAY).title == "Less than 1 year: 200 days left"
    assert warranty_info(TODAY + timedelta(days=366), TODAY).title == "More than 1 year: 366 days left"


def test_no_date_is_neutral():
    w = warranty_info(None, TODAY)
    assert w.level == "none" and w.days is None and w.short == ""


def test_default_today_is_patchable(monkeypatch):
    monkeypatch.setattr(warranty, "today", lambda: TODAY)
    assert warranty_info(TODAY + timedelta(days=31)).level == "yellow"


@pytest.fixture
def fleet(db, monkeypatch):
    monkeypatch.setattr(warranty, "today", lambda: TODAY)
    rows = {
        "WRED0001": TODAY - timedelta(days=5),
        "WRED0002": TODAY + timedelta(days=30),
        "WYEL0001": TODAY + timedelta(days=31),
        "WGRN0001": TODAY + timedelta(days=366),
        "WNONE001": None,
    }
    devices = {s: Device(serial=s, warranty_end=end) for s, end in rows.items()}
    db.add_all(devices.values()); db.flush()
    return devices


def _pill(html, end):
    i = html.index(f">{end}<span class=\"w-note\">")
    return html[html.rindex("<span", 0, i):i]


def test_list_colors_warranty_column(client, fleet):
    html = client.get("/devices?view=all").text
    assert 'class="pill warranty w-red" title="Warranty expired 5 days ago"' in _pill(html, TODAY - timedelta(days=5))
    assert "w-red" in _pill(html, TODAY + timedelta(days=30))
    assert "w-yellow" in _pill(html, TODAY + timedelta(days=31))
    assert "w-green" in _pill(html, TODAY + timedelta(days=366))
    assert '<span class="w-note">Expired</span>' in html and '<span class="w-note">30 days left</span>' in html
    assert html.count("pill warranty") == 4  # no pill for the device without a date


def test_detail_colors_warranty_field(client, fleet):
    html = client.get(f"/devices/{fleet['WYEL0001'].id}").text
    assert "w-yellow" in _pill(html, TODAY + timedelta(days=31))
    assert "Less than 1 year: 31 days left" in html
    html = client.get(f"/devices/{fleet['WNONE001'].id}").text
    assert "pill warranty" not in html


def test_support_sheet_colors_warranty(client, db, fleet):
    r = DeviceReview(device_id=fleet["WRED0001"].id, reviewer="admin")
    db.add(r); db.flush()
    html = client.get(f"/reviews/{r.id}/support").text
    assert "w-red" in _pill(html, TODAY - timedelta(days=5))


def test_csv_export_unchanged(client, fleet):
    csv = client.get("/reports/devices.csv").text
    assert "w-red" not in csv and "pill" not in csv and str(TODAY + timedelta(days=31)) in csv
