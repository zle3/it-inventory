"""devices.comment (shown in the device list) and devices.vendor_product_id (direct vendor support link).

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("comment", sa.String(length=500), nullable=True))
        batch.add_column(sa.Column("vendor_product_id", sa.String(length=300), nullable=True))


def downgrade():
    with op.batch_alter_table("devices") as batch:
        batch.drop_column("vendor_product_id")
        batch.drop_column("comment")
