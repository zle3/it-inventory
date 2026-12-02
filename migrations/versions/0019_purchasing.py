"""purchasing: purchase_items and purchase_history (schema only, no rows).

Revision ID: 0019
Revises: 0018
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def _has(name: str) -> bool:
    return not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    if not _has("purchase_items"):
        op.create_table(
            "purchase_items",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("quantity", sa.Integer(), nullable=False),
            sa.Column("purpose", sa.String(length=500), nullable=True),
            sa.Column("link", sa.String(length=2000), nullable=True),
            sa.Column("vendor", sa.String(length=120), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("last_ordered_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("archived", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("quantity >= 1", name="ck_purchase_items_quantity"),
            sa.PrimaryKeyConstraint("id"),
        )
    if not _has("purchase_history"):
        op.create_table(
            "purchase_history",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("item_id", sa.Integer(), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(length=80), nullable=False),
            sa.Column("field", sa.String(length=40), nullable=False),
            sa.Column("old_value", sa.Text(), nullable=True),
            sa.Column("new_value", sa.Text(), nullable=True),
            sa.Column("note", sa.String(length=200), nullable=True),
            sa.ForeignKeyConstraint(["item_id"], ["purchase_items.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_purchase_history_item_id", "purchase_history", ["item_id"])


def downgrade():
    if _has("purchase_history"):
        op.drop_table("purchase_history")
    if _has("purchase_items"):
        op.drop_table("purchase_items")
