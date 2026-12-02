"""Device pages: list with filters and bulk update, detail with history, new/edit forms.

Every field change goes through app.history.apply_changes; there is no hard delete (use status "Disposed").
Personal data: assigned people are shown by decrypted name on pages only; history keeps "person:<id>".
"""
from datetime import date
from pathlib import Path
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app import adcommands, categories, crypto, site_settings
from app.auth import require_login
from app.db import get_db
from app.filters import DeviceFilter
from app.history import IllegalTransition, apply_changes
from app.lifecycle import allowed_statuses, check_status_change
from app.lenovo import strip_barcode_prefix
from app.models import CATEGORIES, DEFAULT_STATUS, DEVICE_FIELDS, DISPOSITIONS, LEGACY_CATEGORIES, STATUSES, Device, DeviceHistory, DeviceReview, Person, SavedView
from app.web import templates

router = APIRouter()

DATE_FIELDS = {"warranty_start", "warranty_end", "purchase_date"}
INT_FIELDS = {"release_year", "internal_number"}
DECIMAL_FIELDS = {"purchase_cost"}
CHOICE_FIELDS = {"category": CATEGORIES, "status": STATUSES, "disposition": DISPOSITIONS}
# Fields with defaults; not marked manual when a device is created by hand.
DEFAULTED_FIELDS = {"category", "status", "disposition"}
LABELS = {f: f.replace("_", " ").capitalize() for f in DEVICE_FIELDS}
LABELS.update(cpu="CPU", os="OS", po_number="PO number", internal_number="Number", notes="Notes (device page only)")

LIST_COLUMNS = ["internal_number", "serial", "category", "manufacturer", "model", "cpu", "memory", "status", "disposition",
                "location", "warranty_end", "comment"]
SORTABLE = set(LIST_COLUMNS) | {"asset_tag", "release_year", "purchase_date", "id"}
SKIPPED_SHOWN = 20  # refused devices named in the bulk-edit message; the rest are counted
BULK_FIELDS = ["status", "location", "disposition", "category", "manufacturer", "model", "comment"]
# Result of the "Assigned person" form (fixed codes in the URL, never names): (css class, text).
ASSIGN_MESSAGES = {
    "assigned": ("flash", "Device assigned."),
    "created": ("flash", "New person added and the device assigned. Add their email and other details on the person's page."),
    "unassigned": ("flash", "Device unassigned."),
    "ambiguous": ("error", "Several people have that name. Open the person from People and use \"Assign device by serial\"."),
    "refused": ("error", "A device on the disposal path (Pulled for parts, HDD pulled, E-waste, Disposed) cannot be assigned."),
}


def _input_type(field):
    if field in DATE_FIELDS:
        return "date"
    if field in INT_FIELDS or field in DECIMAL_FIELDS:
        return "number"
    return "text"


def _max_len(field):
    return getattr(Device.__table__.c[field].type, "length", None)


def parse_device_form(form, current_category: str | None = None) -> tuple[dict, list[str]]:
    """Turn submitted form values into typed device values. Returns (values, errors).

    current_category: the edited device's category; a legacy one ("Workstation") may be kept as it is."""
    values, errors = {}, []
    for field in DEVICE_FIELDS:
        raw = (form.get(field) or "").strip()
        label = LABELS[field]
        if field == "serial":
            raw = strip_barcode_prefix(raw)  # upper-cases; removes Lenovo barcode "S"/"1S" prefixes
            if not raw:
                errors.append("Serial is required.")
        if field in CHOICE_FIELDS:
            choices = _choices(field, current_category)
            if raw not in choices:
                if raw:
                    errors.append(f"{label}: choose one of the listed values.")
                raw = DEFAULT_STATUS if field == "status" else choices[0]
            values[field] = raw
            continue
        if raw == "":
            values[field] = None
            continue
        if field in DATE_FIELDS:
            try:
                values[field] = date.fromisoformat(raw)
            except ValueError:
                values[field] = raw
                errors.append(f"{label}: use a date like 2026-01-31.")
        elif field in INT_FIELDS:
            try:
                values[field] = int(raw)
                if field == "internal_number" and values[field] < 1:
                    errors.append(f"{label}: must be 1 or more.")
            except ValueError:
                values[field] = raw
                errors.append(f"{label}: must be a whole number.")
        elif field in DECIMAL_FIELDS:
            try:
                v = Decimal(raw.replace(",", ""))
                if not v.is_finite() or v < 0 or v >= Decimal("1e10"):
                    raise InvalidOperation
                values[field] = v.quantize(Decimal("0.01"))
            except InvalidOperation:
                values[field] = raw
                errors.append(f"{label}: must be an amount like 1234.50.")
        else:
            if (n := _max_len(field)) and len(raw) > n:
                errors.append(f"{label}: at most {n} characters.")
            values[field] = raw
    return values, errors


