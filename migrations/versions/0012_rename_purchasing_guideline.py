"""guideline: rename the default title "IT Device Purchasing Guideline" to "IT Purchasing Guideline".

The guideline covers more than devices. Only the editable title in guideline_meta is touched, and only while it still
has the old default text (an owner-chosen title is kept). Single UPDATE with a WHERE clause: no rows are read.
Published releases are immutable snapshots and keep the title they were published under.

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

OLD = "IT Device Purchasing Guideline"
NEW = "IT Purchasing Guideline"


def _rename(src: str, dst: str) -> None:
    meta = sa.table("guideline_meta", sa.column("title", sa.String))
    op.execute(meta.update().where(meta.c.title == src).values(title=dst))


def upgrade() -> None:
    _rename(OLD, NEW)


def downgrade() -> None:
    _rename(NEW, OLD)
