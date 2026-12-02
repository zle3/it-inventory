"""guideline: add a "Shipping and delivery" section (ship-to address with an ATTN line).

Adds one level-1 text section to the editable guideline, right after "Bulk purchasing and refresh" (and any level-2
sections under it). If that heading was renamed or removed: just before "Pre-approved products", else just before
"Default items", else at the end. Later sections move down one position. It appears in the next draft and in its
"changes since last published" list; published releases are immutable snapshots and are not touched.
The body is a generic placeholder ("ATTN: <department>"); the owner edits it in the app like any other section.

Idempotent and respectful of owner edits: skipped if a section is already headed "Shipping and delivery" or any
section body already has an "ATTN:" line. Data-only, portable (SQLite and PostgreSQL); does nothing in offline
(--sql) runs, which cannot read the existing sections. Downgrade deletes the section only while its heading and body
are still exactly as added here, or exactly as added by the earlier wording of this migration (matched by SHA-256,
so databases upgraded before the placeholder text still downgrade cleanly).

Revision ID: 0011
Revises: 0010
"""
import hashlib

from alembic import context, op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

HEADING = "Shipping and delivery"
MARKER = "ATTN:"
BODY = ("All packages must be addressed to ATTN: <department>. Put the ATTN line on every order's ship-to address,"
        " including vendor and reseller orders.")
# SHA-256 of the body this migration added before it was made generic; downgrade still removes that exact text.
EARLIER_BODY_SHA256 = "9a7f5928af6462062437dceafe3d2cc6e77af5f58011654e7229cb657aa737c7"


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


sections = sa.table("guideline_sections", sa.column("id", sa.Integer), sa.column("position", sa.Integer),
                    sa.column("level", sa.Integer), sa.column("heading", sa.String), sa.column("kind", sa.String),
                    sa.column("body", sa.Text))


def _rows(conn):
    return conn.execute(sa.select(sections.c.id, sections.c.position, sections.c.level, sections.c.heading,
                                  sections.c.body).order_by(sections.c.position, sections.c.id)).all()


def _norm(heading: str) -> str:
    return " ".join((heading or "").split()).casefold()


def _insert_position(rows) -> int:
    """Position the new section takes; rows at or after it move down one."""
    heads = [_norm(r.heading) for r in rows]
    if _norm("Bulk purchasing and refresh") in heads:
        i = heads.index(_norm("Bulk purchasing and refresh")) + 1
        while i < len(rows) and (rows[i].level or 1) > 1:  # keep its subsections with it
            i += 1
        if i < len(rows):
            return rows[i].position
        return rows[-1].position + 1
    for anchor in ("Pre-approved products", "Default items"):
        if _norm(anchor) in heads:
            return rows[heads.index(_norm(anchor))].position
    return (rows[-1].position + 1) if rows else 1


def upgrade():
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("guideline_sections"):
        return
    rows = _rows(conn)
    if any(_norm(r.heading) == _norm(HEADING) or MARKER.casefold() in (r.body or "").casefold() for r in rows):
        return
    pos = _insert_position(rows)
    conn.execute(sections.update().where(sections.c.position >= pos).values(position=sections.c.position + 1))
    conn.execute(sections.insert().values(position=pos, level=1, heading=HEADING, kind="text", body=BODY))


def downgrade():
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("guideline_sections"):
        return
    rows = conn.execute(sa.select(sections.c.id, sections.c.position, sections.c.body).where(
        sections.c.heading == HEADING, sections.c.kind == "text").order_by(sections.c.id)).all()
    row = next((r for r in rows if r.body == BODY or _sha(r.body) == EARLIER_BODY_SHA256), None)
    if row is None:
        return
    conn.execute(sections.delete().where(sections.c.id == row.id))
    conn.execute(sections.update().where(sections.c.position > row.position)
                 .values(position=sections.c.position - 1))
