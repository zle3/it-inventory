"""Data model. Shared by every part of the app; change only through the merge queue.

Privacy rule: everything that identifies a person is stored encrypted (Person.*_enc) via app.crypto.
History rows for assignments store the person id only, never a name.
"""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String,
                        Text, case, event, func, select)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db import Base
from app.lifecycle import DeviceStatus, IllegalTransition, LookupState, ReviewState

CATEGORIES = ["Desktop", "Laptop", "Monitor", "Dock", "Phone", "Tablet", "Peripheral", "Network", "Other"]
# "Workstation" was split into Desktop and Laptop (migration 0007). It is no longer offered in forms, but it stays
# valid: it means "a computer, form factor not known yet" (rows 0007 could not classify, scanned devices before
# their lookup, CSV rows with category "Workstation" and an unrecognized model). See app/categories.py.
UNCLASSIFIED_COMPUTER = "Workstation"
LEGACY_CATEGORIES = [UNCLASSIFIED_COMPUTER]
# Statuses in rough lifecycle order. Devices added by hand default to DEFAULT_STATUS.
# The states and allowed transitions live in app/lifecycle.py (DeviceStatus, STATUS_TRANSITIONS).
STATUSES = [s.value for s in DeviceStatus]
DEFAULT_STATUS = DeviceStatus.IN_STOCK.value
DISPOSITIONS = ["", "Keep", "E-Waste"]

# Device fields a person may edit and a Lenovo lookup may fill, in display/export order.
DEVICE_FIELDS = [
    "internal_number", "category", "manufacturer", "model", "serial", "asset_tag", "status", "location", "disposition",
    "release_year", "ship_to", "cpu", "memory", "storage", "os",
    "warranty_start", "warranty_end", "purchase_date", "po_number", "vendor", "purchase_cost", "comment", "notes",
]


def utcnow():
    return datetime.now(timezone.utc)


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(40), default=UNCLASSIFIED_COMPUTER)
    manufacturer: Mapped[str | None] = mapped_column(String(80))
    model: Mapped[str | None] = mapped_column(String(200))
    # Internal device number until asset tags exist: the stack # for the first devices, then the next free number
    # in creation/import order (assigned in assign_internal_numbers below). Editable, unique.
    internal_number: Mapped[int | None] = mapped_column(Integer, unique=True)
    serial: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    asset_tag: Mapped[str | None] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(40), default="In stock")
    location: Mapped[str | None] = mapped_column(String(120))
    disposition: Mapped[str] = mapped_column(String(20), default="")
    release_year: Mapped[int | None] = mapped_column(Integer)
    ship_to: Mapped[str | None] = mapped_column(String(10))
    cpu: Mapped[str | None] = mapped_column(String(200))
    memory: Mapped[str | None] = mapped_column(String(120))
    storage: Mapped[str | None] = mapped_column(String(120))
    os: Mapped[str | None] = mapped_column(String(120))
    warranty_start: Mapped[date | None] = mapped_column(Date)
    warranty_end: Mapped[date | None] = mapped_column(Date)
    purchase_date: Mapped[date | None] = mapped_column(Date)
    po_number: Mapped[str | None] = mapped_column(String(80))
    vendor: Mapped[str | None] = mapped_column(String(120))
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    comment: Mapped[str | None] = mapped_column(String(500))  # short, shown in the device list
    notes: Mapped[str | None] = mapped_column(Text)           # longer, shown on the device page only
    assigned_person_id: Mapped[int | None] = mapped_column(ForeignKey("people.id"))
    # Fields a person set by hand; a later Lenovo lookup never overwrites them.
    manual_fields: Mapped[list] = mapped_column(JSON, default=list)
    lookup_source: Mapped[str | None] = mapped_column(String(40))  # e.g. "lenovo"
    looked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lookup_error: Mapped[str | None] = mapped_column(Text)
    # Vendor's own product path from the last lookup; builds the direct link to the vendor support page.
    vendor_product_id: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    assigned_person: Mapped["Person | None"] = relationship()
    history: Mapped[list["DeviceHistory"]] = relationship(back_populates="device", order_by="DeviceHistory.id")

    @hybrid_property
    def lookup_state(self) -> LookupState:
        """Lenovo lookup outcome (app.lifecycle.LookupState), derived from looked_up_at and lookup_error."""
        if self.lookup_error is not None:
            return LookupState.FAILED
        return LookupState.NOT_RUN if self.looked_up_at is None else LookupState.OK

    @lookup_state.inplace.expression
    @classmethod
    def _lookup_state_expression(cls):
        return case((cls.lookup_error.is_not(None), LookupState.FAILED.value),
                    (cls.looked_up_at.is_(None), LookupState.NOT_RUN.value), else_=LookupState.OK.value)


