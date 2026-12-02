"""Mass import (pasted/scanned serials, CSV) and Lenovo lookups.

Routes: GET /scan, POST /scan, POST /scan/status, GET /imports, GET /imports/pending, POST /imports/serials, POST /imports/csv, GET /imports/template.csv,
GET /imports/pending, POST /imports/lookup-pending, POST /devices/{id}/lookup.
Error messages name rows and fields only, never cell values.
"""
import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from app import config, lenovo
from app.auth import require_login
from app.db import get_db
from app.categories import resolve_category
from app.history import IllegalTransition, apply_changes
from app.lifecycle import PENDING_LOOKUP_STATES
from app.models import (CATEGORIES, DEVICE_FIELDS, DISPOSITIONS, LEGACY_CATEGORIES, STATUSES, UNCLASSIFIED_COMPUTER,
                        Device, DeviceHistory)
from app.web import templates

router = APIRouter(dependencies=[Depends(require_login)])

MAX_CSV_BYTES = 10 * 1024 * 1024
DATE_FIELDS = {"warranty_start", "warranty_end", "purchase_date"}
INT_FIELDS = {"release_year", "internal_number"}
DECIMAL_FIELDS = {"purchase_cost"}
CHOICES = {"category": CATEGORIES, "status": STATUSES, "disposition": DISPOSITIONS}
# Old CSVs may still say "Workstation": accepted, then made Laptop/Desktop from the row's model where possible
# (app.categories.resolve_category); otherwise the device stays "Workstation" (unclassified computer).
ACCEPTED = {"category": CATEGORIES + LEGACY_CATEGORIES}


# Status given to devices created on the Scan page / by the serial import. The choice is kept in a cookie (just the
# status name) so a batch keeps it across scans. The first entry is the default (= behavior before the choice).
SCAN_NEW_STATUSES = ["Needs review", "New", "Deployed"]
# Field audit: scanning a device already in the inventory with one of these chosen sets that status (when the
# lifecycle allows it). With any other choice, existing devices are left unchanged.
SCAN_SETS_EXISTING = {"Deployed"}
IMPORT_NEW_STATUSES = ["In stock", "Needs review", "New"]
SCAN_COOKIE, IMPORT_COOKIE = "scan_new_status", "import_new_status"

# Device type chosen on the Scan page for every serial scanned (kept in a cookie like the status). Each type is the
# values a new device gets. The first is the default (= behavior before the choice): an unclassified computer whose
# Lenovo lookup runs later. Other types set a category and manufacturer, so the Lenovo lookup skips them
# (_pending_where only takes Lenovo or unknown makes).
SCAN_TYPES = {
    "Computer": {"category": UNCLASSIFIED_COMPUTER},
    "iPad": {"category": "Tablet", "manufacturer": "Apple"},
}
TYPE_COOKIE = "scan_device_type"


def _scan_type(value: str | None) -> str:
    return value if value in SCAN_TYPES else next(iter(SCAN_TYPES))


def _new_status(value: str | None, allowed: list[str]) -> str:
    return value if value in allowed else allowed[0]


def _remember(resp, cookie: str, status: str):
    resp.set_cookie(cookie, status, httponly=True, samesite="strict", path="/")  # browser session only
    return resp


def _render(request, name, **ctx):
    ctx.setdefault("lookup_enabled", config.LENOVO_LOOKUP)
    ctx.setdefault("fields", DEVICE_FIELDS)
    return templates.TemplateResponse(request, f"imports/{name}", ctx)


def _new_device(db, serial: str, actor: str, extra: dict | None = None) -> Device:
    device = Device(manual_fields=[])
    # Category "Workstation" = a computer whose form factor is not known yet; the Lenovo lookup sets Laptop/Desktop.
    apply_changes(db, device, {"serial": serial, "category": UNCLASSIFIED_COMPUTER, "status": "In stock",
                               "disposition": "", **(extra or {})}, actor=actor)
    db.add(device)
    db.flush()
    db.add(DeviceHistory(device_id=device.id, actor=actor, field="created", old_value=None, new_value=serial))
    return device


def _is_lenovo_or_unknown(d: Device) -> bool:
    return (d.manufacturer or "").strip().lower() in ("", "lenovo")


