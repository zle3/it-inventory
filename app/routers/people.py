"""People (encrypted personal data) and device assignment.

Privacy: Person fields are only ever stored encrypted (app.crypto). Search and sorting happen in Python
after decrypting. Names, emails, employee ids and departments never go into URLs, history rows, logs or
error messages; redirects carry only numeric ids and fixed message codes.
"""
import csv
import io
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from fastapi.routing import APIRoute
from sqlalchemy import func, select

from app import crypto
from app.auth import require_login
from app.db import get_db
from app.history import IllegalTransition, apply_changes, record_assignment
from app.lifecycle import DeviceStatus, is_gone
from app.models import Device, Person
from app.web import templates

PERSON_FIELDS = ["name", "email", "employee_id", "department"]

MESSAGES = {
    "created": "Person added.",
    "saved": "Changes saved.",
    "activated": "Person marked active.",
    "deactivated": "Person marked inactive.",
    "assigned": "Device assigned.",
    "unassigned": "Device unassigned.",
}


class LockedAwareRoute(APIRoute):
    """Turns app.crypto.LockedError into a friendly 423 page instead of a traceback."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except crypto.LockedError:
                return templates.TemplateResponse(request, "people/locked.html", {}, status_code=423)

        return wrapped


router = APIRouter(route_class=LockedAwareRoute)


def _decrypted(p: Person) -> dict:
    return {
        "id": p.id,
        "name": crypto.decrypt(p.name_enc),
        "email": crypto.decrypt(p.email_enc),
        "employee_id": crypto.decrypt(p.employee_id_enc),
        "department": crypto.decrypt(p.department_enc),
        "active": p.active,
    }


def _clean(v: str | None) -> str:
    return (v or "").strip()


def _device_counts(db) -> dict[int, int]:
    rows = db.execute(select(Device.assigned_person_id, func.count(Device.id))
                      .where(Device.assigned_person_id.is_not(None))
                      .group_by(Device.assigned_person_id))
    return {pid: n for pid, n in rows}


def _render_list(request, db, q: str, show_inactive: bool):
    q = _clean(q)
    counts = _device_counts(db)
    people = []
    for p in db.scalars(select(Person)):
        if not show_inactive and not p.active:
            continue
        d = _decrypted(p)
        if q:
            needle = q.casefold()
            if not any(needle in d[f].casefold() for f in PERSON_FIELDS):
                continue
        d["devices"] = counts.get(p.id, 0)
        people.append(d)
    people.sort(key=lambda d: (d["name"].casefold(), d["id"]))
    return templates.TemplateResponse(request, "people/list.html",
                                      {"people": people, "q": q, "show_inactive": show_inactive})


@router.get("/people")
def list_people(request: Request, q: str = "", inactive: str = "", db=Depends(get_db),
                user: str = Depends(require_login)):
    return _render_list(request, db, q, bool(inactive))


@router.post("/people/search")
def search_people(request: Request, q: str = Form(""), inactive: str = Form(""), db=Depends(get_db),
                  user: str = Depends(require_login)):
    """Same as GET /people?q=, but the search text stays out of the URL (and so out of access logs)."""
    return _render_list(request, db, q, bool(inactive))


@router.get("/people/new")
def new_person(request: Request, user: str = Depends(require_login)):
    return templates.TemplateResponse(request, "people/new.html", {"form": {}, "error": None})


@router.post("/people")
def create_person(request: Request, name: str = Form(""), email: str = Form(""), employee_id: str = Form(""),
                  department: str = Form(""), db=Depends(get_db), user: str = Depends(require_login)):
    form = {"name": _clean(name), "email": _clean(email), "employee_id": _clean(employee_id),
            "department": _clean(department)}
    if not form["name"]:
        return templates.TemplateResponse(request, "people/new.html", {"form": form, "error": "Name is required."},
                                          status_code=400)
    p = Person(**{f"{k}_enc": crypto.encrypt(v) for k, v in form.items()}, active=True)
    db.add(p)
    db.commit()
    return RedirectResponse(f"/people/{p.id}?msg=created", status_code=303)


def _assigned_devices(db, person_id: int):
    return list(db.scalars(select(Device).where(Device.assigned_person_id == person_id).order_by(Device.id)))


def _render_detail(request, db, p: Person, error: str | None = None, msg: str = "", status: int = 200, form=None):
    devices = _assigned_devices(db, p.id)
    person = _decrypted(p)
    ctx = {"person": person, "form": form or person, "devices": devices, "error": error,
           "message": MESSAGES.get(msg), "warn_inactive": (not p.active) and bool(devices)}
    return templates.TemplateResponse(request, "people/detail.html", ctx, status_code=status)


def _not_found(request):
    return templates.TemplateResponse(request, "people/not_found.html", {}, status_code=404)


@router.get("/people/{person_id}")
def person_detail(request: Request, person_id: int, msg: str = "", db=Depends(get_db),
                  user: str = Depends(require_login)):
    p = db.get(Person, person_id)
    if p is None:
        return _not_found(request)
    return _render_detail(request, db, p, msg=msg)


@router.post("/people/import")
async def import_people(request: Request, file: UploadFile = File(...), db=Depends(get_db),
                        user: str = Depends(require_login)):
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    created, skipped, errors = 0, 0, []
    if not rows:
        errors.append("The file is empty.")
    else:
        header = [h.strip().lstrip("﻿").casefold().replace(" ", "_").replace("-", "_") for h in rows[0]]
        if "name" not in header:
            errors.append("Header must include a 'name' column (columns: name,email,employee_id,department).")
        else:
            idx = {f: header.index(f) for f in PERSON_FIELDS if f in header}
            # Existing identifiers, compared after decrypting.
            emails, emp_ids = set(), set()
            for p in db.scalars(select(Person)):
                if e := crypto.decrypt(p.email_enc).casefold():
                    emails.add(e)
                if i := crypto.decrypt(p.employee_id_enc).casefold():
                    emp_ids.add(i)
            for line_no, row in enumerate(rows[1:], start=2):
                if not any(c.strip() for c in row):
                    continue
                vals = {f: (row[i].strip() if i < len(row) else "") for f, i in idx.items()}
                for f in PERSON_FIELDS:
                    vals.setdefault(f, "")
                if not vals["name"]:
                    errors.append(f"Row {line_no}: name is missing; row skipped.")
                    continue
                e, i = vals["email"].casefold(), vals["employee_id"].casefold()
                if (e and e in emails) or (i and i in emp_ids):
                    skipped += 1
                    errors.append(f"Row {line_no}: duplicate email or employee id; row skipped.")
                    continue
                db.add(Person(**{f"{k}_enc": crypto.encrypt(v) for k, v in vals.items()}, active=True))
                if e:
                    emails.add(e)
                if i:
                    emp_ids.add(i)
                created += 1
            db.commit()
    return templates.TemplateResponse(request, "people/import_result.html",
                                      {"created": created, "skipped": skipped, "errors": errors},
                                      status_code=200 if created or not errors else 400)


@router.post("/people/{person_id}")
def update_person(request: Request, person_id: int, name: str = Form(""), email: str = Form(""),
                  employee_id: str = Form(""), department: str = Form(""), db=Depends(get_db),
                  user: str = Depends(require_login)):
    p = db.get(Person, person_id)
    if p is None:
        return _not_found(request)
    form = {"id": p.id, "name": _clean(name), "email": _clean(email), "employee_id": _clean(employee_id),
            "department": _clean(department), "active": p.active}
    if not form["name"]:
        return _render_detail(request, db, p, error="Name is required.", status=400, form=form)
    for k in PERSON_FIELDS:
        setattr(p, f"{k}_enc", crypto.encrypt(form[k]))
    db.commit()
    return RedirectResponse(f"/people/{p.id}?msg=saved", status_code=303)


@router.post("/people/{person_id}/active")
def set_active(request: Request, person_id: int, active: str = Form(""), db=Depends(get_db),
               user: str = Depends(require_login)):
    p = db.get(Person, person_id)
    if p is None:
        return _not_found(request)
    p.active = active in ("1", "true", "on", "yes")
    db.commit()
    return RedirectResponse(f"/people/{p.id}?msg={'activated' if p.active else 'deactivated'}", status_code=303)


def assign_device(db, device: Device, person_id: int | None, actor: str):
    """Assign/unassign with history, keeping status in step (In stock <-> Deployed).
    Raises IllegalTransition (nothing changed) for a device on the disposal path (app.lifecycle)."""
    was_assigned = device.assigned_person_id is not None
    record_assignment(db, device, person_id, actor)
    if person_id and not was_assigned and device.status == DeviceStatus.IN_STOCK:
        apply_changes(db, device, {"status": DeviceStatus.DEPLOYED}, actor, manual=False)
    elif person_id is None and was_assigned and device.status == DeviceStatus.DEPLOYED:
        apply_changes(db, device, {"status": DeviceStatus.IN_STOCK}, actor, manual=False)


@router.post("/people/{person_id}/assign-serial")
def assign_by_serial(request: Request, person_id: int, serial: str = Form(""), db=Depends(get_db),
                     user: str = Depends(require_login)):
    p = db.get(Person, person_id)
    if p is None:
        return _not_found(request)
    serial = _clean(serial)
    device = db.scalar(select(Device).where(func.upper(Device.serial) == serial.upper())) if serial else None
    if device is None:
        return _render_detail(request, db, p, error="No device with that serial number.", status=400)
    try:
        assign_device(db, device, p.id, user)
    except IllegalTransition as e:
        return _render_detail(request, db, p, error=str(e), status=409)
    db.commit()
    return RedirectResponse(f"/people/{p.id}?msg=assigned", status_code=303)


def _local_referer(request: Request) -> str | None:
    ref = request.headers.get("referer")
    if not ref:
        return None
    parts = urlsplit(ref)
    if parts.netloc and parts.netloc != request.headers.get("host"):
        return None
    if parts.scheme and parts.scheme not in ("http", "https"):
        return None
    path = parts.path
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return None
    return path + (f"?{parts.query}" if parts.query else "")


def _name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _person_for_name(db, name: str) -> tuple[Person | None, str]:
    """Existing person whose decrypted name matches exactly (ignoring case and extra spaces), else a new one.

    Returns (person, code). code is "assigned", "created" or "ambiguous" (several people share the name;
    nothing is created and person is None). Active people win over inactive ones."""
    key = _name_key(name)
    matches = [p for p in db.scalars(select(Person).order_by(Person.id)) if _name_key(crypto.decrypt(p.name_enc)) == key]
    active = [p for p in matches if p.active]
    pool = active or matches
    if len(pool) > 1:
        return None, "ambiguous"
    if pool:
        return pool[0], "assigned"
    clean = " ".join(name.split())
    p = Person(**{f"{k}_enc": crypto.encrypt(clean if k == "name" else "") for k in PERSON_FIELDS}, active=True)
    db.add(p)
    db.flush()
    return p, "created"


@router.post("/devices/{device_id}/assign")
def assign(request: Request, device_id: int, person_id: str = Form(""), person_name: str | None = Form(None),
           unassign: str = Form(""), db=Depends(get_db), user: str = Depends(require_login)):
    """Assign from a person id (person pages, Unassign buttons) or a typed name (device page).

    A typed name assigns the existing person with exactly that name, or adds a new person with it. The name
    never goes into the redirect URL: only the device id and a fixed result code."""
    device = db.get(Device, device_id)
    if device is None:
        return templates.TemplateResponse(request, "people/not_found.html", {"what": "Device"}, status_code=404)
    if person_name is not None:
        if not crypto.is_unlocked():
            return templates.TemplateResponse(request, "people/locked.html", {}, status_code=423)
        if unassign or not person_name.strip():
            assign_device(db, device, None, user)
            db.commit()
            return RedirectResponse(f"/devices/{device.id}?assign=unassigned#person", status_code=303)
        if is_gone(device.status):  # checked first, so a typed new name adds nobody
            return RedirectResponse(f"/devices/{device.id}?assign=refused#person", status_code=303)
        p, code = _person_for_name(db, person_name)
        if p is None:
            return RedirectResponse(f"/devices/{device.id}?assign={code}#person", status_code=303)
        assign_device(db, device, p.id, user)
        db.commit()
        return RedirectResponse(f"/devices/{device.id}?assign={code}#person", status_code=303)
    pid = None
    if person_id.strip():
        try:
            pid = int(person_id)
        except ValueError:
            pid = -1
        if pid < 1 or db.get(Person, pid) is None:
            return templates.TemplateResponse(request, "people/not_found.html", {"what": "Person"}, status_code=404)
    try:
        assign_device(db, device, pid, user)
    except IllegalTransition:
        return RedirectResponse(f"/devices/{device.id}?assign=refused#person", status_code=303)
    db.commit()
    return RedirectResponse(_local_referer(request) or f"/devices/{device.id}", status_code=303)
