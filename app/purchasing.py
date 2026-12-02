"""Purchasing list: validation, vendor from link, paste parser, audited changes, copy payload.

Every change to a PurchaseItem goes through apply_purchase_changes, which writes purchase_history (actor, time,
old and new value). Purchasing holds no personal data. The app never fetches the links.
"""
import re
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode, urlsplit

from sqlalchemy import or_, select

from app.models import PurchaseHistory, PurchaseItem

MAX_NAME, MAX_PURPOSE, MAX_LINK, MAX_VENDOR = 200, 500, 2000, 120
MAX_QUANTITY = 1_000_000
MAX_PASTE_LINES = 500
MAX_PASTE_CHARS = 200_000
HEADER = ["Item", "Quantity", "Purpose", "Link"]
LABELS = {"name": "Item", "quantity": "Quantity", "purpose": "Purpose", "link": "Link", "vendor": "Vendor",
          "notes": "Notes", "last_ordered_at": "Last ordered", "archived": "Archived"}
# Host (without "www.") -> display name. Anything else shows the bare host.
VENDOR_NAMES = {"amazon.com": "Amazon", "uline.com": "Uline"}


def utcnow():
    return datetime.now(timezone.utc)


def _text(v):
    return None if v is None or v == "" else str(v)


def apply_purchase_changes(db, item: PurchaseItem, changes: dict, actor: str, note: str | None = None) -> list[str]:
    """Set fields on item and log each real change. Returns the changed field names."""
    changed = []
    for field, new in changes.items():
        old = getattr(item, field)
        if _text(old) == _text(new):
            continue
        setattr(item, field, new)
        if item.id is not None:  # new items get one "created" row instead
            db.add(PurchaseHistory(item_id=item.id, actor=actor, field=field, old_value=_text(old),
                                   new_value=_text(new), note=note))
        changed.append(field)
    return changed


def mark_ordered(db, items, actor: str, when: datetime | None = None) -> int:
    when = when or utcnow()
    return sum(bool(apply_purchase_changes(db, it, {"last_ordered_at": when}, actor, note="Marked ordered"))
               for it in items)


# ---- validation -------------------------------------------------------------------------------------------------

def clean_link(raw) -> tuple[str | None, str | None]:
    """(link, error). Blank is fine (None). Only http/https with a host, no spaces or control characters."""
    link = (raw or "").strip()
    if not link:
        return None, None
    if len(link) > MAX_LINK:
        return None, f"Link: at most {MAX_LINK} characters."
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in link):
        return None, "Link: no spaces or control characters."
    try:
        parts = urlsplit(link)
        host = parts.hostname
    except ValueError:
        return None, "Link: not a valid web address."
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None, "Link: must be a web address starting with https or http."
    return link, None


def vendor_from_link(link: str | None) -> str | None:
    if not link:
        return None
    try:
        host = (urlsplit(link).hostname or "").lower()
    except ValueError:
        return None
    host = host.removeprefix("www.")
    if not host:
        return None
    for domain, name in VENDOR_NAMES.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host[:MAX_VENDOR]


def parse_quantity(raw, default: int | None = 1) -> tuple[int | None, str | None]:
    s = (str(raw) if raw is not None else "").strip()
    if s == "":
        return default, None
    if not s.isascii() or not s.isdigit():
        return None, "Quantity: must be a whole number of 1 or more."
    n = int(s)
    if not 1 <= n <= MAX_QUANTITY:
        return None, f"Quantity: must be between 1 and {MAX_QUANTITY}."
    return n, None


def validate_item(name, quantity, purpose, link, vendor=None, notes=None) -> tuple[dict, list[str]]:
    """Clean form or paste values. Returns (values, errors). A blank vendor is derived from the link."""
    errors = []
    name = (name or "").strip()
    if not name:
        errors.append("Item is required.")
    elif len(name) > MAX_NAME:
        errors.append(f"Item: at most {MAX_NAME} characters.")
    qty, err = parse_quantity(quantity)
    if err:
        errors.append(err)
    purpose = (purpose or "").strip()
    if len(purpose) > MAX_PURPOSE:
        errors.append(f"Purpose: at most {MAX_PURPOSE} characters.")
    clean, err = clean_link(link)
    if err:
        errors.append(err)
    vendor = (vendor or "").strip()
    if len(vendor) > MAX_VENDOR:
        errors.append(f"Vendor: at most {MAX_VENDOR} characters.")
    values = {"name": name, "quantity": qty if qty is not None else 1, "purpose": purpose or None, "link": clean,
              "vendor": vendor or vendor_from_link(clean), "notes": (notes or "").strip() or None}
    return values, errors


# ---- paste parser -----------------------------------------------------------------------------------------------

@dataclass
class ParsedRow:
    line: int
    raw: str
    values: dict
    errors: list[str]
    status: str = ""  # filled by classify(): "new", "duplicate", "invalid"
    match_id: int | None = None
    match_note: str = ""


def _cells(line: str) -> list[str]:
    parts = line.split("\t") if "\t" in line else re.split(r"\s{2,}", line.strip())
    out = []
    for p in parts:
        p = p.strip()
        if len(p) >= 2 and p[0] == p[-1] == '"':  # spreadsheet copy quotes cells that hold commas
            p = p[1:-1].replace('""', '"').strip()
        out.append(p)
    return out


def _is_header(cells: list[str]) -> bool:
    low = [c.lower() for c in cells]
    return len(low) >= 2 and low[0] in ("item", "name") and low[1] in ("quantity", "qty")