def _pending_where():
    """Devices whose Lenovo lookup failed or never ran, and that are Lenovo or of unknown make."""
    return (Device.lookup_state.in_([s.value for s in PENDING_LOOKUP_STATES]),
            or_(Device.manufacturer.is_(None), Device.manufacturer == "", Device.manufacturer.ilike("lenovo")))


def _pending_count(db) -> int:
    return len(db.scalars(select(Device.id).where(*_pending_where())).all())


@router.get("/imports")
def imports_page(request: Request, db=Depends(get_db)):
    return _render_index(request, pending=_pending_count(db))


def _render_index(request, **ctx):
    ctx.setdefault("new_statuses", IMPORT_NEW_STATUSES)
    ctx.setdefault("new_status", _new_status(request.cookies.get(IMPORT_COOKIE), IMPORT_NEW_STATUSES))
    return _render(request, "index.html", **ctx)


# ---------------------------------------------------------------- scan

# Scan page: a barcode scanner types the serial and presses Enter; the device is added at once so its internal
# number is final and can go on the label. New devices start as "Needs review" or "New" (chosen once per batch,
# remembered in a cookie); devices already in the inventory are not changed, except with "Deployed" chosen (field audit: they are set to Deployed). Lenovo lookups run later
# (Import page, "look up pending").
@router.get("/scan")
def scan_page(request: Request, d: int | None = None, new: int = 0, r: str = "", db=Depends(get_db)):
    device = db.get(Device, d) if d else None
    recent = db.execute(select(DeviceHistory.at, Device).join(Device, Device.id == DeviceHistory.device_id)
                        .where(DeviceHistory.field == "created", DeviceHistory.actor == "scan")
                        .order_by(DeviceHistory.id.desc()).limit(15)).all()
    return _render(request, "scan.html", pending=_pending_count(db), device=device, new=bool(new), recent=recent,
                   result=r if r in ("moved", "same", "blocked") else "",
                   error=request.query_params.get("error"), new_statuses=SCAN_NEW_STATUSES,
                   new_status=_new_status(request.cookies.get(SCAN_COOKIE), SCAN_NEW_STATUSES),
                   scan_types=list(SCAN_TYPES), scan_type=_scan_type(request.cookies.get(TYPE_COOKIE)))


@router.post("/scan/status")
def scan_status(new_status: str = Form("")):
    """Pick the status for the next scans; back to the scan box (autofocus) so scanning goes on."""
    return _remember(RedirectResponse("/scan", status_code=303), SCAN_COOKIE,
                     _new_status(new_status, SCAN_NEW_STATUSES))


@router.post("/scan/type")
def scan_type_choice(scan_type: str = Form("")):
    """Pick the device type for the next scans; back to the scan box."""
    return _remember(RedirectResponse("/scan", status_code=303), TYPE_COOKIE, _scan_type(scan_type))


@router.post("/scan")
def scan(request: Request, serial: str = Form(""), new_status: str = Form(""), scan_type: str = Form(""),
         db=Depends(get_db)):
    status = _new_status(new_status or request.cookies.get(SCAN_COOKIE), SCAN_NEW_STATUSES)
    kind = _scan_type(scan_type or request.cookies.get(TYPE_COOKIE))
    def keep(resp):
        return _remember(_remember(resp, SCAN_COOKIE, status), TYPE_COOKIE, kind)
    parsed = lenovo.parse_serials(serial)
    if len(parsed) != 1:
        return keep(RedirectResponse("/scan?error=" + ("none" if not parsed else "many"), status_code=303))
    s = parsed[0]
    d = db.scalar(select(Device).where(Device.serial == s))
    new = d is None
    if new:
        d = _new_device(db, s, actor="scan", extra={"status": status} | SCAN_TYPES[kind])
        db.commit()
        return keep(RedirectResponse(f"/scan?d={d.id}&new=1", status_code=303))
    outcome = ""
    if status in SCAN_SETS_EXISTING:
        if d.status == status:
            outcome = "&r=same"
        else:
            try:
                apply_changes(db, d, {"status": status}, actor="scan")
                db.commit()
                outcome = "&r=moved"
            except IllegalTransition:
                db.rollback()
                outcome = "&r=blocked"
    return keep(RedirectResponse(f"/scan?d={d.id}&new=0{outcome}", status_code=303))


# ---------------------------------------------------------------- serials

