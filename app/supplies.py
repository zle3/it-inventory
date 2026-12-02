"""Supply items: quantity-tracked stock without serial numbers (cables, docks, chargers...).

Every change to an item goes through apply_supply_changes or adjust_quantity, which write supply_history
(actor, time, old and new value). Supplies hold no personal data.
Stock is kept per barcode (SupplyUpc rows, column upc: UPC, EAN, Amazon FNSKU, part-number barcode...; upc None is the
a "No barcode" / loose row; an item may have several, each with its own label). item.quantity is the cached sum of the
rows: every count change goes through adjust_quantity / adjust_upc / add_upc, which call sync_total.
List page and CSV export both use SupplyFilter.
"""
from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit

from sqlalchemy import case, or_, select

from app.models import LEGACY_SUPPLY_CATEGORIES, SUPPLY_CATEGORIES, SupplyHistory, SupplyItem, SupplyUpc

# Fields a person edits on the item form, in display/export order.
SUPPLY_FIELDS = ["category", "name", "min_specs", "product_name", "part_number", "links", "quantity", "reorder_at",
                 "typical_price", "location", "notes", "in_guideline", "active"]
LABELS = {"category": "Category", "name": "Name", "min_specs": "Minimum specs", "product_name": "Standard product",
          "part_number": "Part number", "links": "Purchase links", "quantity": "On hand",
          "reorder_at": "Reorder at", "typical_price": "Typical price", "location": "Location", "notes": "Notes",
          "in_guideline": "In purchasing guideline", "active": "Active",
          "spares_drop": "Spares category dropped",  # history note field (migration 0009), not a form field
          "upc_quantity": "On hand (barcode)", "upc_added": "Barcode added",  # barcode history rows
          "upc_label": "Barcode label", "upc_removed": "Barcode removed"}
MAX_QUANTITY = 1_000_000
MAX_LINKS = 10
MAX_PRICE = Decimal("99999999.99")  # Numeric(10, 2)
CENT = Decimal("0.01")


class PriceError(ValueError):
    pass


def parse_price(raw) -> Decimal | None:
    """Typical price in USD from a form: "$1,234.50", "1234.5", "12" -> Decimal with cents; blank -> None.
    Raises PriceError (with a message for people) on negatives, garbage or too many decimals/digits."""
    text = (raw or "").strip().replace(" ", "")
    if text.startswith("$"):
        text = text[1:]
    if text == "":
        if (raw or "").strip():
            raise PriceError("Typical price: enter an amount in US dollars, e.g. 24.99.")
        return None
    if text.startswith("-"):
        raise PriceError("Typical price: cannot be negative.")
    if "," in text:
        whole, _, frac = text.partition(".")
        groups = whole.split(",")
        if not (1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])):
            raise PriceError("Typical price: enter an amount in US dollars, e.g. 1,234.50.")
        text = "".join(groups) + ("." + frac if "." in text else "")
    try:
        if not all(c.isdigit() or c == "." for c in text) or text.count(".") > 1 or text == ".":
            raise InvalidOperation
        value = Decimal(text)
    except InvalidOperation:
        raise PriceError("Typical price: enter an amount in US dollars, e.g. 24.99 or $1,234.50.") from None
    if value != value.quantize(CENT):
        raise PriceError("Typical price: at most 2 decimal places (cents).")
    if value > MAX_PRICE:
        raise PriceError(f"Typical price: at most ${MAX_PRICE:,}.")
    return value.quantize(CENT)


def usd(value) -> str:
    """"$1,234.50" for a price; "" when unset."""
    if value is None or value == "":
        return ""
    return f"${Decimal(value).quantize(CENT):,}"


def stock_value(items) -> tuple[Decimal | None, int]:
    """Sum of on hand x typical price over priced items only, and how many items had a price.
    (None, 0) when no item has a price."""
    priced = [i for i in items if i.typical_price is not None]
    if not priced:
        return None, 0
    return sum((Decimal(i.typical_price) * (i.quantity or 0) for i in priced), Decimal("0")).quantize(CENT), len(priced)


def _text(v):
    if v is None or v == "" or v == []:
        return None
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list):
        return "\n".join(str(x) for x in v)
    if isinstance(v, Decimal):
        return str(v.quantize(CENT))
    return str(v)


def apply_supply_changes(db, item: SupplyItem, changes: dict, actor: str) -> list[str]:
    """Set fields on item and log each real change. Returns the changed field names."""
    changed = []
    for field, new in changes.items():
        old = getattr(item, field)
        if _text(old) == _text(new):
            continue
        setattr(item, field, new)
        if item.id is not None:  # new items get one "created" row instead
            db.add(SupplyHistory(item_id=item.id, actor=actor, field=field, old_value=_text(old),
                                 new_value=_text(new)))
        changed.append(field)
    return changed


UPC_MIN, UPC_MAX = 4, 40  # barcode length (supply_upcs.upc is String(40), migration 0014)
UPC_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-./")
MAX_UPC_LABEL = 120
NO_UPC = "No barcode"


class UpcError(ValueError):
    pass


