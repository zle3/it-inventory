"""app_settings: per-site settings edited on the Settings page (key/value rows).

Creates app_settings (key primary key, value, updated_at) and seeds the four settings with the values that were
built into the code before, so nothing changes for an existing site: the AD add-to-OU script path, the AD
description marker, the guideline default title and the guideline .docx author. Defaults are frozen here (copied,
not imported) so this migration never changes when the app does.
Portable (SQLite and PostgreSQL). Idempotent: skips if the table already exists. No rows are read.
Downgrade drops the table (the app then falls back to the same defaults).

Revision ID: 0018
Revises: 0017
"""
from datetime import datetime, timezone

from alembic import context, op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

DEFAULTS = {
    "ad_script_path": r"C:\home\tools\Add-ComputerToOU.ps1",
    "ad_description_marker": "CHANGE ME",
    "guideline_default_title": "IT Purchasing Guideline",
    "guideline_author": "IT",
}


def _has_table() -> bool:
    return not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table("app_settings")


def upgrade():
    if _has_table():
        return
    table = op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.String(length=500), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(table, [dict(key=k, value=v, updated_at=now) for k, v in DEFAULTS.items()])


def downgrade():
    if not context.is_offline_mode() and not _has_table():
        return
    op.drop_table("app_settings")
