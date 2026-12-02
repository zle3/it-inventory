"""supply_upcs: allow several rows without a barcode ("loose" rows) per item, each with its own label and count.

Drops the partial unique index uq_supply_upcs_no_upc (one upc IS NULL row per item). Barcode uniqueness
(supply_upcs.upc UNIQUE) is unchanged. Existing rows, counts and labels are untouched.
Idempotent: drops the index only if it exists.
Downgrade merges each item's loose rows into its oldest loose row (lowest id: counts summed, that row's label
kept, the other loose rows deleted) with two UPDATE/DELETE statements inside the database (no rows are read out),
then recreates the index.

Revision ID: 0015
Revises: 0014
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

INDEX = "uq_supply_upcs_no_upc"


def _has_index() -> bool:
    if context.is_offline_mode():
        return True
    return any(ix["name"] == INDEX for ix in sa.inspect(op.get_bind()).get_indexes("supply_upcs"))


def upgrade():
    if _has_index():
        op.drop_index(INDEX, table_name="supply_upcs")


def downgrade():
    if not context.is_offline_mode() and _has_index():
        return
    first = ("(SELECT MIN(u.id) FROM supply_upcs u WHERE u.item_id = supply_upcs.item_id AND u.upc IS NULL)")
    op.execute(
        "UPDATE supply_upcs SET quantity = (SELECT COALESCE(SUM(u.quantity), 0) FROM supply_upcs u"
        " WHERE u.item_id = supply_upcs.item_id AND u.upc IS NULL)"
        f" WHERE upc IS NULL AND id = {first}")
    op.execute(f"DELETE FROM supply_upcs WHERE upc IS NULL AND id > {first}")
    op.create_index(INDEX, "supply_upcs", ["item_id"], unique=True,
                    sqlite_where=sa.text("upc IS NULL"), postgresql_where=sa.text("upc IS NULL"))