def parse_upc(raw) -> str | None:
    """A scanned or typed barcode (UPC, EAN, Amazon FNSKU, part number): whitespace removed, upper-cased,
    letters A-Z, digits and - . / only, 4 to 40 long. Blank -> None. Raises UpcError (message for people) otherwise."""
    text = "".join((raw or "").split()).upper()
    if text == "":
        return None
    if not text.isascii() or not set(text) <= UPC_CHARS or not UPC_MIN <= len(text) <= UPC_MAX:
        raise UpcError(f"Barcode: letters, digits and - . / only, {UPC_MIN} to {UPC_MAX} characters.")
    return text


def upc_name(row: SupplyUpc) -> str:
    """Row name for history notes: "Barcode X" (plus its label, if any), or "No barcode" plus the label of a labelled loose row."""
    if row.upc:
        return f"Barcode {row.upc} ({row.label})" if row.label else f"Barcode {row.upc}"
    return f"{NO_UPC} ({row.label})" if row.label else NO_UPC


def _note(*parts) -> str:
    """History note: the non-empty parts joined with "; ", at most 200 characters."""
    return "; ".join(p.strip() for p in parts if p and p.strip())[:200]


def sync_total(item: SupplyItem) -> int:
    """Set the cached item.quantity to the sum of its UPC rows."""
    item.quantity = sum(r.quantity or 0 for r in item.upcs)
    return item.quantity


def loose_rows(item: SupplyItem) -> list[SupplyUpc]:
    """The item's rows without a barcode, oldest (lowest id) first."""
    return [r for r in item.upc_rows if r.upc is None]


def no_upc_row(db, item: SupplyItem) -> SupplyUpc:
    """The item's first loose ("No barcode") row (lowest id), created if missing. It takes item-level increases.
    An item with no rows at all (made before UPCs, or in code) gets one holding its current quantity, as migration
    0013 does."""
    loose = loose_rows(item)
    if loose:
        return loose[0]
    row = SupplyUpc(upc=None, quantity=0 if item.upcs else max(0, item.quantity or 0))
    item.upcs.append(row)
    db.add(row)
    return row


def find_upc(db, upc: str) -> SupplyUpc | None:
    return db.scalar(select(SupplyUpc).where(SupplyUpc.upc == upc))


def add_upc(db, item: SupplyItem, upc: str | None, actor: str, label: str | None = None, quantity: int = 0,
            log: bool = True) -> SupplyUpc:
    """Attach a row to item: a barcode row, or (upc None) a loose "No barcode" row. Raises UpcError if the barcode
    is on another item or this item already has it, or if a further loose row has no label (labels tell loose rows
    apart). Logs "Barcode added" with the label and starting count (log=False for a brand-new item, which gets one
    "created" row)."""
    label = (label or "").strip()[:MAX_UPC_LABEL] or None
    if upc is None:
        if label is None and (any(r.upc is None for r in item.upcs) or (not item.upcs and (item.quantity or 0))):
            raise UpcError("A further No barcode row needs a label.")
    else:
        other = find_upc(db, upc)
        if other is not None:
            raise UpcError(f"Barcode {upc} is already on " + ("this item." if other.item_id == item.id else "another item."))
    quantity = max(0, min(MAX_QUANTITY, quantity or 0))
    if not item.upcs and (item.quantity or 0):
        no_upc_row(db, item)  # stock counted before the item had rows stays counted
    row = SupplyUpc(upc=upc, label=label, quantity=quantity)
    item.upcs.append(row)
    db.add(row)
    sync_total(item)
    if log and item.id is not None:
        db.add(SupplyHistory(item_id=item.id, actor=actor, field="upc_added", new_value=upc or NO_UPC,
                             note=_note(f"label {label}" if label else "", f"on hand {quantity}" if quantity else "")
                             or None))
    return row


def adjust_upc(db, row: SupplyUpc, actor: str, delta: int | None = None, set_to: int | None = None,
               note: str | None = None) -> bool:
    """Add delta to one UPC row's count (or set it), never below 0 or above MAX_QUANTITY, and update the item total.
    Logs "On hand (UPC)" with the row's old and new count and the UPC in the note. Returns True if it changed."""
    item = row.item
    old = row.quantity or 0
    new = set_to if set_to is not None else old + (delta or 0)
    new = max(0, min(MAX_QUANTITY, new))
    if new == old:
        return False
    row.quantity = new
    sync_total(item)
    db.add(SupplyHistory(item_id=item.id, actor=actor, field="upc_quantity", old_value=str(old), new_value=str(new),
                         note=_note(upc_name(row), note)))
    return True


def set_upc_label(db, row: SupplyUpc, label, actor: str) -> bool:
    label = (label or "").strip()[:MAX_UPC_LABEL] or None
    if label == row.label:
        return False
    db.add(SupplyHistory(item_id=row.item_id, actor=actor, field="upc_label", old_value=row.label, new_value=label,
                         note=upc_name(row)))
    row.label = label
    return True


