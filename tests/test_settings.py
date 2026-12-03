"""Settings page (app/site_settings.py): per-site values in the database, defaults, validation, and their use in the
AD commands and the purchasing guideline. Also: the fresh-install seeds hold no organization-specific content."""
import io
import os
import json

import docx
import pytest
from sqlalchemy import select, text

from app import guideline, site_settings
from app.models import AppSetting, Device, GuidelineMeta
from test_supplies import seeded  # noqa: F401  (fixture)


def company_terms():
    """Company terms from the local, never-committed denylist used by tools/portable-check (empty if absent)."""
    path = os.environ.get("PORTABLE_DENYLIST") or os.path.expanduser("~/.config/portable-denylist.txt")
    try:
        with open(path, encoding="utf-8-sig") as f:
            return [t.strip() for t in f if t.strip() and not t.lstrip().startswith("#")]
    except OSError:
        return []

DEFAULTS = {
    "ad_script_path": r"C:\home\tools\Add-ComputerToOU.ps1",
    "ad_description_marker": "CHANGE ME",
    "guideline_default_title": "IT Purchasing Guideline",
    "guideline_author": "IT",
    "tickets_number_column": "Ticket #",
    "tickets_summary_column": "Summary Description",
}
GOOD = {
    "ad_script_path": r"D:\Scripts\Join OU\Add-Computer.ps1",
    "ad_description_marker": "NEW PC",
    "guideline_default_title": "FAKE Buying Guide",
    "guideline_author": "FAKE Desk",
    "tickets_number_column": "FAKE Case",
    "tickets_summary_column": "FAKE Title",
}


def test_defaults_without_rows(db):
    assert site_settings.DEFAULTS == DEFAULTS
    assert site_settings.get_all(db) == DEFAULTS


def test_migration_seeds_the_defaults(seeded):
    rows = {r.key: r.value for r in seeded.scalars(select(AppSetting))}
    assert rows == DEFAULTS
    assert site_settings.get_all(seeded) == DEFAULTS


def test_page_needs_login(db):
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.main import app
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as c:
            r = c.get("/settings", follow_redirects=False)
            assert r.status_code in (303, 401) and "Settings</h1>" not in r.text
            r = c.post("/settings", data=GOOD, follow_redirects=False)
            assert r.status_code in (303, 401)
    finally:
        app.dependency_overrides.clear()
    assert db.scalar(select(AppSetting)) is None


