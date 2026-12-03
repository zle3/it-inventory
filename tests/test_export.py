"""Complete export: every table (except admin_account) as CSV and in data.json, decrypted. Fake data only."""
import csv
import io
import json
import zipfile
from datetime import datetime, timezone

from app import crypto
from app.db import Base
from app.models import Person, Ticket


def _zip(client):
    return zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip").content))


def test_every_table_is_exported(client):
    names = set(_zip(client).namelist())
    tables = {t.name for t in Base.metadata.sorted_tables} - {"admin_account"}
    assert {f"tables/{t}.csv" for t in tables} <= names and "data.json" in names
    assert "tables/admin_account.csv" not in names
    data = json.loads(_zip(client).read("data.json"))
    assert set(data["tables"]) == tables and data["format"].startswith("kotone-itsm export")


def test_encrypted_columns_are_decrypted(client, db):
    db.add(Person(name_enc=crypto.encrypt("Fake Person")))
    db.add(Ticket(number="42", summary_enc=crypto.encrypt("Fake summary"), first_seen=datetime.now(timezone.utc)))
    db.commit()
    z = _zip(client)
    rows = list(csv.DictReader(io.StringIO(z.read("tables/tickets.csv").decode("utf-8-sig"))))
    assert rows[0]["number"] == "42" and rows[0]["summary"] == "Fake summary" and "summary_enc" not in rows[0]
    data = json.loads(z.read("data.json"))
    assert data["tables"]["people"][0]["name"] == "Fake Person"
    assert data["tables"]["tickets"][0]["owner"] is None


def test_executive_view_has_no_raw_tables(client):
    names = zipfile.ZipFile(io.BytesIO(client.get("/reports/export.zip?view=executive").content)).namelist()
    assert not any(n.startswith("tables/") for n in names) and "data.json" not in names
