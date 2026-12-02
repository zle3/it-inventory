"""Purchasing guideline: markup, draft (HTML + .docx, marked DRAFT), publish (immutable releases), versions."""
import io

import docx
import pytest
from sqlalchemy import select

from app import guideline
from app.main import app
from app.models import GuidelineMeta, GuidelineRelease, GuidelineSection, SupplyItem
from test_supplies import seeded  # noqa: F401  (fixture)


def _doc(content: bytes):
    return docx.Document(io.BytesIO(content))


def _all_text(d) -> str:
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts += [c.text for c in row.cells]
    for s in d.sections:
        parts += [p.text for p in s.header.paragraphs] + [p.text for p in s.footer.paragraphs]
    return "\n".join(parts)


def _links(d) -> list[str]:
    out = [h.address for p in d.paragraphs for h in p.hyperlinks]
    for t in d.tables:
        for row in t.rows:
            for c in row.cells:
                out += [h.address for p in c.paragraphs for h in p.hyperlinks]
    return out


def test_parse_body_markup():
    blocks = guideline.parse_body(
        "Intro [Recipe](https://example.com/r) here.\n\n- one\n- two [x](javascript:alert(1))\n\n"
        "| A | B |\n|---|---|\n| 1 | [2](http://example.com/2) |\n\n| k | v |\n| k2 |")
    assert [b["type"] for b in blocks] == ["p", "ul", "table", "table"]
    assert blocks[0]["runs"] == [("Intro ", None), ("Recipe", "https://example.com/r"), (" here.", None)]
    assert blocks[1]["items"][1] == [("two [x](javascript:alert(1))", None)]  # only http(s) links become links
    assert blocks[2]["header"] == [[("A", None)], [("B", None)]]
    assert blocks[2]["rows"] == [[[("1", None)], [("2", "http://example.com/2")]]]
    assert blocks[3]["header"] is None and blocks[3]["rows"][1] == [[("k2", None)], []]


def test_versions():
    assert guideline.version_key("1.0.10") > guideline.version_key("1.0.9") > guideline.version_key("1.0")
    assert guideline.next_version("1.0.2") == "1.0.3"
    assert guideline.us_date(guideline.date(2026, 11, 6)) == "11/6/2026"


def test_draft_page_content(seeded, client):
    page = client.get("/templates/guideline/draft").text
    assert "IT Purchasing Guideline (DRAFT)" in page
    assert "DRAFT — not for purchasing — generated" in page
    assert "Version 1.0.2 (DRAFT), generated on" in page
    assert "Changes in this version:" in page
    for h in ("Purpose", "Business-grade definition", "STANDARD DESKTOP (Shared workstation, Standard user)",
              "Pre-approved products", "Default items", "DOCKS", "LAPTOP ACCESSORIES", "POWER"):
        assert f">{h}</h" in page, h
    assert "SPARES" not in page and "Velcro" not in page  # not guideline defaults
    assert "Example Thunderbolt 4 Dock. Part EXAMPLE-DOCK-100" in page
    assert ('<a href="https://www.example.com/products/thunderbolt-4-dock" target="_blank"'
            ' rel="noopener noreferrer">example.com</a>') in page
    assert 'rel="noopener noreferrer">deployment page</a>' in page
    assert "Any product that meets the minimum specifications" in page  # items without a standard product
    assert "@media print" in page and "@page" in page