class Person(Base):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(primary_key=True)
    name_enc: Mapped[bytes] = mapped_column(LargeBinary)
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    employee_id_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    department_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DeviceHistory(Base):
    __tablename__ = "device_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(80))  # "admin", "lenovo-lookup", "import"
    field: Mapped[str] = mapped_column(String(40))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)

    device: Mapped[Device] = relationship(back_populates="history")


class SavedView(Base):
    """A named device-list filter (DeviceFilter params plus sort, as a query string). One may be the default:
    opening /devices with no filter shows it."""
    __tablename__ = "saved_views"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    query: Mapped[str] = mapped_column(Text, default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DeviceReview(Base):
    """One pass through the hardware review checklist (app/checklist.py) for a device.

    results maps a checklist item key to {"r": "pass" | "fail" | "na", "note": str, "done": [step indexes]};
    a missing key means not tested yet. "done" lists the Lenovo troubleshooting steps already performed.
    """
    __tablename__ = "device_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    reviewer: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    results: Mapped[dict] = mapped_column(JSON, default=dict)
    diag_result_code: Mapped[str | None] = mapped_column(String(80))   # Lenovo Diagnostics Result Code
    diag_final_code: Mapped[str | None] = mapped_column(String(80))
    bios_version: Mapped[str | None] = mapped_column(String(80))
    battery_health: Mapped[str | None] = mapped_column(String(40))      # e.g. "86%" of design capacity
    lenovo_case: Mapped[str | None] = mapped_column(String(80))         # Lenovo support case / service order number
    notes: Mapped[str | None] = mapped_column(Text)

    device: Mapped[Device] = relationship()

    @hybrid_property
    def state(self) -> ReviewState:
        return ReviewState.IN_PROGRESS if self.completed_at is None else ReviewState.COMPLETED

    @state.inplace.expression
    @classmethod
    def _state_expression(cls):
        return case((cls.completed_at.is_(None), ReviewState.IN_PROGRESS.value), else_=ReviewState.COMPLETED.value)

    def check_editable(self) -> None:
        if self.state is ReviewState.COMPLETED:
            raise IllegalTransition("This review is completed and can no longer be changed. Start a new review.")

    def complete(self, when: datetime) -> None:
        """in progress -> completed. A completed review is final."""
        self.check_editable()
        self.completed_at = when


class AdminAccount(Base):
    """The single admin login. The data key that encrypts Person fields is stored wrapped
    (encrypted) with a key derived from the admin password, so it exists unwrapped only in
    memory after a login."""
    __tablename__ = "admin_account"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[bytes] = mapped_column(LargeBinary)
    password_salt: Mapped[bytes] = mapped_column(LargeBinary)
    key_salt: Mapped[bytes] = mapped_column(LargeBinary)
    wrapped_data_key: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


@event.listens_for(Session, "before_flush")
def assign_internal_numbers(session, flush_context, instances):
    """Give each new device without an internal number the next free one, in the order devices were added."""
    new = [o for o in session.new if isinstance(o, Device) and o.internal_number is None]
    if not new:
        return
    taken = [o.internal_number for o in session.new if isinstance(o, Device) and o.internal_number is not None]
    with session.no_autoflush:
        top = max([session.scalar(select(func.max(Device.internal_number))) or 0] + taken)
    for i, d in enumerate(new, 1):
        d.internal_number = top + i


# ---------------------------------------------------------------- supplies (quantity-tracked, no serial numbers)

# Supply categories in display order (the sections of the IT purchasing list). Migration 0008 seeds items in them.
SUPPLY_CATEGORIES = ["Monitors", "Docks", "Laptop accessories", "Cables", "Keyboard and mouse", "Audio and video",
                     "Power", "Networking", "Desktop support tools", "Supplies"]
# "Spares" was dropped (migration 0009): spare stock is the main item's "Reorder at", spare computers are devices.
# Not offered for new items; leftover inactive Spares items still show, edit and filter while some exist.
LEGACY_SUPPLY_CATEGORIES = ["Spares"]


class SupplyItem(Base):
    """A stock item counted by quantity (cables, docks, chargers...). No serial numbers, no people.

    Low stock: reorder_at is set and quantity <= reorder_at. in_guideline: listed in the purchasing guideline's
    default items. links: purchase page URLs (list of strings), shown as links only; the app never fetches them.
    Every change goes through app.supplies.apply_supply_changes, which writes supply_history."""
    __tablename__ = "supply_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(60), default=SUPPLY_CATEGORIES[0])
    position: Mapped[int] = mapped_column(Integer, default=0)  # order inside the category
    name: Mapped[str] = mapped_column(String(200))
    min_specs: Mapped[str | None] = mapped_column(Text)
    product_name: Mapped[str | None] = mapped_column(String(200))  # standard / recommended product
    part_number: Mapped[str | None] = mapped_column(String(80))
    links: Mapped[list] = mapped_column(JSON, default=list)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    reorder_at: Mapped[int | None] = mapped_column(Integer)
    typical_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))  # USD per unit; not in the guideline
    location: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    in_guideline: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # Stock per UPC (migration 0013). quantity above is the cached total of these rows, kept in sync by app.supplies.
    upcs: Mapped[list["SupplyUpc"]] = relationship(back_populates="item", cascade="all, delete-orphan",
                                                   order_by="SupplyUpc.id")

    @property
    def low_stock(self) -> bool:
        return self.reorder_at is not None and (self.quantity or 0) <= self.reorder_at

    @property
    def upc_rows(self) -> list["SupplyUpc"]:
        """The loose (no barcode) rows first, then barcode rows, each in the order they were added."""
        return sorted(self.upcs, key=lambda r: (r.upc is not None, r.id is None, r.id or 0))  # unsaved rows last


