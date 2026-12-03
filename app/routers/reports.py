"""Reports: CSV exports of devices, people and history, plus a full export (zip) for migration.

All CSVs are UTF-8 with BOM (Excel), have a header row, ISO dates, and are protected against
CSV/formula injection. Personal data is decrypted only into the downloaded file, never logged.
"""
import csv
import io
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import categories, checklist, crypto, export
from app.auth import require_login
from app.db import get_db
from app.filters import DeviceFilter
from app.lifecycle import GONE_STATUSES
from app.models import DEVICE_FIELDS, Device, DeviceHistory, DeviceReview, GuidelineRelease, Person, SupplyHistory, SupplyItem
from app.supplies import SupplyFilter
from app.web import templates

router = APIRouter()

BOM = "﻿"
_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")

DEVICE_COLUMNS = (["id"] + DEVICE_FIELDS + ["manual_fields", "lookup_source", "looked_up_at",
                                            "assigned_person_id", "assigned_person_name", "assigned_person_email"])
PEOPLE_COLUMNS = ["id", "name", "email", "employee_id", "department", "active", "device_count"]
HISTORY_COLUMNS = ["id", "device_id", "serial", "at", "actor", "field", "old_value", "new_value"]
EXPORT_PEOPLE_COLUMNS = ["id", "name", "email", "employee_id", "department", "active", "created_at"]
# One column per checklist item (pass / fail / na / empty = not tested) after the review's own fields.
SUPPLY_COLUMNS = ["id", "category", "name", "min_specs", "product_name", "part_number", "links", "quantity", "reorder_at",
                  "low_stock", "typical_price", "location", "notes", "in_guideline", "active", "created_at", "updated_at"]
SUPPLY_HISTORY_COLUMNS = ["id", "item_id", "item_name", "at", "actor", "field", "old_value", "new_value", "note"]
REVIEW_COLUMNS = (["id", "device_id", "serial", "reviewer", "started_at", "completed_at", "failed_items",
                   "diag_result_code", "diag_final_code", "bios_version", "battery_health", "lenovo_case", "notes"]
                  + [f"item_{k}" for k in checklist.ITEMS])

# Executive view: the only place the manager-level column subsets are defined. Columns not listed stay out.
EXECUTIVE_COLUMNS = {
    "people": ["name", "department", "active", "device_count"],
    "history": ["actor", "field", "old_value", "new_value"],
    "reviews": ["reviewer", "failed_items", "battery_health"],
    "supplies": ["category", "name", "quantity"],
    "supply_history": ["item_name", "field", "old_value", "new_value", "actor"],
}


# Executive devices report is a summary (one row per category + manufacturer + model), not a device list.
DEVICE_SUMMARY_COLUMNS = ["category", "manufacturer", "model", "in_stock", "deployed", "total"]
DEVICE_SUMMARY_COLUMNS_OTHER = ["category", "manufacturer", "model", "in_stock", "deployed", "other", "total"]
# GONE_STATUSES (app.lifecycle): the unit is gone (disposal path); left out of every count.


def device_summary_csv(devices) -> bytes:
    """in_stock = status "In stock"; deployed = "Deployed"; other = every remaining status that is not gone
    (New, Needs review, Verified, Imaged, Domain joined, Repair); total = in_stock + deployed + other."""
    groups: dict[tuple, list[int]] = {}
    for d in devices:
        if d.status in GONE_STATUSES:
            continue
        g = groups.setdefault((d.category or "", d.manufacturer or "", d.model or ""), [0, 0, 0])
        g[0 if d.status == "In stock" else 1 if d.status == "Deployed" else 2] += 1
    rows = [list(k) + [g[0], g[1], g[2], sum(g)] for k, g in sorted(groups.items(), key=lambda kv: tuple(x.lower() for x in kv[0]))]
    return build_csv(DEVICE_SUMMARY_COLUMNS_OTHER, rows)


def view_of(request: Request) -> str:
    """'executive' when ?view=executive, otherwise 'full' (the default)."""
    return "executive" if request.query_params.get("view") == "executive" else "full"