def parse_paste(text: str) -> list[ParsedRow]:
    """Item | Quantity | Purpose | Link, tab-separated; a line without tabs splits on runs of 2+ spaces.
    Blank lines skipped; a first row of column names is skipped. Bad rows get errors, they are not dropped."""
    rows: list[ParsedRow] = []
    first = True
    for n, line in enumerate((text or "")[:MAX_PASTE_CHARS].splitlines(), start=1):
        if not line.strip():
            continue
        cells = _cells(line)
        if first:
            first = False
            if _is_header(cells):
                continue
        if len(rows) >= MAX_PASTE_LINES:
            rows.append(ParsedRow(n, line, {"name": ""}, [f"Too many rows: at most {MAX_PASTE_LINES} per paste."]))
            break
        errors = []
        if len(cells) > 4:
            errors.append("Too many columns: expected Item, Quantity, Purpose, Link.")
        cells = (cells + [""] * 4)[:4]
        values, verrors = validate_item(cells[0], cells[1], cells[2], cells[3])
        rows.append(ParsedRow(n, line, values, errors + verrors))
    return rows


def _norm_link(link: str | None) -> str | None:
    return link.strip().rstrip("/").lower() if link else None


def classify(db, rows: list[ParsedRow]) -> list[ParsedRow]:
    """Mark each row new / duplicate / invalid. Duplicate = same link, or same name when the row has no link
    (also against rows earlier in the same paste). A duplicate keeps match_id of the existing item (or None
    when it repeats an earlier line of the paste)."""
    existing = list(db.scalars(select(PurchaseItem).order_by(PurchaseItem.id)))
    by_link, by_name = {}, {}
    for it in existing:
        if it.link:
            by_link.setdefault(_norm_link(it.link), it)
        by_name.setdefault(it.name.lower(), it)
    seen_link, seen_name = set(), set()
    for r in rows:
        if r.errors:
            r.status = "invalid"
            continue
        v = r.values
        link, name = _norm_link(v["link"]), v["name"].lower()
        hit = by_link.get(link) if link else by_name.get(name)
        if hit is not None:
            r.status, r.match_id = "duplicate", hit.id
            r.match_note = "archived item" if hit.archived else "already on the list"
        elif (link and link in seen_link) or (not link and name in seen_name):
            r.status, r.match_note = "duplicate", "repeated earlier in this paste"
        else:
            r.status = "new"
        if link:
            seen_link.add(link)
        else:
            seen_name.add(name)
    return rows


def import_rows(db, rows: list[ParsedRow], actor: str, update_duplicates: bool = False) -> dict:
    """Add the new rows; optionally set quantity and purpose on existing duplicates. Does not commit."""
    added = updated = 0
    for r in rows:
        v = r.values
        if r.status == "new":
            item = PurchaseItem(**v, archived=False)
            db.add(item)
            db.flush()
            db.add(PurchaseHistory(item_id=item.id, actor=actor, field="created", new_value=item.name,
                                   note="Imported from paste"))
            added += 1
        elif r.status == "duplicate" and update_duplicates and r.match_id is not None:
            item = db.get(PurchaseItem, r.match_id)
            changes = {"quantity": v["quantity"]}
            if v["purpose"]:
                changes["purpose"] = v["purpose"]
            if apply_purchase_changes(db, item, changes, actor, note="Updated from paste"):
                updated += 1
    return {"added": added, "updated": updated,
            "skipped": sum(r.status != "new" for r in rows) - updated}


# ---- list filter and copy payload -------------------------------------------------------------------------------

@dataclass
class PurchaseFilter:
    q: str = ""
    show: str = ""  # "" = active only, "archived", "all"

    @classmethod
    def from_params(cls, params) -> "PurchaseFilter":
        return cls(**{f.name: (params.get(f.name) or "").strip()[:200] for f in fields(cls)})

    def query_string(self) -> str:
        return urlencode({f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name)})

    def query(self):
        s = select(PurchaseItem)
        if self.show == "archived":
            s = s.where(PurchaseItem.archived.is_(True))
        elif self.show != "all":
            s = s.where(PurchaseItem.archived.is_(False))
        if self.q:
            like = f"%{self.q}%"
            s = s.where(or_(PurchaseItem.name.ilike(like), PurchaseItem.purpose.ilike(like),
                            PurchaseItem.vendor.ilike(like), PurchaseItem.link.ilike(like),
                            PurchaseItem.notes.ilike(like)))
        return s.order_by(PurchaseItem.name, PurchaseItem.id)


def _tsv_cell(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def copy_text(items) -> str:
    """Tab-separated text with header: Item, Quantity, Purpose, Link."""
    lines = ["\t".join(HEADER)]
    for it in items:
        lines.append("\t".join(_tsv_cell(x) for x in (it.name, it.quantity, it.purpose, it.link)))
    return "\n".join(lines)


def copy_html(items) -> str:
    """Simple bordered table (pastes as a table into Outlook and Gmail). Everything is escaped."""
    cell = ' style="border:1px solid #888;padding:4px 8px;text-align:left"'
    head = "".join(f"<th{cell}>{h}</th>" for h in HEADER)
    body = ""
    for it in items:
        link = escape(it.link or "")
        link_html = f'<a href="{link}">{link}</a>' if link else ""
        vals = [escape(it.name), str(int(it.quantity)), escape(it.purpose or ""), link_html]
        body += "<tr>" + "".join(f"<td{cell}>{v}</td>" for v in vals) + "</tr>"
    return f'<table style="border-collapse:collapse;border:1px solid #888"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
