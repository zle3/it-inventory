"""supply_upcs: stock of a supply item per UPC (barcode); the item's quantity becomes the sum of its rows.

Creates supply_upcs (item_id, upc unique when set, optional label, quantity >= 0, timestamps; at most one "No UPC"
row per item). Every existing item gets one "No UPC" row holding its current quantity, copied with a single
INSERT ... SELECT inside the database: no rows are read out. supply_items.quantity stays as a cached total that the
app keeps in sync (dropping it is a later step).
Portable (SQLite and PostgreSQL). Idempotent: the table is created only if missing, and only items without any row
get a "No UPC" row (a data migration test may stamp an older revision and upgrade again).
Downgrade copies each item's sum back into supply_items.quantity, then drops the table.

Revision ID: 0013
Revises: 0012
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _has_table() -> bool:
    if context.is_offline_mode():
        return False
    return "supply_upcs" in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table():
        op.create_table(
            "supply_upcs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("item_id", sa.Integer(), sa.ForeignKey("supply_items.id"), nullable=False),
            sa.Column("upc", sa.String(14), nullable=True, unique=True),
            sa.Column("label", sa.String(120), nullable=True),
            sa.Column("quantity", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("quantity >= 0", name="ck_supply_upcs_quantity"),
        )
        op.create_index("ix_supply_upcs_item_id", "supply_upcs", ["item_id"])
        op.create_index("uq_supply_upcs_no_upc", "supply_upcs", ["item_id"], unique=True,
                        sqlite_where=sa.text("upc IS NULL"), postgresql_where=sa.text("upc IS NULL"))
    op.execute(
        "INSERT INTO supply_upcs (item_id, upc, label, quantity, created_at, updated_at)"
        " SELECT i.id, NULL, NULL, CASE WHEN i.quantity IS NULL OR i.quantity < 0 THEN 0 ELSE i.quantity END,"
        " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP FROM supply_items i"
        " WHERE NOT EXISTS (SELECT 1 FROM supply_upcs u WHERE u.item_id = i.id)")


def downgrade():
    if not context.is_offline_mode() and not _has_table():
        return
    op.execute(
        "UPDATE supply_items SET quantity = (SELECT COALESCE(SUM(u.quantity), 0) FROM supply_upcs u"
        " WHERE u.item_id = supply_items.id)"
        " WHERE EXISTS (SELECT 1 FROM supply_upcs u WHERE u.item_id = supply_items.id)")
    op.drop_index("uq_supply_upcs_no_upc", table_name="supply_upcs")
    op.drop_index("ix_supply_upcs_item_id", table_name="supply_upcs")
    op.drop_table("supply_upcs")
