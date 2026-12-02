"""Device review checklist: device_reviews table.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "device_reviews",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.Integer(), nullable=False),
        sa.Column("reviewer", sa.String(length=80), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("diag_result_code", sa.String(length=80), nullable=True),
        sa.Column("diag_final_code", sa.String(length=80), nullable=True),
        sa.Column("bios_version", sa.String(length=80), nullable=True),
        sa.Column("battery_health", sa.String(length=40), nullable=True),
        sa.Column("lenovo_case", sa.String(length=80), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_device_reviews_device_id", "device_reviews", ["device_id"])


def downgrade():
    op.drop_index("ix_device_reviews_device_id", table_name="device_reviews")
    op.drop_table("device_reviews")
