"""IT Purchasing Guideline: built from guideline sections plus the default supply items.

Draft: snapshot(db) of the current data, rendered on request and marked DRAFT everywhere; never stored.
Release: publish() freezes a snapshot (and the .docx bytes made from it) in guideline_releases. A release is never
edited or deleted; a newer version supersedes it. Rendering only reads the snapshot, so a release looks the same
however items change later.

Section body markup (plain text, see GuidelineSection): blank lines separate blocks, "- " lines are bullets,
"|" lines are a table ("|---|" after the first row marks a header row), [text](https:// address) is a link.
Links are written into the page and the document only; the app never fetches them.
"""
import io
import re
from datetime import date, datetime, timezone

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Twips
from sqlalchemy import func, select

from app import site_settings
from app.models import GuidelineMeta, GuidelineRelease, GuidelineSection, SupplyItem, utcnow
from app.supplies import group_by_category, link_label, ordered, safe_links, usd

DEFAULT_TITLE = site_settings.DEFAULTS["guideline_default_title"]  # the Settings page can change it
DEFAULT_AUTHOR = site_settings.DEFAULTS["guideline_author"]  # the Settings page can change it
DRAFT_MARK = "DRAFT — not for purchasing"
SUPPLY_COLUMNS = ["Item", "Minimum specifications", "Standard product", "Buy from"]
PRICE_COLUMN = "Typical price"  # only for snapshots that carry typical_price (made after it was added)
NO_PRICE = "—"
ITEM_KEYS = ["name", "min_specs", "product_name", "part_number", "links"]
VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}$")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")


# ---------------------------------------------------------------- versions and dates

def version_key(v: str) -> tuple[int, ...]:
    parts = [int(p) for p in (v or "").split(".")] if VERSION_RE.match(v or "") else [0]
    return tuple(parts + [0] * (4 - len(parts)))


def next_version(v: str) -> str:
    """1.0.2 -> 1.0.3 (last number + 1)."""
    if not VERSION_RE.match(v or ""):
        return "1.0.0"
    parts = v.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def us_date(d) -> str:
    """11/6/2026, like the original document."""
    if isinstance(d, datetime):
        d = d.date()
    return f"{d.month}/{d.day}/{d.year}"


# ---------------------------------------------------------------- body markup

def inline(text: str) -> list[tuple[str, str | None]]:
    """Split text into (text, url) runs; url is None for plain text."""
    runs, pos = [], 0
    for m in _LINK.finditer(text):
        if m.start() > pos:
            runs.append((text[pos:m.start()], None))
        runs.append((m.group(1), m.group(2)))
        pos = m.end()
    if pos < len(text):
        runs.append((text[pos:], None))
    return runs


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def parse_body(body: str) -> list[dict]:
    """Blocks: {"type": "p", "runs"} | {"type": "ul", "items": [runs]} | {"type": "table", "header", "rows"}."""
    blocks = []
    for chunk in re.split(r"\n\s*\n", (body or "").replace("\r\n", "\n").strip()):
        lines = [ln for ln in chunk.split("\n") if ln.strip()]
        if not lines:
            continue
        if all(ln.lstrip().startswith("|") for ln in lines):
            rows = [_cells(ln) for ln in lines]
            header = None
            if len(rows) > 1 and all(re.fullmatch(r":?-{2,}:?", c) for c in rows[1]):
                header, rows = rows[0], rows[2:]
            width = max(len(r) for r in ([header] if header else []) + rows)
            pad = lambda r: [inline(c) for c in r + [""] * (width - len(r))]  # noqa: E731
            blocks.append({"type": "table", "header": pad(header) if header else None, "rows": [pad(r) for r in rows]})
        elif all(ln.lstrip().startswith("- ") for ln in lines):
            blocks.append({"type": "ul", "items": [inline(ln.lstrip()[2:].strip()) for ln in lines]})
        else:
            blocks.append({"type": "p", "runs": inline(" ".join(ln.strip() for ln in lines))})
    return blocks


# ---------------------------------------------------------------- snapshot (the document's data)