def remove_upc(db, row: SupplyUpc, actor: str) -> None:
    """Delete a barcode or loose row. Only an empty row (quantity 0) can go; raises UpcError otherwise."""
    if row.quantity:
        raise UpcError("Only a row with 0 on hand can be removed.")
    item = row.item
    db.add(SupplyHistory(item_id=item.id, actor=actor, field="upc_removed", old_value=row.upc or NO_UPC,
                         note=f"label {row.label}" if row.label else None))
    item.upcs.remove(row)
    db.delete(row)
    sync_total(item)


def adjust_quantity(db, item: SupplyItem, actor: str, delta: int | None = None, set_to: int | None = None,
                    note: str | None = None) -> bool:
    """Add delta to the item total (or set it). Never below 0 or above MAX_QUANTITY. Returns True if it changed.

    Item-level increases (list +/-, bulk, item page) land on the first loose row (lowest id, created if missing).
    A decrease takes from the loose rows oldest first, then from the barcode rows in the order they were added;
    every row other than the first loose row is named in the history note."""
    no_upc = no_upc_row(db, item)
    old = sync_total(item)
    new = set_to if set_to is not None else old + (delta or 0)
    new = max(0, min(MAX_QUANTITY, new))
    if new == old:
        return False
    change = new - old
    drawn = []
    if change > 0:
        no_upc.quantity += change
    else:
        need = -change
        for r in item.upc_rows:  # loose rows first (no_upc is the first of them), then barcode rows
            take = min(need, r.quantity or 0)
            if take:
                r.quantity -= take
                need -= take
                if r is not no_upc:
                    drawn.append(f"{upc_name(r)} -{take}")
            if not need:
                break
    sync_total(item)
    db.add(SupplyHistory(item_id=item.id, actor=actor, field="quantity", old_value=str(old), new_value=str(new),
                         note=_note(note, "from " + ", ".join(drawn) if drawn else "") or None))
    return True


def category_rank():
    """SQL expression ordering items by SUPPLY_CATEGORIES (unknown categories last)."""
    return case({c: i for i, c in enumerate(SUPPLY_CATEGORIES)}, value=SupplyItem.category, else_=len(SUPPLY_CATEGORIES))


def ordered(stmt):
    return stmt.order_by(category_rank(), SupplyItem.category, SupplyItem.position, SupplyItem.name, SupplyItem.id)


def link_label(url: str) -> str:
    """Short text for a purchase link: "CDW 7959225" for a CDW product page, otherwise the host name."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    last = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if host.endswith("cdw.com") and last.isdigit():
        return f"CDW {last}"
    return host or url


def safe_links(links) -> list[str]:
    """Only http(s) links are kept (a link is shown to people and never fetched by the app)."""
    return [u for u in (links or []) if isinstance(u, str) and u.lower().startswith(("https://", "http://"))]


@dataclass
class SupplyFilter:
    q: str = ""
    category: str = ""
    low: str = ""        # "1": only low-stock items
    guideline: str = ""  # "yes" / "no"
    status: str = ""     # "" = active only, "inactive", "all"

    @classmethod
    def from_params(cls, params) -> "SupplyFilter":
        return cls(**{f.name: (params.get(f.name) or "").strip()[:200] for f in fields(cls)})

    def as_params(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name)}

    def query_string(self) -> str:
        return urlencode(self.as_params())

    def query(self):
        s = select(SupplyItem)
        if self.status == "inactive":
            s = s.where(SupplyItem.active.is_(False))
        elif self.status != "all":
            s = s.where(SupplyItem.active.is_(True))
        if self.category:
            s = s.where(SupplyItem.category == self.category)
        if self.low:
            s = s.where(SupplyItem.reorder_at.is_not(None), SupplyItem.quantity <= SupplyItem.reorder_at)
        if self.guideline == "yes":
            s = s.where(SupplyItem.in_guideline.is_(True))
        elif self.guideline == "no":
            s = s.where(SupplyItem.in_guideline.is_(False))
        if self.q:
            like = f"%{self.q}%"
            s = s.where(or_(SupplyItem.name.ilike(like), SupplyItem.min_specs.ilike(like),
                            SupplyItem.product_name.ilike(like), SupplyItem.part_number.ilike(like),
                            SupplyItem.location.ilike(like), SupplyItem.notes.ilike(like)))
        return ordered(s)


def category_options(db) -> list[str]:
    """Categories for the filter drop-down: the current ones, plus a legacy one ("Spares") only while some item
    still has it. New items never get a legacy category (the form offers SUPPLY_CATEGORIES only)."""
    present = set(db.scalars(select(SupplyItem.category)
                             .where(SupplyItem.category.in_(LEGACY_SUPPLY_CATEGORIES)).distinct()))
    return SUPPLY_CATEGORIES + [c for c in LEGACY_SUPPLY_CATEGORIES if c in present]


def group_by_category(items) -> list[tuple[str, list[SupplyItem]]]:
    """[(category, items)] in SUPPLY_CATEGORIES order; items keep their order."""
    groups: dict[str, list] = {}
    for it in items:
        groups.setdefault(it.category, []).append(it)
    rank = {c: i for i, c in enumerate(SUPPLY_CATEGORIES)}
    return sorted(groups.items(), key=lambda kv: (rank.get(kv[0], len(rank)), kv[0]))