def test_draft_docx_marked_and_structured(seeded, client):
    r = client.get("/templates/guideline/draft.docx")
    assert r.status_code == 200
    assert r.headers["content-type"] == guideline_type()
    assert "DRAFT" in r.headers["content-disposition"]
    d = _doc(r.content)
    heads = [(p.style.name, p.text) for p in d.paragraphs if p.style.name in ("Title", "Heading 1", "Heading 2")]
    assert heads[0] == ("Title", "IT Purchasing Guideline (DRAFT)")
    assert ("Heading 1", "Purpose") in heads and ("Heading 1", "Default items") in heads
    assert ("Heading 2", "STANDARD LAPTOP (Standard user)") in heads and ("Heading 2", "DOCKS") in heads
    assert ("Heading 2", "SPARES") not in heads
    assert d.sections[0].header.paragraphs[0].text.startswith("DRAFT — not for purchasing — generated ")
    assert "Version 1.0.2 DRAFT" in d.sections[0].footer.paragraphs[0].text
    assert any(p.text.startswith("Version 1.0.2 (DRAFT), generated on") for p in d.paragraphs)
    text = _all_text(d)
    assert "EXAMPLE-DOCK-100" in text and "Example 24-inch QHD monitor" in text and "Ethernet patch cable, Cat6, 14 ft" in text
    links = _links(d)
    assert "https://www.example.com/products/thunderbolt-4-dock" in links
    assert "https://www.example.com/deployment" in links
    # look of the original: Arial, Letter, 0.9" margins, bordered tables with a bold header row
    assert d.styles["Normal"].font.name == "Arial"
    s = d.sections[0]
    assert (s.page_width.inches, round(s.left_margin.inches, 2)) == (8.5, 0.9)
    cats = next(t for t in d.tables if t.rows[0].cells[0].text == "Category")
    assert [c.text for c in cats.rows[1].cells] == ["Shared workstation", "Desktop only"]
    assert cats.rows[0].cells[0].paragraphs[0].runs[0].bold


def guideline_type():
    return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _publish(client, version="1.0.2"):
    return client.post("/templates/guideline/publish", data={"version": version, "confirm": "yes"},
                       follow_redirects=False)


def test_publish_freezes_release(seeded, client):
    assert "Publish v1.0.2" in client.get("/templates/guideline/publish").text
    assert client.post("/templates/guideline/publish", data={"version": "1.0.2"}).status_code == 400  # no confirm
    r = _publish(client)
    assert r.status_code == 303
    rel = seeded.scalar(select(GuidelineRelease))
    assert (rel.version, rel.published_by) == ("1.0.2", "admin") and r.headers["location"].endswith(f"={rel.id}")
    assert rel.snapshot["version"] == "1.0.2" and rel.snapshot["supplies"][0]["category"] == "Monitors"
    meta = seeded.scalar(select(GuidelineMeta))
    assert (meta.version, meta.change_note) == ("1.0.3", None)  # next version prepared

    html_before = client.get(f"/templates/guideline/releases/{rel.id}").text
    docx_before = client.get(f"/templates/guideline/releases/{rel.id}.docx")
    assert docx_before.content == rel.docx
    assert 'filename="IT Purchasing Guideline v1.0.2.docx"' in docx_before.headers["content-disposition"]
    assert "DRAFT" not in html_before.split('<article')[1] and "Version 1.0.2, published " in html_before
    d = _doc(docx_before.content)
    assert d.paragraphs[0].text == "IT Purchasing Guideline" and "DRAFT" not in _all_text(d)
    assert any(p.text.startswith("Version 1.0.2, published ") for p in d.paragraphs)

    # later edits: item changed, item added, section removed, title changed
    dock = seeded.scalar(select(SupplyItem).where(SupplyItem.name == "Regular dock"))
    client.post(f"/supplies/{dock.id}", data={"category": "Docks", "name": "Regular dock", "product_name": "FAKE Dock 2",
                                              "part_number": "FAKE-PN-2", "in_guideline": "1"})
    added = seeded.scalar(select(SupplyItem).where(SupplyItem.name == "Label printer"))
    client.post("/supplies/bulk", data={"ids": [str(added.id)], "bulk_guideline": "yes"})
    sec = seeded.scalar(select(GuidelineSection).where(GuidelineSection.heading == "Preferred manufacturer"))
    client.post(f"/templates/guideline/sections/{sec.id}/delete", data={"confirm": "yes"})
    client.post("/templates/guideline/meta", data={"title": "FAKE Title", "version": "1.0.3", "change_note": "x"})

    assert client.get(f"/templates/guideline/releases/{rel.id}").text == html_before
    assert client.get(f"/templates/guideline/releases/{rel.id}.docx").content == docx_before.content
    rerendered = _all_text(_doc(guideline.render_docx(rel.snapshot, final=True, when=rel.published_at)))
    assert "EXAMPLE-DOCK-100" in rerendered and "FAKE-PN-2" not in rerendered and "Preferred manufacturer" in rerendered

    draft = client.get("/templates/guideline/draft").text
    assert "FAKE-PN-2" in draft and "EXAMPLE-DOCK-100" not in draft and "FAKE Title (DRAFT)" in draft

    overview = client.get("/templates/guideline").text
    assert "Changes since v1.0.2" in overview
    assert "Items added:</strong> Label printer" in overview
    assert "Items changed:</strong> Regular dock" in overview
    assert "Sections removed:</strong> Preferred manufacturer" in overview
    assert f'href="/templates/guideline/releases/{rel.id}.docx"' in overview and "v1.0.2" in overview