def get_meta(db) -> GuidelineMeta:
    meta = db.scalar(select(GuidelineMeta).order_by(GuidelineMeta.id))
    if meta is None:  # databases created without migrations (tests); the migration seeds one row
        meta = GuidelineMeta(title=site_settings.get(db, "guideline_default_title"), version="1.0.0", change_note=None)
        db.add(meta)
        db.flush()
    return meta


def snapshot(db) -> dict:
    """Everything the document shows, as plain JSON data."""
    meta = get_meta(db)
    sections = db.scalars(select(GuidelineSection).order_by(GuidelineSection.position, GuidelineSection.id))
    items = db.scalars(ordered(select(SupplyItem).where(SupplyItem.active.is_(True),
                                                        SupplyItem.in_guideline.is_(True))))
    return {
        "title": meta.title, "version": meta.version, "change_note": meta.change_note or "",
        "sections": [{"level": s.level, "heading": s.heading, "kind": s.kind, "body": s.body or ""}
                     for s in sections],
        "supplies": [{"category": cat, "items": [{"name": i.name, "min_specs": i.min_specs or "",
                                                 "product_name": i.product_name or "",
                                                 "part_number": i.part_number or "",
                                                 "links": safe_links(i.links),
                                                 "typical_price": _price_text(i.typical_price)} for i in group]}
                     for cat, group in group_by_category(items)],
    }


def _price_text(value) -> str | None:
    """Typical price as JSON-safe text with cents ("287.65"), None when unset."""
    return None if value is None else f"{value:.2f}"


def has_prices(snap: dict) -> bool:
    """Snapshots made before prices were added have no typical_price key: they render without the price column."""
    return any("typical_price" in i for g in snap.get("supplies", []) for i in g["items"])


def latest_release(db) -> GuidelineRelease | None:
    releases = list(db.scalars(select(GuidelineRelease)))
    return max(releases, key=lambda r: version_key(r.version), default=None)


def changes(old: dict | None, new: dict) -> dict:
    """What changed from one snapshot to the next: items and sections added, removed or changed (by name)."""
    def items(snap):
        return {i["name"]: {**i, "category": g["category"]} for g in (snap or {}).get("supplies", []) for i in g["items"]}

    def price(item):
        return usd(item.get("typical_price")) or NO_PRICE

    def without_price(item):
        return {k: v for k, v in item.items() if k != "typical_price"}

    def secs(snap):
        return {s["heading"]: s for s in (snap or {}).get("sections", [])}

    oi, ni, os_, ns = items(old), items(new), secs(old), secs(new)
    return {
        "items_added": [n for n in ni if n not in oi],
        "items_removed": [n for n in oi if n not in ni],
        "items_changed": [n for n in ni if n in oi and without_price(ni[n]) != without_price(oi[n])],
        # a release made before prices existed counts as "no price" for every item
        "prices_changed": [f"{n} ({price(oi[n])} → {price(ni[n])})" for n in ni
                           if n in oi and price(ni[n]) != price(oi[n])],
        "sections_added": [h for h in ns if h not in os_],
        "sections_removed": [h for h in os_ if h not in ns],
        "sections_changed": [h for h in ns if h in os_ and ns[h] != os_[h]],
    }


def view(snap: dict, when=None) -> dict:
    """Snapshot -> what the HTML template and the .docx builder walk: parsed blocks and supply rows.
    The price column (and its note, dated `when`) appears only when the snapshot has prices."""
    priced = has_prices(snap)
    columns = SUPPLY_COLUMNS + ([PRICE_COLUMN] if priced else [])
    groups = [{"category": g["category"], "header": [[(c, None)] for c in columns], "priced": priced,
               "rows": [item_cells(i, priced) for i in g["items"]]} for g in snap["supplies"]]
    note = (f"Typical prices are estimates as of {us_date(when)} and may change."
            if priced and groups and when is not None else "")
    sections = []
    for s in snap["sections"]:
        mine = s["kind"] == "supplies"
        sections.append({**s, "blocks": parse_body(s["body"]), "supplies": groups if mine else None,
                         "price_note": note if mine else ""})
    if not any(s["kind"] == "supplies" for s in snap["sections"]) and groups:
        sections.append({"level": 1, "heading": "Default items", "kind": "supplies", "body": "", "blocks": [],
                         "supplies": groups, "price_note": note})
    return {"title": snap["title"], "version": snap["version"], "change_note": snap["change_note"],
            "sections": sections}


