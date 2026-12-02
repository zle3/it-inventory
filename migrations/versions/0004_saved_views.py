"""saved_views: named device-list filters, with starter views (Active is the default).

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "saved_views",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    # No explicit ids, so PostgreSQL's id sequence stays in step. Portable SQL (SQLite and PostgreSQL).
    for name, query, default in (("Active", "hide=E-waste%2CDisposed", True), ("Needs review", "status=Needs+review", False),
                                 ("E-waste", "status=E-waste", False)):
        op.execute(sa.text("INSERT INTO saved_views (name, query, is_default, created_at)"
                           " VALUES (:n, :q, :d, CURRENT_TIMESTAMP)").bindparams(n=name, q=query, d=default))


def downgrade():
    op.drop_table("saved_views")