def test_version_must_increase(seeded, client):
    assert _publish(client).status_code == 303
    # the same or a lower version cannot be set or published again
    for v in ("1.0.2", "1.0.1", "1.0", "abc"):
        r = client.post("/templates/guideline/meta", data={"title": "IT Purchasing Guideline", "version": v})
        assert r.status_code == 400, v
    assert seeded.scalar(select(GuidelineMeta.version)) == "1.0.3"
    r = _publish(client, "1.0.2")  # stale form from before the first publish
    assert r.status_code == 400 and "version changed" in r.text
    assert len(seeded.scalars(select(GuidelineRelease)).all()) == 1
    # forced into the database behind the app's back, a duplicate is still refused at publish
    meta = seeded.scalar(select(GuidelineMeta))
    meta.version = "1.0.2"
    seeded.commit()
    r = _publish(client, "1.0.2")
    assert r.status_code == 400 and "already published" in r.text
    meta.version = "1.0.3"
    seeded.commit()
    assert _publish(client, "1.0.3").status_code == 303
    page = client.get("/templates/guideline").text
    assert page.index("v1.0.3") < page.index("v1.0.2")  # newest first


def test_releases_have_no_edit_or_delete_route():
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/templates/guideline/releases"):
            assert route.methods <= {"GET", "HEAD"}, (path, route.methods)


def test_release_not_found(seeded, client):
    assert client.get("/templates/guideline/releases/99").status_code == 404
    assert client.get("/templates/guideline/releases/99.docx").status_code == 404
    assert client.post("/templates/guideline/releases/1").status_code in (404, 405)


def test_edit_sections(seeded, client):
    r = client.post("/templates/guideline/sections", data={"heading": "FAKE Returns", "level": "1", "kind": "text",
                                                           "body": "- Return docks to IT\n- FAKE second"},
                    follow_redirects=False)
    assert r.status_code == 303
    new = seeded.scalar(select(GuidelineSection).where(GuidelineSection.heading == "FAKE Returns"))
    last_pos = new.position
    client.post(f"/templates/guideline/sections/{new.id}/move", data={"dir": "up"})
    seeded.refresh(new)
    assert new.position == last_pos - 1
    page = client.get("/templates/guideline/draft").text
    assert "<li>Return docks to IT</li>" in page
    # only one section lists the default items
    r = client.post("/templates/guideline/sections", data={"heading": "FAKE 2", "kind": "supplies", "body": ""})
    assert r.status_code == 400 and "Only one section" in r.text
    # delete needs the confirmation box
    client.post(f"/templates/guideline/sections/{new.id}/delete", data={})
    assert seeded.get(GuidelineSection, new.id) is not None
    client.post(f"/templates/guideline/sections/{new.id}/delete", data={"confirm": "yes"})
    assert seeded.get(GuidelineSection, new.id) is None