def item_cells(item: dict, priced: bool = False) -> list[list[tuple[str, str | None]]]:
    """Supply table row as inline runs: item, minimum specs, product with part number, links (, typical price)."""
    product = item["product_name"]
    if item["part_number"]:
        product = f"{product}. Part {item['part_number']}" if product else f"Part {item['part_number']}"
    links = []
    for n, url in enumerate(item["links"]):
        if n:
            links.append((", ", None))
        links.append((link_label(url), url))
    cells = [[(item["name"], None)], [(item["min_specs"], None)],
             [(product or "Any product that meets the minimum specifications", None)], links]
    if priced:
        cells.append([(usd(item.get("typical_price")) or NO_PRICE, None)])
    return cells


def version_line(version: str, final: bool, when) -> str:
    if final:
        return f"Version {version}, published {us_date(when)}"
    return f"Version {version} (DRAFT), generated on {us_date(when)}"


# ---------------------------------------------------------------- publishing

class PublishError(ValueError):
    pass


def publish(db, actor: str, version: str) -> GuidelineRelease:
    """Freeze the current draft as release `version` (must be the prepared version and higher than every release).
    Then prepares the next version (patch + 1) with an empty change note. Caller commits."""
    meta = get_meta(db)
    if version != meta.version:
        raise PublishError("The version changed since this page was opened. Check it and publish again.")
    if not VERSION_RE.match(version):
        raise PublishError("Version must look like 1.0.2.")
    if db.scalar(select(func.count()).select_from(GuidelineRelease).where(GuidelineRelease.version == version)):
        raise PublishError(f"Version {version} is already published. Set a higher version.")
    last = latest_release(db)
    if last and version_key(version) <= version_key(last.version):
        raise PublishError(f"Version must be higher than the last published version ({last.version}).")
    snap = snapshot(db)
    now = utcnow()
    release = GuidelineRelease(version=version, title=snap["title"], change_note=snap["change_note"] or None,
                               published_at=now, published_by=actor, snapshot=snap,
                               docx=render_docx(snap, final=True, when=now,
                                                author=site_settings.get(db, "guideline_author")))
    db.add(release)
    meta.version = next_version(version)
    meta.change_note = None
    db.flush()
    return release


# ---------------------------------------------------------------- .docx (python-docx)
# Mirrors IT Purchasing Guideline v1.0.1: Letter, 0.9" margins, Arial 10.5 pt, black bold headings
# (Title 22 pt, Heading 1 14 pt, Heading 2 11 pt), tables with thin black borders and 9.5 pt text,
# footer "<title>, Version x" with the page number on the right.

_TEXT_WIDTH = 9648  # twips (6.7"), as in the original
_PRICED_WIDTHS = [2000, 2850, 2430, 1268, 1100]  # default items with the price column; sums to _TEXT_WIDTH


def _fonts(style_or_run_element, name="Arial"):
    rpr = style_or_run_element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for a in list(rfonts.attrib):
        if a.endswith("Theme"):
            del rfonts.attrib[a]
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(a), name)


def _style(doc, name, size, bold=None, before=None, after=None, color=True):
    st = doc.styles[name]
    st.font.size = Pt(size)
    if bold is not None:
        st.font.bold = bold
    if color:
        st.font.color.rgb = RGBColor(0, 0, 0)
    _fonts(st.element)
    pf = st.paragraph_format
    if before is not None:
        pf.space_before = Pt(before)
    if after is not None:
        pf.space_after = Pt(after)
    ppr = st.element.pPr
    if ppr is not None and (bdr := ppr.find(qn("w:pBdr"))) is not None:
        ppr.remove(bdr)  # the default Title style has a bottom border; the original has none
    return st


