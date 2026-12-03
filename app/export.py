"""Complete data export for moving to other software: every table, every column, every row.

tables(db) -> list of (table name, header, rows), for every table on Base.metadata except admin_account (password hash
and wrapped data key: secrets, not data). New tables (new modules) are included automatically.
- Encrypted columns (<name>_enc) are decrypted and exported as <name>. Needs the data key (caller checks).
- Other binary columns (saved .docx files) become base64 text.
- Rows are ordered by primary key.
to_json(tables, exported_at) -> bytes: {"format", "exported_at", "tables": {name: [ {column: value} ]}} with real types
(numbers, booleans, null, nested JSON); timestamps ISO 8601, decimals as strings (exact). JSON is also valid YAML 1.2.
CSV files use app.routers.reports.build_csv (same rules as every other report).
"""
import base64
import json
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app import crypto
from app.db import Base

EXCLUDED = {"admin_account"}
FORMAT = "kotone-itsm export v1"


def _value(column: str, v):
    if column.endswith("_enc"):
        return crypto.decrypt(v) if v is not None else None
    if isinstance(v, (bytes, memoryview)):
        return base64.b64encode(bytes(v)).decode()
    return v


def tables(db: Session) -> list[tuple[str, list[str], list[list]]]:
    out = []
    for table in Base.metadata.sorted_tables:
        if table.name in EXCLUDED:
            continue
        cols = [c.name for c in table.columns]
        header = [c.removesuffix("_enc") for c in cols]
        rows = [[_value(c, v) for c, v in zip(cols, row)]
                for row in db.execute(select(table).order_by(*table.primary_key.columns))]
        out.append((table.name, header, rows))
    return out


def _json_default(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    raise TypeError(f"not exportable: {type(v).__name__}")


def to_json(data: list[tuple[str, list[str], list[list]]], exported_at: datetime) -> bytes:
    doc = {"format": FORMAT, "exported_at": exported_at.isoformat(),
           "tables": {name: [dict(zip(header, row)) for row in rows] for name, header, rows in data}}
    return json.dumps(doc, default=_json_default, ensure_ascii=False, indent=1).encode("utf-8")