def test_guideline_works_without_seed(client, db):
    """A database without the migration seed (create_all) still renders: a meta row is created on demand."""
    db.add(SupplyItem(category="Docks", name="FAKE dock", links=[], in_guideline=True))
    db.commit()
    assert "FAKE dock" in client.get("/templates/guideline/draft").text
    assert _doc(client.get("/templates/guideline/draft.docx").content).paragraphs[0].text.endswith("(DRAFT)")


def test_export_zip_includes_release_docx(seeded, client):
    import zipfile
    _publish(client)
    z = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip").content))
    assert z.read("guideline/IT Purchasing Guideline v1.0.2.docx") == seeded.scalar(select(GuidelineRelease.docx))


# ---------------------------------------------------------------- typical prices

def _row(d, name):
    """The default-items table row whose first cell is `name`, as cell texts, plus that table's header."""
    for t in d.tables:
        for row in t.rows:
            if row.cells[0].text == name:
                return [c.text for c in row.cells], [c.text for c in t.rows[0].cells], row
    raise AssertionError(name)


def _set_price(db, name, price):
    from decimal import Decimal
    it = db.scalar(select(SupplyItem).where(SupplyItem.name == name))
    it.typical_price = None if price is None else Decimal(price)
    db.commit()


def test_prices_in_snapshot_draft_and_docx(seeded, client):
    _set_price(seeded, "Regular dock", "1234.5")
    snap = guideline.snapshot(seeded)
    items = {i["name"]: i for g in snap["supplies"] for i in g["items"]}
    assert items["Regular dock"]["typical_price"] == "1234.50"
    assert all("typical_price" in i for i in items.values())

    page = client.get("/templates/guideline/draft").text
    assert '<th scope="col">Typical price</th>' in page and 'class="items priced"' in page
    assert "<td>$1,234.50</td>" in page and "<td>—</td>" in page  # unset prices show a dash
    assert f"Typical prices are estimates as of {guideline.us_date(guideline.today())} and may change." in page

    d = _doc(client.get("/templates/guideline/draft.docx").content)
    cells, header, row = _row(d, "Regular dock")
    assert header == ["Item", "Minimum specifications", "Standard product", "Buy from", "Typical price"]
    assert cells[4] == "$1,234.50"
    assert row.cells[4].paragraphs[0].alignment == guideline.WD_ALIGN_PARAGRAPH.RIGHT
    unpriced = next(n for n, i in items.items() if i["typical_price"] is None)
    assert _row(d, unpriced)[0][4] == "—"
    assert any(p.text.startswith("Typical prices are estimates as of ") for p in d.paragraphs)
    # still fits Letter with 0.9" margins
    t = next(t for t in d.tables if t.rows[0].cells[0].text == "Item")
    assert sum(c.width for c in t.rows[0].cells) == guideline.Twips(guideline._TEXT_WIDTH)


def test_old_snapshot_without_prices_renders_without_column(seeded, client):
    assert _publish(client).status_code == 303
    rel = seeded.scalar(select(GuidelineRelease))
    old = {**rel.snapshot, "supplies": [{**g, "items": [{k: v for k, v in i.items() if k != "typical_price"}
                                                       for i in g["items"]]} for g in rel.snapshot["supplies"]]}
    rel.snapshot = old  # as stored by releases made before prices existed
    seeded.commit()
    _set_price(seeded, "Regular dock", "287.65")
    page = client.get(f"/templates/guideline/releases/{rel.id}").text
    assert page.count("<tr>") > 5 and "Typical price" not in page and "—</td>" not in page
    assert 'class="items"' in page and "estimates as of" not in page
    d = _doc(guideline.render_docx(old, final=True, when=rel.published_at))
    cells, header, _ = _row(d, "Regular dock")
    assert header == guideline.SUPPLY_COLUMNS and len(cells) == 4
    assert "estimates as of" not in _all_text(d)
    # diff against the old release: only items that now have a price are reported
    overview = client.get("/templates/guideline").text
    assert "Prices changed:</strong> Regular dock (— → $287.65)" in overview
    assert "Items changed" not in overview