def _el(tag, **attrs):
    e = OxmlElement(tag)
    for k, v in attrs.items():
        e.set(qn(k), str(v))
    return e


def _add_runs(par, runs, size=None, bold=False):
    for text, url in runs:
        if not text:
            continue
        if url is None:
            r = par.add_run(text)
            if size:
                r.font.size = Pt(size)
            if bold:
                r.bold = True
            continue
        r_id = par.part.relate_to(url, RT.HYPERLINK, is_external=True)
        link = _el("w:hyperlink", **{"r:id": r_id, "w:history": 1})
        run = _el("w:r")
        rpr = _el("w:rPr")
        rpr.append(_el("w:color", **{"w:val": "467886"}))
        if size:
            rpr.append(_el("w:sz", **{"w:val": int(size * 2)}))
        rpr.append(_el("w:u", **{"w:val": "single"}))
        run.append(rpr)
        t = _el("w:t")
        t.text = text
        t.set(qn("xml:space"), "preserve")
        run.append(t)
        link.append(run)
        par._p.append(link)


def _widths(header, rows) -> list[int]:
    n = len((header or rows[0]) if (header or rows) else [])
    if n == 0:
        return []
    def text_len(runs):
        return sum(len(t) for t, _ in runs)
    longest = [max(text_len(r[i]) for r in ([header] if header else []) + rows) for i in range(n)]
    if n == 2:  # as in the original: short pairs split evenly, otherwise a narrow label column
        if longest[1] <= 30:
            return [_TEXT_WIDTH // 2] * 2
        first = 3000 if header else 2400
        return [first, _TEXT_WIDTH - first]
    weights = [min(max(x, 14), 60) for x in longest]
    total = sum(weights)
    widths = [_TEXT_WIDTH * w // total for w in weights]
    widths[-1] += _TEXT_WIDTH - sum(widths)
    return widths


def _add_table(doc, header, rows, widths=None, right=()):
    """right: indexes of right-aligned columns (header included)."""
    all_rows = ([header] if header else []) + rows
    table = doc.add_table(rows=len(all_rows), cols=len(all_rows[0]))
    widths = widths or _widths(header, rows)
    tblpr = table._tbl.tblPr
    for old in tblpr.findall(qn("w:tblStyle")):
        tblpr.remove(old)
    for old in tblpr.findall(qn("w:tblW")) + tblpr.findall(qn("w:tblLook")):
        tblpr.remove(old)
    # Schema order inside tblPr: tblW, tblBorders, tblLayout, tblCellMar.
    tblpr.append(_el("w:tblW", **{"w:w": _TEXT_WIDTH, "w:type": "dxa"}))
    borders = _el("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        borders.append(_el(f"w:{side}", **{"w:val": "single", "w:sz": 4, "w:space": 0, "w:color": "000000"}))
    tblpr.append(borders)
    tblpr.append(_el("w:tblLayout", **{"w:type": "fixed"}))
    mar = _el("w:tblCellMar")
    for side, w in (("top", 40), ("left", 100), ("bottom", 40), ("right", 100)):
        mar.append(_el(f"w:{side}", **{"w:w": w, "w:type": "dxa"}))
    tblpr.append(mar)
    for i, w in enumerate(widths):
        table.columns[i].width = Twips(w)
    for r_index, (row, cells) in enumerate(zip(table.rows, all_rows)):
        trpr = row._tr.get_or_add_trPr()
        trpr.append(_el("w:cantSplit"))
        if header and r_index == 0:
            trpr.append(_el("w:tblHeader"))
        for c_index, (cell, runs) in enumerate(zip(row.cells, cells)):
            cell.width = Twips(widths[c_index])
            par = cell.paragraphs[0]
            par.paragraph_format.space_after = Pt(0)
            if c_index in right:
                par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            _add_runs(par, runs, size=9.5, bold=bool(header and r_index == 0))
    doc.add_paragraph().paragraph_format.space_after = Pt(0)  # Word needs text between adjacent tables
    return table


def _field(par, instr, size):
    for kind in ("begin", None, "end"):
        r = par.add_run()
        r.font.size = Pt(size)
        if kind is None:
            it = _el("w:instrText")
            it.text = f" {instr} "
            it.set(qn("xml:space"), "preserve")
            r._r.append(it)
        else:
            r._r.append(_el("w:fldChar", **{"w:fldCharType": kind}))


def render_docx(snap: dict, final: bool, when, author: str = DEFAULT_AUTHOR) -> bytes:
    """The guideline as a Word document. final=False marks it DRAFT in the title, header and footer.
    author: the document author (the guideline_author setting)."""

    v = view(snap, when)
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Twips(12240), Twips(15840)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Twips(1296))

    normal = _style(doc, "Normal", 10.5, after=6, color=False)
    normal.paragraph_format.line_spacing = 1.0
    _style(doc, "Title", 22, bold=True, after=2)
    _style(doc, "Heading 1", 14, bold=True, before=16, after=6)
    _style(doc, "Heading 2", 11, bold=True, before=12, after=4)
    _style(doc, "List Bullet", 10.5, color=False)
    for name in ("Header", "Footer"):
        _style(doc, name, 8.5, color=False)

    zoom = doc.settings.element.find(qn("w:zoom"))
    if zoom is not None and zoom.get(qn("w:percent")) is None:
        zoom.set(qn("w:percent"), "100")  # the python-docx template omits this required attribute

    cp = doc.core_properties
    cp.title = v["title"] + ("" if final else " (DRAFT)")
    cp.subject = f"Version {v['version']}"
    cp.author = cp.last_modified_by = author
    cp.version = v["version"]
    stamp = when if isinstance(when, datetime) else datetime.combine(when, datetime.min.time())
    cp.created = cp.modified = stamp.replace(tzinfo=None)
    cp.revision = 1

    mark = f"{DRAFT_MARK} — generated {us_date(when)}"
    if not final:
        hp = sec.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = hp.add_run(mark)
        r.bold = True
        r.font.color.rgb = RGBColor(0xC4, 0x2B, 0x25)
    fp = sec.footer.paragraphs[0]
    fp.paragraph_format.tab_stops.add_tab_stop(Twips(_TEXT_WIDTH), WD_TAB_ALIGNMENT.RIGHT)
    fp.add_run(f"{v['title']}, Version {v['version']}" + ("" if final else " DRAFT") + "\t").font.size = Pt(8.5)
    _field(fp, "PAGE", 8.5)

    doc.add_paragraph(v["title"] + ("" if final else " (DRAFT)"), style="Title")
    doc.add_paragraph(version_line(v["version"], final, when))
    if not final:
        p = doc.add_paragraph()
        r = p.add_run(mark)
        r.bold = True
        r.font.color.rgb = RGBColor(0xC4, 0x2B, 0x25)
    if v["change_note"]:
        p = doc.add_paragraph()
        r = p.add_run(f"Changes in this version: {v['change_note']}")
        r.font.color.rgb = RGBColor(0x59, 0x59, 0x59)

    for s in v["sections"]:
        doc.add_paragraph(s["heading"], style="Heading 1" if s["level"] == 1 else "Heading 2")
        for b in s["blocks"]:
            if b["type"] == "p":
                _add_runs(doc.add_paragraph(), b["runs"])
            elif b["type"] == "ul":
                for runs in b["items"]:
                    _add_runs(doc.add_paragraph(style="List Bullet"), runs)
            else:
                _add_table(doc, b["header"], b["rows"])
        if s["price_note"]:
            r = doc.add_paragraph().add_run(s["price_note"])
            r.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        for group in s["supplies"] or []:
            doc.add_paragraph(group["category"].upper(), style="Heading 2")
            if group["priced"]:
                _add_table(doc, group["header"], group["rows"], widths=_PRICED_WIDTHS, right=(4,))
            else:
                _add_table(doc, group["header"], group["rows"], widths=[2300, 3300, 2700, 1348])
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def today() -> date:
    return datetime.now(timezone.utc).date()