def build_view_csv(report: str, header: list[str], rows, view: str) -> bytes:
    """build_csv, keeping only the executive columns of `report` when view is 'executive'."""
    if view != "executive":
        return build_csv(header, rows)
    idx = [header.index(c) for c in EXECUTIVE_COLUMNS[report]]
    return build_csv([header[i] for i in idx], ([row[i] for i in idx] for row in rows))


def cell(value) -> str:
    """Format one value plainly and neutralise spreadsheet formulas."""
    if value is None:
        text = ""
    elif isinstance(value, bool):
        text = "yes" if value else "no"
    elif isinstance(value, datetime):
        if value.tzinfo is None:  # SQLite returns naive datetimes; stored values are UTC
            value = value.replace(tzinfo=timezone.utc)
        text = value.isoformat(timespec="seconds")
    elif isinstance(value, date):
        text = value.isoformat()
    elif isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, (list, tuple)):
        text = ";".join(str(v) for v in value)
    elif isinstance(value, bytes):
        text = ""  # raw binary (encrypted) columns are never exported
    else:
        text = str(value)
    # Leading spaces/newlines are skipped too: some spreadsheets trim them and then evaluate the formula.
    if text.startswith(_DANGEROUS) or text.lstrip(" \t\r\n").startswith(_DANGEROUS):
        text = "'" + text
    return text


def build_csv(header: list[str], rows) -> bytes:
    buf = io.StringIO()
    buf.write(BOM)
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for row in rows:
        w.writerow([cell(v) for v in row])
    return buf.getvalue().encode("utf-8")