def test_published_prices_frozen_and_diff_reports_changes(seeded, client):
    _set_price(seeded, "Regular dock", "287.65")
    assert _publish(client).status_code == 303
    rel = seeded.scalar(select(GuidelineRelease))
    assert any(i["typical_price"] == "287.65" for g in rel.snapshot["supplies"] for i in g["items"])
    html_before = client.get(f"/templates/guideline/releases/{rel.id}").text
    assert "<td>$287.65</td>" in html_before
    assert f"estimates as of {guideline.us_date(rel.published_at)}" in html_before
    assert _row(_doc(rel.docx), "Regular dock")[0][4] == "$287.65"
    assert "No changes since v1.0.2" in client.get("/templates/guideline").text

    _set_price(seeded, "Regular dock", "299")
    assert client.get(f"/templates/guideline/releases/{rel.id}").text == html_before
    assert client.get(f"/templates/guideline/releases/{rel.id}.docx").content == rel.docx
    assert "<td>$299.00</td>" in client.get("/templates/guideline/draft").text
    overview = client.get("/templates/guideline").text
    assert "Prices changed:</strong> Regular dock ($287.65 → $299.00)" in overview
    assert "Items changed" not in overview

    _set_price(seeded, "Regular dock", None)
    assert "Prices changed:</strong> Regular dock ($287.65 → —)" in client.get("/templates/guideline").text


def test_shipping_section_in_draft_html_and_docx(seeded, client):
    page = client.get("/templates/guideline/draft").text
    assert ">Shipping and delivery</h" in page and "ATTN: &lt;department&gt;" in page
    assert page.index(">Bulk purchasing and refresh</h") < page.index(">Shipping and delivery</h") < page.index(
        ">Pre-approved products</h")
    d = _doc(client.get("/templates/guideline/draft.docx").content)
    assert ("Heading 1", "Shipping and delivery") in [(p.style.name, p.text) for p in d.paragraphs]
    assert "All packages must be addressed to ATTN: <department>." in _all_text(d)


def test_shipping_section_listed_as_change_since_release_without_it(seeded):
    old = guideline.snapshot(seeded)
    old["sections"] = [s for s in old["sections"] if s["heading"] != "Shipping and delivery"]
    assert guideline.changes(old, guideline.snapshot(seeded))["sections_added"] == ["Shipping and delivery"]


def test_nav_has_merged_add_devices_and_templates(client):
    page = client.get("/devices").text
    assert ">Add devices</a>" in page and ">Templates</a>" in page
    assert ">Scan</a>" not in page.split("</nav>")[0] and ">Import</a>" not in page.split("</nav>")[0]
    assert 'aria-current="page">Add devices</a>' in client.get("/scan").text
    assert 'aria-current="page">Add devices</a>' in client.get("/imports").text
    assert 'aria-current="page">Templates</a>' in client.get("/templates/guideline/draft").text
    scan, imp = client.get("/scan").text, client.get("/imports").text
    assert 'href="/imports"' in scan and 'href="/scan"' in imp and "autofocus" in scan


def test_templates_landing_lists_templates(client):
    page = client.get("/templates").text
    assert "/templates/guideline" in page and "/imports/template.csv" in page
    assert 'href="/templates"' in client.get("/supplies").text
    assert "/supplies/guideline" not in client.get("/supplies").text


def test_old_guideline_urls_redirect(client):
    r = client.get("/supplies/guideline/draft?x=1", follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/templates/guideline/draft?x=1"
    assert client.get("/supplies/guideline", follow_redirects=False).headers["location"] == "/templates/guideline"
    r = client.post("/supplies/guideline/publish", data={"version": "1.0.2"}, follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/templates/guideline/publish"
    assert client.get("/supplies/guidelinefoo", follow_redirects=False).status_code == 404
    assert client.get("/templates/guideline").status_code == 200