def test_page_shows_and_saves(client, db):
    page = client.get("/settings").text
    assert "Settings</h1>" in page and 'href="/settings" aria-current="page"' in page
    assert 'value="C:\\home\\tools\\Add-ComputerToOU.ps1"' in page and 'value="CHANGE ME"' in page
    r = client.post("/settings", data=GOOD, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?saved=1"
    assert site_settings.get_all(db) == GOOD
    assert "Saved." in client.get("/settings?saved=1").text
    assert 'href="/settings"' in client.get("/devices").text  # linked from every page


def _cmds(client, db, serial="FAKEPC01"):
    db.add(Device(serial=serial, category="Laptop"))
    db.commit()
    return client.get(f"/devices/{db.scalar(select(Device.id).where(Device.serial == serial))}").text


def test_settings_change_ad_commands(client, db):
    page = _cmds(client, db)
    assert "&amp; &#39;C:\\home\\tools\\Add-ComputerToOU.ps1&#39;" in page and "&#39;CHANGE ME &#39;" in page
    assert "-like &#39;CHANGE ME*&#39;" in page
    client.post("/settings", data=GOOD)
    page = client.get("/devices/1").text
    assert "&amp; &#39;D:\\Scripts\\Join OU\\Add-Computer.ps1&#39; -ComputerName &#39;FAKEPC01&#39;" in page
    assert "&#39;NEW PC &#39;" in page and "-like &#39;NEW PC*&#39;" in page
    assert "CHANGE ME" not in page and "home\\tools" not in page


def test_ad_commands_quote_settings_values():
    from app.adcommands import ad_commands
    cmds = dict(ad_commands("Desktop", "FAKEPC01", script=r"\\srv\share\a$b.ps1", marker="X;Y"))
    assert cmds["Copy add to OU"].startswith(r"& '\\srv\share\a$b.ps1' -ComputerName 'FAKEPC01' -Description ('X;Y ' + ")
    assert "-like 'X;Y*'" in cmds["Copy AD check"]


def test_settings_change_guideline_title_and_author(seeded, client):
    def author(content):
        return docx.Document(io.BytesIO(content)).core_properties.author

    assert author(client.get("/templates/guideline/draft.docx").content) == "IT"
    client.post("/settings", data=GOOD)
    assert author(client.get("/templates/guideline/draft.docx").content) == "FAKE Desk"
    assert client.post("/templates/guideline/publish", data={"version": "1.0.2", "confirm": "yes"}).status_code == 200
    rel = guideline.latest_release(seeded)
    assert docx.Document(io.BytesIO(rel.docx)).core_properties.author == "FAKE Desk"
    # the default title is used when the guideline has no title row yet
    seeded.query(GuidelineMeta).delete()
    seeded.commit()
    assert guideline.get_meta(seeded).title == "FAKE Buying Guide"


@pytest.mark.parametrize("key,value", [
    ("ad_script_path", ""),
    ("ad_script_path", "Add-ComputerToOU.ps1"),  # not a full path
    ("ad_script_path", r"C:\tools\script.bat"),  # not .ps1
    ("ad_script_path", r"C:\tools\it's.ps1"),  # quote
    ("ad_script_path", "C:\\tools\\a\u2019b.ps1"),  # PowerShell curly quote
    ("ad_script_path", 'C:\\tools\\"x".ps1'),
    ("ad_script_path", "C:\\tools\\x.ps1\nRemove-Item C:\\"),  # newline
    ("ad_script_path", r"C:\tools\x.ps1; Remove-Item C:\x.ps1"),  # second colon
    ("ad_script_path", "C:\\" + "a" * 260 + ".ps1"),
    ("ad_description_marker", ""),
    ("ad_description_marker", "X" * 41),
    ("ad_description_marker", "it's"),
    ("ad_description_marker", 'say "hi"'),
    ("ad_description_marker", "NEW*"),
    ("ad_description_marker", "a`b"),
    ("ad_description_marker", "line\nbreak"),
    ("ad_description_marker", "tab\there"),
    ("guideline_default_title", ""),
    ("guideline_default_title", "T" * 201),
    ("guideline_author", "A" * 101),
    ("guideline_author", "two\nlines"),
])
def test_bad_values_rejected(client, db, key, value):
    assert site_settings.validate(key, value)
    r = client.post("/settings", data={**GOOD, key: value})
    assert r.status_code == 400 and 'role="alert"' in r.text
    assert db.scalar(select(AppSetting)) is None  # nothing saved
    assert site_settings.get_all(db) == DEFAULTS


def test_bad_stored_value_falls_back_to_default(db):
    db.add(AppSetting(key="ad_script_path", value="x'; Remove-Item C:\\"))
    db.commit()
    assert site_settings.get(db, "ad_script_path") == DEFAULTS["ad_script_path"]


def test_good_values_accepted():
    for key, value in {**GOOD, **DEFAULTS}.items():
        assert site_settings.validate(key, value) is None, (key, value)
    assert site_settings.validate("ad_script_path", r"\\server\share\Add-ComputerToOU.ps1") is None


# ---------------------------------------------------------------- fresh-install seeds (0008, 0011)

FORBIDDEN = ["cdw", "pharmaceutical", "lenovo", "attn: it department", "entra", "kiosk", "premier support",
             "thinkpad", "thinkcentre"] + [t.casefold() for t in company_terms()]


def test_seeds_hold_no_organization_specific_content(seeded):
    conn = seeded.connection()
    parts = [" ".join(str(c or "") for c in row) for row in conn.execute(text(
        "SELECT heading, body FROM guideline_sections"))]
    parts += [" ".join(str(c or "") for c in row) for row in conn.execute(text(
        "SELECT category, name, min_specs, product_name, part_number, links, notes FROM supply_items"))]
    parts += [str(t) for (t,) in conn.execute(text("SELECT title || ' ' || coalesce(change_note, '') FROM guideline_meta"))]
    blob = "\n".join(parts).casefold()
    assert "attn: <department>" in blob  # the generic shipping section is there
    for word in FORBIDDEN:
        assert word not in blob, word
    assert "$" not in blob  # no prices
    links = [u for (raw,) in conn.execute(text("SELECT links FROM supply_items")) for u in json.loads(raw)]
    assert links and all(u.startswith("https://www.example.com/") for u in links)