class SupplyUpc(Base):
    """Stock of one supply item under one barcode (column upc: UPC, EAN, Amazon FNSKU, part number; upper-case
    A-Z 0-9 - . /, see app.supplies.parse_upc). upc NULL: a "No barcode" (loose) row for unlabelled stock;
    an item may have several, each with its own label (0015). The first (lowest id) takes item-level increases. A barcode belongs to one item only. The item's quantity is the sum of its rows.
    Every change goes through app.supplies, which writes supply_history naming the barcode."""
    __tablename__ = "supply_upcs"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_supply_upcs_quantity"),
    )  # several upc NULL ("loose") rows per item allowed since 0015

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("supply_items.id"), index=True)
    upc: Mapped[str | None] = mapped_column(String(40), unique=True)  # any barcode: UPC, EAN, FNSKU... (0014)
    label: Mapped[str | None] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    item: Mapped[SupplyItem] = relationship(back_populates="upcs")


class SupplyHistory(Base):
    """One change to a supply item: quantity adjustments (old/new count, optional note) and field edits."""
    __tablename__ = "supply_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("supply_items.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(80))
    field: Mapped[str] = mapped_column(String(40))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(200))


class GuidelineSection(Base):
    """One section of the IT Purchasing Guideline (app/guideline.py renders HTML and .docx).

    body: plain text. Blank lines separate blocks; "- " lines are bullets; "|" lines are a table (a "|---|" line
    after the first row makes it a header row); [text](https:// address) is a link.
    kind "supplies": the default supply items (in_guideline) are listed under this section's text."""
    __tablename__ = "guideline_sections"

    id: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1 = Heading 1, 2 = Heading 2
    heading: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="text")
    body: Mapped[str] = mapped_column(Text, default="")


class GuidelineMeta(Base):
    """The guideline's title, version and change note (one row)."""
    __tablename__ = "guideline_meta"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    version: Mapped[str] = mapped_column(String(20))
    change_note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GuidelineRelease(Base):
    """A published (final) guideline version. Immutable: the app has no route that edits or deletes one.

    snapshot: everything the document showed when published (app.guideline.snapshot), so it renders the same
    later however items change. docx: the Word file generated at publish time, served as stored."""
    __tablename__ = "guideline_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(20), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    change_note: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_by: Mapped[str] = mapped_column(String(80))
    snapshot: Mapped[dict] = mapped_column(JSON)
    docx: Mapped[bytes] = mapped_column(LargeBinary)


class AppSetting(Base):
    """One per-site setting (app/site_settings.py lists the keys, defaults and validation)."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(500))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PurchaseItem(Base):
    """One line of the purchasing list (what to order, how many, why, where). Pasted into purchase emails.

    link: http/https only (validated in app.purchasing). vendor: derived from the link host, editable.
    quantity: the usual reorder quantity. last_ordered_at: set by "Mark ordered". archived: hidden, never deleted.
    Every change goes through app.purchasing.apply_purchase_changes, which writes purchase_history."""
    __tablename__ = "purchase_items"
    __table_args__ = (CheckConstraint("quantity >= 1", name="ck_purchase_items_quantity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    purpose: Mapped[str | None] = mapped_column(String(500))
    link: Mapped[str | None] = mapped_column(String(2000))
    vendor: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    last_ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PurchaseHistory(Base):
    """One change to a purchase item (who, when, field, old and new value)."""
    __tablename__ = "purchase_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("purchase_items.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(80))
    field: Mapped[str] = mapped_column(String(40))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(200))


class Ticket(Base):
    """Tickets module: one row per ticket number in the ticketing system's export, plus the admin's notes.

    Every text field can name people (contacts, owners), so all of them are stored encrypted with app.crypto, like
    Person fields; only the ticket number and the first-import time are plaintext. Imports insert new numbers and
    delete missing ones; they never change an existing row (app.tickets.sync).
    """
    __tablename__ = "tickets"

    number: Mapped[str] = mapped_column(String(64), primary_key=True)
    summary_enc: Mapped[bytes | None] = mapped_column(LargeBinary)  # from the export at first import, then editable
    topic_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    blocker_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    owner_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    resolution_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)  # age counts from here
