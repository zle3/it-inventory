"""tickets: the tickets module's table (schema only, no ticket rows).

Ticket number (primary key), five encrypted text fields, first-import time. Also seeds the two tickets settings
(export column headers) into app_settings with their defaults, frozen here.
Portable (SQLite and PostgreSQL). Idempotent: skips if the table already exists. No rows are read.

Revision ID: 0020
Revises: 0019
"""
from datetime import datetime, timezone

from alembic import context, op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

SETTINGS = {"tickets_number_column": "Ticket #", "tickets_summary_column": "Summary Description"}


def _has_table() -> bool:
    return not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table("tickets")


def upgrade():
    if _has_table():
        return
    op.create_table(
        "tickets",
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("summary_enc", sa.LargeBinary(), nullable=True),
        sa.Column("topic_enc", sa.LargeBinary(), nullable=True),
        sa.Column("blocker_enc", sa.LargeBinary(), nullable=True),
        sa.Column("owner_enc", sa.LargeBinary(), nullable=True),
        sa.Column("resolution_enc", sa.LargeBinary(), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("number"),
    )
    settings = sa.table("app_settings", sa.column("key", sa.String), sa.column("value", sa.String),
                        sa.column("updated_at", sa.DateTime(timezone=True)))
    now = datetime.now(timezone.utc)
    op.bulk_insert(settings, [dict(key=k, value=v, updated_at=now) for k, v in SETTINGS.items()])


def downgrade():
    if not context.is_offline_mode() and not _has_table():
        return
    op.drop_table("tickets")
    op.execute(sa.text("DELETE FROM app_settings WHERE key IN ('tickets_number_column', 'tickets_summary_column')"))