@router.post("/imports/serials")
def import_serials(request: Request, serials: str = Form(""), refresh_existing: str = Form(""),
                   new_status: str = Form(""), db=Depends(get_db)):
    status_for_new = _new_status(new_status, IMPORT_NEW_STATUSES)
    parsed = lenovo.parse_serials(serials)
    if not parsed:
        return _render_index(request, pending=_pending_count(db), new_status=status_for_new,
                             error="No serial numbers found in the text.")
    existing = {d.serial: d for d in db.scalars(select(Device).where(Device.serial.in_(parsed)))}
    rows, to_lookup = [], []
    for s in parsed:
        if s in existing:
            d, action = existing[s], "existing"
            if refresh_existing:
                to_lookup.append(d)
        else:
            d, action = _new_device(db, s, actor="import", extra={"status": status_for_new}), "created"
            to_lookup.append(d)
        rows.append({"device": d, "serial": s, "action": action})
    status = lenovo.lookup_devices(db, to_lookup)
    db.commit()
    for r in rows:
        r["lookup"] = status.get(r["device"].id, "")
    created = sum(r["action"] == "created" for r in rows)
    resp = _render(request, "result.html", title="Serial import", rows=rows,
                   summary=f"{created} created, {len(rows) - created} already existed."
                           + (f" New devices have status \"{status_for_new}\"." if created else ""))
    return _remember(resp, IMPORT_COOKIE, status_for_new)


# ---------------------------------------------------------------- CSV

def _norm_header(h: str) -> str:
    return (h or "").strip().lower().replace(" ", "_").replace("-", "_")


def _parse_date(v: str) -> date:
    try:
        return date.fromisoformat(v)
    except ValueError:
        pass
    try:
        return datetime.strptime(v, "%m/%d/%Y").date()
    except ValueError:
        raise ValueError("is not a valid date (use YYYY-MM-DD or M/D/YYYY)") from None


def _convert(field: str, v: str):
    """CSV cell -> typed value. Raises ValueError with a message that does not echo the value."""
    if field in DATE_FIELDS:
        return _parse_date(v)
    if field in INT_FIELDS:
        try:
            return int(v)
        except ValueError:
            raise ValueError("must be a whole number") from None
    if field in DECIMAL_FIELDS:
        try:
            d = Decimal(v.replace("$", "").replace(",", "").strip())
        except InvalidOperation:
            raise ValueError("must be a number") from None
        if not d.is_finite() or abs(d) >= Decimal("1e10"):
            raise ValueError("must be a number")
        return d.quantize(Decimal("0.01"))
    if field in CHOICES:
        for c in ACCEPTED.get(field, CHOICES[field]):
            if c.lower() == v.lower():
                return c
        raise ValueError("must be one of: " + ", ".join(c for c in CHOICES[field] if c))
    if field == "serial":
        v = lenovo.strip_barcode_prefix(v)  # upper-cases; removes Lenovo barcode "S"/"1S" prefixes
    length = getattr(Device.__table__.c[field].type, "length", None)
    if length and len(v) > length:
        raise ValueError(f"is longer than {length} characters")
    return v


@router.get("/imports/template.csv")
def csv_template():
    buf = io.StringIO()
    csv.writer(buf).writerow(DEVICE_FIELDS)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="device-import-template.csv"'})


@router.post("/imports/csv")
async def import_csv_upload(request: Request, file: UploadFile = File(...), lookup: str = Form(""),
                            db=Depends(get_db)):
    raw = await file.read(MAX_CSV_BYTES + 1)
    # DB work and network lookups are blocking: run them in a worker thread.
    return await run_in_threadpool(import_csv, request, raw, bool(lookup), db)