def _choices(field, current_category=None) -> list[str]:
    """Allowed values for a choice field. Legacy categories are not offered, except a device's own current one
    (so editing other fields of a "Workstation" device keeps it until someone picks Desktop or Laptop)."""
    choices = CHOICE_FIELDS[field]
    if field == "category" and current_category in LEGACY_CATEGORIES:
        return choices + [current_category]
    return choices


def _uniqueness_errors(db, values, device_id=None) -> list[str]:
    errors = []
    for field in ("serial", "asset_tag", "internal_number"):
        v = values.get(field)
        if v is None or v == "":
            continue
        s = select(Device.id).where(getattr(Device, field) == v)
        if device_id is not None:
            s = s.where(Device.id != device_id)
        if (other := db.scalar(s)) is not None:
            errors.append(f'{LABELS[field]} "{v}" is already used by device #{other}.')
    return errors


def _get_device(db, device_id: int) -> Device:
    d = db.get(Device, device_id)
    if d is None:
        raise HTTPException(404, "Device not found")
    return d


def _distinct(db, col):
    return list(db.scalars(select(col).where(col.is_not(None), col != "").distinct().order_by(col)))


def _form_page(request, db, device, values, errors, status_code=200):
    return templates.TemplateResponse(request, "devices/form.html", {
        "device": device, "values": values, "errors": errors, "fields": DEVICE_FIELDS, "labels": LABELS,
        "input_type": _input_type,
        "choices": CHOICE_FIELDS | {"category": _choices("category", device.category if device else None),
                                    # an existing device offers only the statuses it may move to (app.lifecycle)
                                    "status": allowed_statuses(device.status) if device else STATUSES},
        "locations": _distinct(db, Device.location), "manufacturers": _distinct(db, Device.manufacturer),
    }, status_code=status_code)


def _views(db):
    return list(db.scalars(select(SavedView).order_by(SavedView.name)))


def _view_query(params: dict) -> str:
    """The part of a list URL a view stores: filter fields plus sort."""
    keep = {k: v for k, v in params.items() if k in DeviceFilter.__dataclass_fields__ or k in ("sort", "dir")}
    return urlencode(keep)


