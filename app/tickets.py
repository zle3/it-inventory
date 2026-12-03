"""Tickets module logic: export parsing, import sync, decrypted rows for the list, search, sort and age.

parse_export(raw, number_column, summary_column) -> {number: summary}; ValueError on unusable input.
sync(db, tickets, now) -> {"added", "removed", "total"}: numbers missing from the export are deleted, new ones are
  inserted (summary encrypted, first_seen=now), existing rows are not touched (notes, edited summary, first_seen).
rows(db, q, sort, dir) -> list of TicketRow (decrypted; needs the data key, like People).
Column headers are per-site settings (tickets_number_column, tickets_summary_column in app.site_settings).
"""
import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import crypto
from app.models import Ticket

# Editable fields in column order: (field, label). Stored as <field>_enc.
FIELDS = [("summary", "Summary"), ("topic", "Topic / system"), ("blocker", "Blocker"), ("owner", "Owner"),
          ("resolution", "Ideal resolution")]
MAX_UPLOAD = 10 * 1024 * 1024  # bytes
MAX_TEXT = 10000  # characters per field
SORTS = ("number", "age")


def parse_export(raw: bytes, number_column: str, summary_column: str) -> dict[str, str]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    first_line = text.split("\n", 1)[0]
    delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [h.strip() for h in (reader.fieldnames or [])]
    if number_column not in headers:
        # Header names only (never row data): they describe the export format, not people.
        raise ValueError(f"No '{number_column}' column found (set the column names on the Settings page). "
                         f"Columns: {', '.join(headers) or 'none'}.")
    tickets = {}
    for row in reader:
        row = {(k or "").strip(): (v if isinstance(v, str) else "").strip() for k, v in row.items()}
        if number := row.get(number_column, ""):
            tickets[number[:64]] = row.get(summary_column, "")[:MAX_TEXT]
    if not tickets:
        raise ValueError("The export contains no tickets; nothing changed.")
    return tickets


def sync(db: Session, tickets: dict[str, str], now: datetime) -> dict[str, int]:
    existing = set(db.scalars(select(Ticket.number)))
    new, gone = tickets.keys() - existing, existing - tickets.keys()
    if gone:
        db.execute(delete(Ticket).where(Ticket.number.in_(gone)))
    db.add_all(Ticket(number=n, summary_enc=crypto.encrypt(tickets[n]), first_seen=now) for n in new)
    db.commit()
    return {"added": len(new), "removed": len(gone), "total": len(tickets)}


def update(ticket: Ticket, values: dict[str, str]) -> None:
    for field, _ in FIELDS:
        if field in values:
            setattr(ticket, f"{field}_enc", crypto.encrypt(values[field][:MAX_TEXT]))


@dataclass
class TicketRow:
    number: str
    first_seen: datetime
    values: dict[str, str]

    @property
    def age(self) -> str:
        return age(self.first_seen)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite returns naive UTC


def age(first_seen: datetime, now: datetime | None = None) -> str:
    """Time since first import: "<1h", "5h", "3d"."""
    hours = ((now or datetime.now(timezone.utc)) - _utc(first_seen)).total_seconds() / 3600
    return "<1h" if hours < 1 else f"{int(hours)}h" if hours < 24 else f"{int(hours // 24)}d"


def _number_key(number: str):
    return (0, int(number), "") if number.isdigit() else (1, 0, number)


def rows(db: Session, q: str = "", sort: str = "number", dir: str = "asc") -> list[TicketRow]:
    """Decrypted rows. Search runs here, after decryption (the database only holds ciphertext)."""
    out = [TicketRow(t.number, _utc(t.first_seen), {f: crypto.decrypt(getattr(t, f"{f}_enc")) for f, _ in FIELDS})
           for t in db.scalars(select(Ticket))]
    if q := q.strip().lower():
        out = [r for r in out if q in r.number.lower() or any(q in v.lower() for v in r.values.values())]
    if sort == "age":  # "desc" = oldest first
        out.sort(key=lambda r: (r.first_seen, _number_key(r.number)), reverse=(dir == "asc"))
    else:
        out.sort(key=lambda r: _number_key(r.number), reverse=(dir == "desc"))
    return out
