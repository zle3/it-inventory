"""Data change: drop the supply category "Spares".

Spare stock is now the main item's "Reorder at" (the amount to keep on hand). Spare laptops and desktops are
serialized devices tracked in Devices (status In stock / New), not supplies.

For every supply item with category "Spares":
  - untouched (on hand 0, no reorder point, and no supply_history row other than "created"): the item and its
    history rows are deleted. Fresh installs (0008 then 0009) end with no Spares items;
  - anything else (counted, reorder point set, edited, adjusted...): nothing the owner entered is lost. The item is
    kept with its category, set inactive and out of the purchasing guideline (each change logged in supply_history
    like an edit in the app), plus one note row (field "spares_drop") so the owner can find it and move or delete it.
    All rows written here use actor "spares-drop-0009".
Published guideline releases are immutable snapshots and are not touched. The app keeps showing and editing
leftover "Spares" items (legacy category), but new items cannot pick it.

Idempotent: deleted items are gone, kept items are already inactive/out of the guideline (no new change rows) and
the note is written once per item. Portable SQL (SQLite and PostgreSQL). Offline (--sql) runs emit nothing for this
data step.
Downgrade does nothing: deleted rows held no data (on hand 0, never edited), kept rows are valid data for the older
app, and scripts/rollback restores the pre-update database backup anyway.

Revision ID: 0009
Revises: 0008
"""
from datetime import datetime, timezone

from alembic import context, op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

ACTOR = "spares-drop-0009"
CATEGORY = "Spares"
NOTE_FIELD = "spares_drop"
NOTE = ("Spares category dropped: kept because it was counted or edited. Inactive and out of the guideline; "
        "use Reorder at on the main item for spare stock")

items = sa.table(
    "supply_items",
    sa.column("id", sa.Integer), sa.column("category", sa.String), sa.column("quantity", sa.Integer),
    sa.column("reorder_at", sa.Integer), sa.column("active", sa.Boolean), sa.column("in_guideline", sa.Boolean),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)
history = sa.table(
    "supply_history",
    sa.column("id", sa.Integer), sa.column("item_id", sa.Integer), sa.column("at", sa.DateTime(timezone=True)),
    sa.column("actor", sa.String), sa.column("field", sa.String),
    sa.column("old_value", sa.Text), sa.column("new_value", sa.Text), sa.column("note", sa.String),
)


def upgrade():
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("supply_items"):
        return
    now = datetime.now(timezone.utc)
    rows = conn.execute(sa.select(items.c.id, items.c.quantity, items.c.reorder_at, items.c.active,
                                  items.c.in_guideline)
                        .where(items.c.category == CATEGORY).order_by(items.c.id)).all()
    for item_id, quantity, reorder_at, active, in_guideline in rows:
        touched = conn.execute(sa.select(history.c.id).where(
            history.c.item_id == item_id, history.c.field != "created")).first() is not None
        if not quantity and reorder_at is None and not touched:
            conn.execute(history.delete().where(history.c.item_id == item_id))
            conn.execute(items.delete().where(items.c.id == item_id))
            continue
        changes = {}
        if active:
            changes["active"] = False
        if in_guideline:
            changes["in_guideline"] = False
        if changes:
            conn.execute(items.update().where(items.c.id == item_id).values(**changes, updated_at=now))
            for field in changes:
                conn.execute(history.insert().values(item_id=item_id, at=now, actor=ACTOR, field=field,
                                                     old_value="yes", new_value="no"))
        seen = conn.execute(sa.select(history.c.id).where(
            history.c.item_id == item_id, history.c.actor == ACTOR, history.c.field == NOTE_FIELD)).first()
        if seen is None:
            conn.execute(history.insert().values(item_id=item_id, at=now, actor=ACTOR, field=NOTE_FIELD,
                                                 old_value=CATEGORY, new_value=None, note=NOTE[:200]))


def downgrade():
    # Data change only, schema unchanged. Deleted items held nothing (on hand 0, never edited); kept items are
    # valid data for the older app, and scripts/rollback restores the pre-update backup. Nothing to undo here.
    pass