@router.get("/devices")
def list_devices(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    views = _views(db)
    if not request.query_params:  # plain /devices opens the default view, if one is set
        if default := next((v for v in views if v.is_default), None):
            return RedirectResponse(f"/devices?{default.query}&view={default.id}" if default.query
                                    else f"/devices?view={default.id}", status_code=303)
    flt = DeviceFilter.from_params(request.query_params)
    sort = request.query_params.get("sort", "")
    sort = sort if sort in SORTABLE else "id"
    direction = "desc" if request.query_params.get("dir") == "desc" else "asc"
    col = getattr(Device, sort)
    q = (flt.query().order_by(None).order_by(col.desc() if direction == "desc" else col.asc(), Device.id)
         .options(selectinload(Device.assigned_person)))
    devices = list(db.scalars(q))
    params = flt.as_params()

    def sort_url(field):
        d = "desc" if field == sort and direction == "asc" else "asc"
        return "/devices?" + urlencode({**params, "sort": field, "dir": d})

    current = "/devices?" + urlencode({**params, "sort": sort, "dir": direction})
    return templates.TemplateResponse(request, "devices/list.html", {
        "devices": devices, "flt": flt, "sort": sort, "dir": direction, "columns": LIST_COLUMNS, "labels": LABELS,
        "sort_url": sort_url, "export_url": "/reports/devices.csv" + ("?" + urlencode(params) if params else ""),
        "manufacturers": _distinct(db, Device.manufacturer), "locations": _distinct(db, Device.location),
        "category_options": categories.filter_options(db),
        "current_url": current, "updated": request.query_params.get("updated", ""),
        "refused": request.query_params.get("refused", "") if request.query_params.get("refused", "").isdigit() else "",
        **_skipped_devices(db, request.query_params),
        # No JavaScript (CSP), so "Select all" reloads the list with every box ticked.
        "select_all": request.query_params.get("select") == "all", "select_all_url": current + "&select=all",
        "views": views, "view": request.query_params.get("view", ""), "view_query": _view_query({**params, "sort": sort, "dir": direction}),
    })


@router.get("/devices/new")
def new_device(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    values = {f: None for f in DEVICE_FIELDS} | {"category": CATEGORIES[0], "status": DEFAULT_STATUS, "disposition": ""}
    return _form_page(request, db, None, values, [])


@router.post("/devices")
async def create_device(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    values, errors = parse_device_form(await request.form())
    if not errors:
        errors = _uniqueness_errors(db, values)
    if errors:
        return _form_page(request, db, None, values, errors, 400)
    d = Device(**values)
    d.manual_fields = sorted(f for f, v in values.items()
                             if v not in (None, "") and f != "serial" and f not in DEFAULTED_FIELDS)
    db.add(d)
    try:
        db.flush()
        db.add(DeviceHistory(device_id=d.id, actor=user, field="created", new_value=d.serial))
        db.commit()
    except IntegrityError:
        db.rollback()
        return _form_page(request, db, None, values, ["Serial, asset tag or number is already in use."], 400)
    return RedirectResponse(f"/devices/{d.id}?saved=1", status_code=303)


@router.post("/devices/bulk")
async def bulk_update(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    back = form.get("back") or "/devices"
    if not back.startswith("/devices") or back.startswith("//"):
        back = "/devices"
    back = back.replace("&select=all", "")
    ids = {int(raw) for raw in form.getlist("ids") if str(raw).isdigit()}
    changes = {}
    for field in BULK_FIELDS:
        raw = (form.get(field) or "").strip()
        if not raw:
            continue  # empty = leave unchanged
        if field == "disposition" and raw == "__clear__":
            changes[field] = ""
        elif field in CHOICE_FIELDS and raw not in CHOICE_FIELDS[field]:
            raise HTTPException(400, f"Invalid {field}")
        elif field in ("location", "manufacturer", "model", "comment") and len(raw) > _max_len(field):
            raise HTTPException(400, f"{LABELS[field]} too long")
        else:
            changes[field] = raw
    count = refused = 0
    skipped = []
    if ids and changes:
        for d in db.scalars(select(Device).where(Device.id.in_(ids))):
            try:
                if apply_changes(db, d, changes, actor=user, manual=True):
                    count += 1
            except IllegalTransition:
                refused += 1  # this device keeps all its values; the others are still updated
                skipped.append(d.id)
        db.commit()
    sep = "&" if "?" in back else "?"
    extra = ""
    if refused:
        extra = f"&refused={refused}&skipped={','.join(str(i) for i in sorted(skipped)[:SKIPPED_SHOWN])}"
        if "status" in changes:
            extra += "&to=" + quote(changes["status"], safe="")
    return RedirectResponse(f"{back}{sep}updated={count}" + extra, status_code=303)


def _skipped_devices(db, params):
    """Devices a bulk edit refused, from the redirect's `skipped` ids: [(identifier, short reason)] plus how many more."""
    ids = [int(i) for i in params.get("skipped", "").split(",") if i.isdigit()][:SKIPPED_SHOWN]
    refused = params.get("refused", "")
    if not ids:
        return {"skipped": [], "refused_more": 0}
    rows = []
    to = params.get("to", "")
    for d in db.scalars(select(Device).where(Device.id.in_(ids)).order_by(Device.id)):
        reason = ""
        try:
            check_status_change(d.status, to, d.assigned_person_id is not None)
        except IllegalTransition as e:
            reason = str(e)
        rows.append((d.serial, reason))
    more = int(refused) - len(rows) if refused.isdigit() else 0
    return {"skipped": rows, "refused_more": max(more, 0)}


def support_links(d: Device) -> list[tuple[str, str]]:
    """Links to the manufacturer's support page for this device, most direct first."""
    maker = (d.manufacturer or "").lower()
    serial = quote(d.serial, safe="")
    if "lenovo" in maker or (not maker and d.lookup_source == "lenovo"):
        links = []
        if d.vendor_product_id:  # product path from the last Lenovo lookup
            links.append(("Lenovo support page for this device",
                          "https://pcsupport.lenovo.com/us/en/products/" + quote(d.vendor_product_id.lower(), safe="/")))
        return links + [("Lenovo warranty lookup", "https://pcsupport.lenovo.com/us/en/warrantylookup"),
                        ("Lenovo parts lookup", "https://support.lenovo.com/parts-lookup")]
    if "dell" in maker:
        return [("Dell support page for this service tag",
                 f"https://www.dell.com/support/home/en-us/product-support/servicetag/{serial}/overview")]
    if maker.startswith("hp") or "hewlett" in maker:
        return [("HP warranty check", "https://support.hp.com/us-en/check-warranty")]
    if "asus" in maker:
        return [("ASUS warranty check", "https://www.asus.com/support/warranty-status-inquiry/")]
    return []


@router.post("/devices/{device_id}/comment")
async def save_comment(device_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Quick edit from the device page: comment (shown in the list) and notes (device page only)."""
    d = _get_device(db, device_id)
    form = await request.form()
    comment = (form.get("comment") or "").strip()
    if len(comment) > _max_len("comment"):
        raise HTTPException(400, "Comment too long")
    apply_changes(db, d, {"comment": comment or None, "notes": (form.get("notes") or "").strip() or None},
                  actor=user, manual=True)
    db.commit()
    return RedirectResponse(f"/devices/{d.id}?saved=1#comment", status_code=303)


@router.get("/devices/{device_id}")
def device_detail(device_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    d = _get_device(db, device_id)
    history = list(db.scalars(select(DeviceHistory).where(DeviceHistory.device_id == d.id)
                              .order_by(DeviceHistory.id.desc())))
    people = []
    if crypto.is_unlocked():
        people = sorted(((p.id, crypto.decrypt(p.name_enc))
                         for p in db.scalars(select(Person).where(Person.active.is_(True)))),
                        key=lambda t: t[1].lower())
    site = site_settings.get_all(db)
    return templates.TemplateResponse(request, "devices/detail.html", {
        "device": d, "fields": DEVICE_FIELDS, "labels": LABELS, "history": history, "people": people,
        "manual": set(d.manual_fields or []), "saved": request.query_params.get("saved") == "1",
        "support_links": support_links(d),
        "ad_commands": adcommands.ad_commands(
            d.category, d.serial,
            crypto.decrypt(d.assigned_person.name_enc) if d.assigned_person and crypto.is_unlocked() else None,
            script=site["ad_script_path"], marker=site["ad_description_marker"]),
        "ad_delete_label": adcommands.DELETE_LABEL, "ad_delete_warning": adcommands.DELETE_WARNING,
        "is_workstation": d.category in adcommands.WORKSTATION_CATEGORIES,
        "assign_msg": ASSIGN_MESSAGES.get(request.query_params.get("assign", "")),
        "last_review": db.scalar(select(DeviceReview).where(DeviceReview.device_id == d.id).order_by(DeviceReview.id.desc())),
    })


@router.get("/devices/{device_id}/edit")
def edit_device(device_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    d = _get_device(db, device_id)
    return _form_page(request, db, d, {f: getattr(d, f) for f in DEVICE_FIELDS}, [])


@router.post("/devices/{device_id}")
async def update_device(device_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    d = _get_device(db, device_id)
    values, errors = parse_device_form(await request.form(), current_category=d.category)
    if values.get("internal_number") is None:
        values["internal_number"] = d.internal_number  # an empty Number box keeps the number; it is never cleared
    if not errors:
        errors = _uniqueness_errors(db, values, device_id=d.id)
    if errors:
        return _form_page(request, db, d, values, errors, 400)
    try:
        apply_changes(db, d, values, actor=user, manual=True)
    except IllegalTransition as e:
        return _form_page(request, db, d, values, [str(e)], 400)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _form_page(request, db, d, values, ["Serial, asset tag or number is already in use."], 400)
    return RedirectResponse(f"/devices/{d.id}?saved=1", status_code=303)


@router.post("/devices/{device_id}/unlock-field")
async def unlock_field(device_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    d = _get_device(db, device_id)
    field = ((await request.form()).get("field") or "").strip()
    if field not in DEVICE_FIELDS:
        raise HTTPException(400, "Unknown field")
    if field in (d.manual_fields or []):
        d.manual_fields = [f for f in d.manual_fields if f != field]
        db.add(DeviceHistory(device_id=d.id, actor=user, field="manual_unlock", new_value=field))
        db.commit()
    return RedirectResponse(f"/devices/{d.id}", status_code=303)


@router.get("/static/select.js")
def select_js(user: str = Depends(require_login)):
    """Shift-click range selection for the device list (served behind the login, like every page)."""
    return Response((Path(__file__).parent.parent / "static" / "select.js").read_text(),
                    media_type="text/javascript", headers={"Cache-Control": "no-store"})


@router.get("/static/copy.js")
def copy_js(user: str = Depends(require_login)):
    """Copy-to-clipboard buttons on the device page (served behind the login, like every page)."""
    return Response((Path(__file__).parent.parent / "static" / "copy.js").read_text(),
                    media_type="text/javascript", headers={"Cache-Control": "no-store"})


@router.get("/static/upc-label.js")
def upc_label_js(user: str = Depends(require_login)):
    """Barcode label autosave on the supply item page (served behind the login, like every page)."""
    return Response((Path(__file__).parent.parent / "static" / "upc-label.js").read_text(),
                    media_type="text/javascript", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- saved views

@router.post("/views")
async def save_view(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    name = (form.get("name") or "").strip()[:80]
    query = _view_query(dict(parse_qsl(form.get("query") or "")))
    if not name:
        return RedirectResponse(f"/devices?{query}&view_error=name", status_code=303)
    view = db.scalar(select(SavedView).where(SavedView.name == name))
    if view is None:  # saving under an existing name replaces that view's filter
        view = SavedView(name=name)
        db.add(view)
    view.query = query
    if form.get("is_default"):
        for v in _views(db):
            v.is_default = False
        view.is_default = True
    db.commit()
    return RedirectResponse(f"/devices?{query}&view={view.id}" if query else f"/devices?view={view.id}", status_code=303)


@router.post("/views/{view_id}/default")
def default_view(view_id: int, db=Depends(get_db), user: str = Depends(require_login)):
    target = db.get(SavedView, view_id)
    if target is None:
        raise HTTPException(404, "View not found")
    turn_on = not target.is_default
    for v in _views(db):
        v.is_default = False
    target.is_default = turn_on
    db.commit()
    return RedirectResponse("/devices?view=all#views", status_code=303)


@router.post("/views/{view_id}/delete")
def delete_view(view_id: int, db=Depends(get_db), user: str = Depends(require_login)):
    if (v := db.get(SavedView, view_id)) is not None:
        db.delete(v)
        db.commit()
    return RedirectResponse("/devices?view=all#views", status_code=303)
