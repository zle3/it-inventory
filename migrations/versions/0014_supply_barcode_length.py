"""supply_upcs.upc: widen from 14 to 40 characters so any barcode fits (UPC, EAN, Amazon FNSKU, part number).

Existing values are unchanged (digit UPCs stay valid). Table and column names stay (supply_upcs.upc).
SQLite rebuilds the table in batch mode with its constraints and indexes; PostgreSQL alters the column type.
Idempotent: skips when the column is already 40 or longer.
Downgrade narrows back to 14 only when no stored value is longer than 14; otherwise it stops with an error
instead of truncating (one COUNT query; no rows are read out).

Revision ID: 0014
Revises: 0013
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def _length() -> int | None:
    if context.is_offline_mode():
        return None
    for c in sa.inspect(op.get_bind()).get_columns("supply_upcs"):
        if c["name"] == "upc":
            return getattr(c["type"], "length", None)
    return None


def _alter(old: int, new: int) -> None:
    with op.batch_alter_table("supply_upcs", recreate="auto") as batch:
        batch.alter_column("upc", existing_type=sa.String(old), type_=sa.String(new), existing_nullable=True)


def upgrade():
    length = _length()
    if length is not None and length >= 40:
        return
    _alter(14, 40)


def downgrade():
    if not context.is_offline_mode():
        if (_length() or 0) <= 14:
            return
        longer = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM supply_upcs WHERE LENGTH(upc) > 14")).scalar()
        if longer:
            raise RuntimeError(f"supply_upcs.upc: {longer} barcode(s) are longer than 14 characters; "
                               "downgrade to 0013 would truncate them. Remove or shorten them first.")
    _alter(40, 14)
