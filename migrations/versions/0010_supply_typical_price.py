"""supply_items.typical_price: typical purchase price per unit, in USD (nullable, no prefilled values).

Shown on the item page, the Supplies list and the supplies CSV. Not part of the purchasing guideline document
(prices change; the guideline is a spec), so published guideline releases are untouched.
Portable (SQLite and PostgreSQL). Idempotent: skips the column if it already exists (a data migration test may
stamp an older revision and upgrade again). Downgrade drops the column.

Revision ID: 0010
Revises: 0009
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    if context.is_offline_mode():
        return False
    return "typical_price" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("supply_items")}


def upgrade():
    if _has_column():
        return
    with op.batch_alter_table("supply_items") as batch:
        batch.add_column(sa.Column("typical_price", sa.Numeric(10, 2), nullable=True))


def downgrade():
    if not context.is_offline_mode() and not _has_column():
        return
    with op.batch_alter_table("supply_items") as batch:
        batch.drop_column("typical_price")
