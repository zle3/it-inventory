"""Data change: split category "Workstation" into "Desktop" and "Laptop".

For every device with category "Workstation" the model, manufacturer and vendor_product_id (Lenovo product path,
e.g. "LAPTOPS-AND-NETBOOKS/THINKPAD-P-SERIES-LAPTOPS/...") are matched against the rules below, a frozen copy of
app.categories.computer_category (copied so this migration never changes when the app does; a test checks that
both still agree):
  - recognized: category becomes "Laptop" or "Desktop" and a device_history row records
    category "Workstation" -> new value (actor "category-split-0007");
  - not recognized: nothing is guessed. The device stays "Workstation" and gets one device_history note
    (actor "category-split-0007", field "category_split") so the owner can find it and pick Desktop or Laptop
    with a bulk update (device list: Category = Workstation).
Saved views whose filter is category=Workstation become category=Desktop,Laptop,Workstation (the device filter
takes comma-separated categories), so they keep showing the same devices.

Idempotent: changed devices no longer match, the note is written once per device and rewritten views no longer
match. Portable SQL (SQLite and PostgreSQL). Offline (--sql) runs emit nothing for this data step.
Downgrade does nothing: Desktop/Laptop are valid data for the older app too (shown as text), and
scripts/rollback restores the pre-update database backup anyway.

Revision ID: 0007
Revises: 0006
"""
import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode

from alembic import context, op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

ACTOR = "category-split-0007"
NOTE_FIELD = "category_split"
NOTE = "Not split: model not recognized as Desktop or Laptop; set the category by hand"
OLD = "Workstation"
VIEW_CATEGORIES = "Desktop,Laptop,Workstation"

# Frozen copy of app/categories.py _RULES (2026-11). Order matters: form factor words, then families.
_RULES = [
    ("Desktop", re.compile(r"\b(all in ones?|aio|towers?|desktops?|sff|small form factor|tiny|usff|micro|mini pc"
                           r"|mac mini|rack)\b")),
    ("Laptop", re.compile(r"\b(laptops?|notebooks?|netbooks?|2 in 1|mobile workstations?|chromebooks?)\b")),
    ("Desktop", re.compile(r"\b(thinkcentre|thinkstation|ideacentre|legion t\d|optiplex"
                           r"|precision (32|36|58|78|79)\d\d|elitedesk|prodesk|eliteone|proone|elite mini"
                           r"|z[12468]( g\d+)?|imac|mac pro|mac studio)\b")),
    ("Laptop", re.compile(r"\b(thinkpad|thinkbook|ideapad|yoga|legion|latitude|precision (35|54|55|56|57|75|76|77)\d\d"
                          r"|elitebook|probook|zbook|macbook|surface (laptop|book))\b")),
]


def classify(*texts):
    text = re.sub(r"[\s\-_/]+", " ", " ".join(t for t in texts if t)).lower()
    for category, pattern in _RULES:
        if pattern.search(text):
            return category
    return None


devices = sa.table(
    "devices",
    sa.column("id", sa.Integer), sa.column("category", sa.String), sa.column("model", sa.String),
    sa.column("manufacturer", sa.String), sa.column("vendor_product_id", sa.String),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
history = sa.table(
    "device_history",
    sa.column("id", sa.Integer), sa.column("device_id", sa.Integer), sa.column("at", sa.DateTime(timezone=True)),
    sa.column("actor", sa.String), sa.column("field", sa.String),
    sa.column("old_value", sa.Text), sa.column("new_value", sa.Text),
)
views = sa.table("saved_views", sa.column("id", sa.Integer), sa.column("query", sa.Text))


def upgrade():
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    now = datetime.now(timezone.utc)
    rows = conn.execute(sa.select(devices.c.id, devices.c.model, devices.c.manufacturer, devices.c.vendor_product_id)
                        .where(devices.c.category == OLD).order_by(devices.c.id)).all()
    for device_id, model, manufacturer, product_id in rows:
        new = classify(model, manufacturer, product_id)
        if new:
            conn.execute(devices.update().where(devices.c.id == device_id).values(category=new, updated_at=now))
            conn.execute(history.insert().values(device_id=device_id, at=now, actor=ACTOR, field="category",
                                                 old_value=OLD, new_value=new))
            continue
        seen = conn.execute(sa.select(history.c.id).where(
            history.c.device_id == device_id, history.c.actor == ACTOR, history.c.field == NOTE_FIELD)).first()
        if seen is None:
            conn.execute(history.insert().values(device_id=device_id, at=now, actor=ACTOR, field=NOTE_FIELD,
                                                 old_value=OLD, new_value=NOTE))
    for view_id, query in conn.execute(sa.select(views.c.id, views.c.query)).all():
        pairs = parse_qsl(query or "", keep_blank_values=True)
        if not any(k == "category" and v == OLD for k, v in pairs):
            continue
        pairs = [(k, VIEW_CATEGORIES if k == "category" and v == OLD else v) for k, v in pairs]
        conn.execute(views.update().where(views.c.id == view_id).values(query=urlencode(pairs)))


def downgrade():
    # Data change only, schema unchanged. Desktop/Laptop stay: they are plain text the older app shows as is,
    # and scripts/rollback restores the pre-update backup. Nothing to undo here.
    pass
