"""guideline: fingerprint reader is required for laptops only.

Changes the draft guideline row "| Security | TPM 2.0 and fingerprint reader |" (set by 0016) to
"| Security | TPM 2.0; laptops: fingerprint reader |" in "Minimum specifications for all devices". Exact-match only,
so owner edits are left alone; re-running changes nothing. Published releases are untouched. Data-only, portable,
no rows read out. Downgrade reverses the exact replacement.

Revision ID: 0017
Revises: 0016
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

HEADING = "Minimum specifications for all devices"
OLD = "| Security | TPM 2.0 and fingerprint reader |"
NEW = "| Security | TPM 2.0; laptops: fingerprint reader |"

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
