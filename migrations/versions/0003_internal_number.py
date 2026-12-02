"""devices.internal_number: internal device number until asset tags exist.

Existing devices are numbered 1, 2, 3, ... in creation order (device id). Re-importing the inventory sheet with an
internal_number column then sets the stack numbers.

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("internal_number", sa.Integer(), nullable=True))
    # One portable statement (SQLite and PostgreSQL; also renders in offline --sql mode).
    op.execute("UPDATE devices SET internal_number = (SELECT COUNT(*) FROM devices d2 WHERE d2.id <= devices.id)")
    with op.batch_alter_table("devices") as batch:
        batch.create_unique_constraint("uq_devices_internal_number", ["internal_number"])


def downgrade():
    with op.batch_alter_table("devices") as batch:
        batch.drop_constraint("uq_devices_internal_number", type_="unique")
        batch.drop_column("internal_number")
