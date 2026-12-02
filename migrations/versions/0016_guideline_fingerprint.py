"""guideline: add "fingerprint reader" to the Security row of "Minimum specifications for all devices".

Changes the draft guideline row "| Security | TPM 2.0 |" to "| Security | TPM 2.0 and fingerprint reader |" in the
section headed "Minimum specifications for all devices". Fresh installs get it too (0008 seeds, this edits).
Owner edits survive: the replace only matches the exact seeded row text, so an edited Security row is left alone.
Published releases are immutable snapshots and are not touched. Data-only, portable (SQLite and PostgreSQL),
no rows read out. Downgrade reverses the exact replacement.

Revision ID: 0016
Revises: 0015
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

HEADING = "Minimum specifications for all devices"
OLD = "| Security | TPM 2.0 |"
NEW = "| Security | TPM 2.0 and fingerprint reader |"

sections = sa.table("guideline_sections", sa.column("heading", sa.String), sa.column("body", sa.Text))


def _swap(old: str, new: str):
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("guideline_sections"):
        return
    conn.execute(sections.update().where(sections.c.heading == HEADING, sections.c.body.like(f"%{old}%"))
                 .values(body=sa.func.replace(sections.c.body, old, new)))


def upgrade():
    _swap(OLD, NEW)


def downgrade():
    _swap(NEW, OLD)