def import_csv(request, raw: bytes, do_lookup: bool, db):
    def fail(msg):
        return _render_index(request, pending=_pending_count(db), error=msg)

    if len(raw) > MAX_CSV_BYTES:
        return fail("CSV file is too large (max 10 MB).")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return fail("CSV file must be UTF-8 encoded.")
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
    except csv.Error:
        return fail("CSV file could not be read.")
    if not header:
        return fail("CSV file is empty.")
    columns = [_norm_header(h) for h in header]
    if "serial" not in columns:
        return fail("CSV needs a 'serial' column. Download the template for the column names.")
    dupes = sorted({c for c in columns if c in DEVICE_FIELDS and columns.count(c) > 1})
    if dupes:
        return fail("Column appears more than once: " + ", ".join(dupes))
    ignored = sorted({c for c in columns if c and c not in DEVICE_FIELDS})

    errors, rows, touched = [], [], []
    seen_serials: set[str] = set()
    claimed: dict[tuple, str] = {}   # (field, value) -> serial, for unique fields within this file
    line_no = 1
    while True:
        try:
            cells = next(reader)
        except StopIteration:
            break
        except csv.Error:
            errors.append({"row": line_no + 1, "message": "row could not be read; import stopped here"})
            break
        line_no += 1
        if not any(c.strip() for c in cells):
            continue
        values, row_errors = {}, []
        for col, cell in zip(columns, cells):
            if col not in DEVICE_FIELDS:
                continue
            cell = cell.strip()
            if cell == "":
                continue  # empty cell = leave the field as it is
            try:
                values[col] = _convert(col, cell)
            except ValueError as e:
                row_errors.append(f"{col} {e}")
        serial = values.pop("serial", None)
        if not serial:
            row_errors.insert(0, "serial is missing")
        elif serial in seen_serials:
            row_errors.insert(0, "serial appears more than once in the file")
        if row_errors:
            errors.append({"row": line_no, "message": "; ".join(row_errors)})
            continue
        device = db.scalar(select(Device).where(Device.serial == serial))
        clash = None
        for field in ("asset_tag", "internal_number"):
            v = values.get(field)
            if v is None:
                continue
            other = db.scalar(select(Device).where(getattr(Device, field) == v))
            if (other is not None and other is not device) or claimed.get((field, v), serial) != serial:
                clash = field
                break
        if clash:
            errors.append({"row": line_no, "message": f"{clash} is already used by another device"})
            continue
        for field in ("asset_tag", "internal_number"):
            if values.get(field) is not None:
                claimed[(field, values[field])] = serial
        seen_serials.add(serial)
        if values.get("category") in LEGACY_CATEGORIES:
            values["category"] = resolve_category(
                values["category"], values.get("model") or (device.model if device else None),
                values.get("manufacturer") or (device.manufacturer if device else None))
        if device is None:
            device = _new_device(db, serial, actor="import", extra=values)
            action = "created"
        else:
            try:
                changed = apply_changes(db, device, values, actor="import", manual=False)
            except IllegalTransition as e:
                errors.append({"row": line_no, "message": str(e)})
                continue
            action = "updated" if changed else "unchanged"
        db.flush()
        rows.append({"device": device, "serial": serial, "action": action, "row": line_no})
        touched.append(device)

    status = {}
    if do_lookup:
        status = lenovo.lookup_devices(db, [d for d in touched if _is_lenovo_or_unknown(d)])
    db.commit()
    for r in rows:
        r["lookup"] = status.get(r["device"].id, "")
    created = sum(r["action"] == "created" for r in rows)
    updated = sum(r["action"] == "updated" for r in rows)
    summary = (f"{created} created, {updated} updated, {len(rows) - created - updated} unchanged, "
               f"{len(errors)} rows with errors.")
    return _render(request, "result.html", title="CSV import", rows=rows, errors=errors, summary=summary,
                   ignored=ignored)


# ---------------------------------------------------------------- lookups

@router.get("/imports/pending")
def pending_page(request: Request, done: int | None = None, ok: int = 0, db=Depends(get_db)):
    devices = list(db.scalars(select(Device).where(*_pending_where()).order_by(Device.id)))
    summary = f"{done} pending devices, {ok} looked up successfully." if done is not None else None
    return _render(request, "pending.html", devices=devices, pending=len(devices), summary=summary)


@router.post("/imports/lookup-pending")
def lookup_pending(db=Depends(get_db)):
    devices = list(db.scalars(select(Device).where(*_pending_where()).order_by(Device.id)))
    status = lenovo.lookup_devices(db, devices)
    db.commit()
    ok = sum(status.get(d.id, "") == "ok" for d in devices)
    return RedirectResponse(f"/imports/pending?done={len(devices)}&ok={ok}", status_code=303)


@router.post("/devices/{device_id}/lookup")
def lookup_one(device_id: int, db=Depends(get_db)):
    device = db.get(Device, device_id)
    if device is None:
        raise HTTPException(404, "Device not found")
    lenovo.lookup_devices(db, [device])
    db.commit()
    return RedirectResponse(f"/devices/{device_id}", status_code=303)