def _download(content: bytes, name: str, ext: str = "csv", media_type: str = "text/csv; charset=utf-8") -> Response:
    filename = f"{name}-{date.today().isoformat()}.{ext}"
    return Response(content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


def _locked_response(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "reports/locked.html", {}, status_code=423)


def _people_map(db: Session) -> dict[int, Person]:
    return {p.id: p for p in db.scalars(select(Person))}


def _device_rows(devices, people: dict[int, Person]):
    for d in devices:
        p = people.get(d.assigned_person_id) if d.assigned_person_id else None
        yield ([d.id] + [getattr(d, f) for f in DEVICE_FIELDS]
               + [sorted(d.manual_fields or []), d.lookup_source, d.looked_up_at, d.assigned_person_id,
                  crypto.decrypt(p.name_enc) if p else "", crypto.decrypt(p.email_enc) if p else ""])


def _history_rows(db: Session):
    s = (select(DeviceHistory, Device.serial).join(Device, Device.id == DeviceHistory.device_id, isouter=True)
         .order_by(DeviceHistory.id))
    for h, serial in db.execute(s):
        yield [h.id, h.device_id, serial, h.at, h.actor, h.field, h.old_value, h.new_value]


@router.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    return templates.TemplateResponse(request, "reports/index.html",
                                      {"f": DeviceFilter(), "category_options": categories.filter_options(db)})


@router.get("/reports/devices.csv")
def devices_csv(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    if not crypto.is_unlocked():
        return _locked_response(request)
    flt = DeviceFilter.from_params(request.query_params)
    devices = db.scalars(flt.query()).all()
    if view_of(request) == "executive":
        return _download(device_summary_csv(devices), "devices")
    return _download(build_csv(DEVICE_COLUMNS, _device_rows(devices, _people_map(db))), "devices")


@router.get("/reports/people.csv")
def people_csv(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    if not crypto.is_unlocked():
        return _locked_response(request)
    return _download(build_view_csv("people", PEOPLE_COLUMNS, _people_rows(db), view_of(request)), "people")


def _people_rows(db: Session):
    counts = dict(db.execute(select(Device.assigned_person_id, func.count(Device.id))
                             .where(Device.assigned_person_id.is_not(None))
                             .group_by(Device.assigned_person_id)).all())
    return ([p.id, crypto.decrypt(p.name_enc), crypto.decrypt(p.email_enc), crypto.decrypt(p.employee_id_enc),
             crypto.decrypt(p.department_enc), p.active, counts.get(p.id, 0)]
            for p in db.scalars(select(Person).order_by(Person.id)))


def _supply_rows(items):
    for i in items:
        yield [i.id, i.category, i.name, i.min_specs, i.product_name, i.part_number, list(i.links or []), i.quantity,
               i.reorder_at, i.low_stock, i.typical_price, i.location, i.notes, i.in_guideline, i.active, i.created_at, i.updated_at]


def _supply_history_rows(db: Session):
    s = (select(SupplyHistory, SupplyItem.name).join(SupplyItem, SupplyItem.id == SupplyHistory.item_id, isouter=True)
         .order_by(SupplyHistory.id))
    for h, name in db.execute(s):
        yield [h.id, h.item_id, name, h.at, h.actor, h.field, h.old_value, h.new_value, h.note]


@router.get("/reports/supplies.csv")
def supplies_csv(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    """Supply items (same filters as the Supplies list). No personal data, so it works while locked."""
    items = db.scalars(SupplyFilter.from_params(request.query_params).query()).all()
    return _download(build_view_csv("supplies", SUPPLY_COLUMNS, _supply_rows(items), view_of(request)), "supplies")


@router.get("/reports/history.csv")
def history_csv(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    return _download(build_view_csv("history", HISTORY_COLUMNS, _history_rows(db), view_of(request)), "history")


README = """IT Inventory full export
Exported: {today}

Every file is CSV, UTF-8 with a byte order mark, comma separated, with a header row.
Dates are ISO 8601 (YYYY-MM-DD); timestamps are ISO 8601 with UTC offset.
Empty cells mean "no value". Booleans are "yes"/"no". Decimals use "." and no thousands separator.
Any cell that started with = + - @ tab or carriage return is prefixed with a single quote (')
to stop spreadsheet formula injection; strip that quote when importing into another system.
The admin login table is deliberately not exported.

devices.csv - one row per device (every column of the devices table)
{device_cols}
  manual_fields: semicolon-separated field names a person set by hand (a lookup must not overwrite them)
  assigned_person_id: people.id of the current holder, empty if unassigned

people.csv - one row per person, personal data decrypted (CONTAINS PERSONAL DATA: store securely)
  id, name, email, employee_id, department, active (yes/no), created_at

device_history.csv - every recorded change to a device, oldest first
{history_cols}
  field "created": the device was created; field "assigned_person": old/new values are "person:<people.id>"

device_reviews.csv - hardware review checklists, one row per review
  failed_items: semicolon-separated checklist keys marked fail; item_<key>: pass, fail, na, or empty (not tested)

supplies.csv - one row per supply item (quantity-tracked stock without serial numbers), active and inactive
{supply_cols}
  links: semicolon-separated purchase page URLs; low_stock: yes when reorder_at is set and quantity <= reorder_at
  typical_price: typical price per unit in US dollars (e.g. 24.99), empty when not set

supply_history.csv - every quantity change and edit of a supply item, oldest first
{supply_history_cols}

guideline/ - each published IT Purchasing Guideline release as the saved Word file

COMPLETE DATA, for moving to other software (CONTAINS PERSONAL DATA: store securely)
tables/<table>.csv - every table of the database, every column, every row (ordered by primary key), one file per
  table, including modules not described above (tickets, settings, purchasing, saved views...). Column names are the
  database's; encrypted columns are decrypted and lose their "_enc" suffix; binary columns (Word files) are base64.
  Ids match across tables (e.g. device_history.device_id = devices.id). The admin login table is not included.
data.json - the same tables in one JSON file: {{"format", "exported_at", "tables": {{"<table>": [{{column: value}}]}}}}
  with real types (numbers, true/false, null, nested objects); timestamps ISO 8601, decimals as strings.
  JSON is also valid YAML 1.2, so YAML tools read it as is.
"""


EXECUTIVE_README = """IT Inventory executive export
Exported: {today}

Summary view for managers: same CSV format as the full export (UTF-8 with byte order mark, header row),
but only the columns below. Use the full export for migration or detail.

{cols}

guideline/ - each published IT Purchasing Guideline release as the saved Word file
"""


def _review_rows(db: Session):
    s = select(DeviceReview, Device.serial).join(Device, Device.id == DeviceReview.device_id).order_by(DeviceReview.id)
    for r, serial in db.execute(s):
        res = r.results or {}
        yield ([r.id, r.device_id, serial, r.reviewer, r.started_at, r.completed_at,
                [i.key for i in checklist.failed(res)], r.diag_result_code, r.diag_final_code, r.bios_version,
                r.battery_health, r.lenovo_case, r.notes]
               + [(res.get(k) or {}).get("r", "") for k in checklist.ITEMS])


@router.get("/reports/reviews.csv")
def reviews_csv(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    return _download(build_view_csv("reviews", REVIEW_COLUMNS, _review_rows(db), view_of(request)), "reviews")


@router.get("/reports/export.zip")
def export_zip(request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    if not crypto.is_unlocked():
        return _locked_response(request)
    view = view_of(request)
    dev_cols = [a.key for a in Device.__mapper__.column_attrs]
    hist_cols = [a.key for a in DeviceHistory.__mapper__.column_attrs]
    all_supplies = db.scalars(SupplyFilter(status="all").query()).all()
    today = date.today().isoformat()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if view == "executive":
            z.writestr("devices.csv", device_summary_csv(db.scalars(select(Device)).all()))
            z.writestr("people.csv", build_view_csv("people", PEOPLE_COLUMNS, _people_rows(db), view))
            z.writestr("device_history.csv", build_view_csv("history", HISTORY_COLUMNS, _history_rows(db), view))
        else:
            devices = ([getattr(d, c) for c in dev_cols] for d in db.scalars(select(Device).order_by(Device.id)))
            history = ([getattr(h, c) for c in hist_cols]
                       for h in db.scalars(select(DeviceHistory).order_by(DeviceHistory.id)))
            people = ([p.id, crypto.decrypt(p.name_enc), crypto.decrypt(p.email_enc), crypto.decrypt(p.employee_id_enc),
                       crypto.decrypt(p.department_enc), p.active, p.created_at]
                      for p in db.scalars(select(Person).order_by(Person.id)))
            z.writestr("devices.csv", build_csv(dev_cols, devices))
            z.writestr("people.csv", build_csv(EXPORT_PEOPLE_COLUMNS, people))
            z.writestr("device_history.csv", build_csv(hist_cols, history))
        z.writestr("device_reviews.csv", build_view_csv("reviews", REVIEW_COLUMNS, _review_rows(db), view))
        z.writestr("supplies.csv", build_view_csv("supplies", SUPPLY_COLUMNS, _supply_rows(all_supplies), view))
        z.writestr("supply_history.csv", build_view_csv("supply_history", SUPPLY_HISTORY_COLUMNS,
                                                        _supply_history_rows(db), view))
        for r in db.scalars(select(GuidelineRelease).order_by(GuidelineRelease.id)):
            z.writestr(f"guideline/IT Purchasing Guideline v{r.version}.docx", r.docx)
        if view == "executive":
            readme = EXECUTIVE_README.format(today=today, cols="\n".join(
                f"{k}: {', '.join(v)}" for k, v in {"devices (summary, one row per category/manufacturer/model; gone statuses not counted)":
                                                   DEVICE_SUMMARY_COLUMNS_OTHER, **EXECUTIVE_COLUMNS}.items()))
        else:
            readme = README.format(today=today, device_cols="  " + ", ".join(dev_cols),
                                   history_cols="  " + ", ".join(hist_cols),
                                   supply_cols="  " + ", ".join(SUPPLY_COLUMNS),
                                   supply_history_cols="  " + ", ".join(SUPPLY_HISTORY_COLUMNS))
        if view != "executive":
            data = export.tables(db)
            for name, header, rows in data:
                z.writestr(f"tables/{name}.csv", build_csv(header, rows))
            z.writestr("data.json", export.to_json(data, datetime.now(timezone.utc)))
        z.writestr("README.txt", readme)
    return _download(buf.getvalue(), "inventory-export", "zip", "application/zip")
