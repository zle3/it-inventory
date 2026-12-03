"""Tickets module pages: list (search, sort by number or age), import of the ticketing system's export, row edits.

Ticket text is personal data (contacts, owners) and stored encrypted, so every page needs the unlocked data key, like
People. Imports go through app.tickets.sync; edits through app.tickets.update.
"""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app import crypto, site_settings
from app.auth import require_login
from app.db import get_db
from app.models import Ticket
from app.tickets import FIELDS, MAX_UPLOAD, SORTS, parse_export, rows, sync, update
from app.web import templates

router = APIRouter()


def _render(request: Request, db: Session, q: str = "", sort: str = "number", dir: str = "asc",
            added: int | None = None, removed: int | None = None, error: str = "", status_code: int = 200):
    sort = sort if sort in SORTS else "number"
    dir = "desc" if dir == "desc" else "asc"
    found = rows(db, q, sort, dir)
    total = db.query(Ticket).count()

    def sort_url(col):  # first click on Age = oldest first
        flip = "desc" if (sort == col and dir == "asc") or (sort != col and col == "age") else "asc"
        return "/tickets?" + urlencode({k: v for k, v in (("q", q), ("sort", col), ("dir", flip)) if v})

    back = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return templates.TemplateResponse(request, "tickets/list.html", {
        "tickets": found, "total": total, "q": q, "sort": sort, "dir": dir, "sort_url": sort_url, "fields": FIELDS,
        "added": added, "removed": removed, "error": error, "back": back}, status_code=status_code)


def _locked(request: Request):
    return templates.TemplateResponse(request, "tickets/locked.html", {}, status_code=423)


@router.get("/tickets")
def ticket_list(request: Request, q: str = "", sort: str = "number", dir: str = "asc", added: int | None = None,
                removed: int | None = None, db: Session = Depends(get_db), user: str = Depends(require_login)):
    if not crypto.is_unlocked():
        return _locked(request)
    return _render(request, db, q, sort, dir, added, removed)


@router.post("/tickets/import")
async def ticket_import(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db),
                        user: str = Depends(require_login)):
    if not crypto.is_unlocked():
        return _locked(request)
    raw = await file.read(MAX_UPLOAD + 1)
    try:
        if len(raw) > MAX_UPLOAD:
            raise ValueError("The file is larger than 10 MB; nothing changed.")
        settings = site_settings.get_all(db)
        tickets = parse_export(raw, settings["tickets_number_column"], settings["tickets_summary_column"])
        result = sync(db, tickets, datetime.now(timezone.utc))
    except ValueError as e:
        return _render(request, db, error=str(e), status_code=400)
    return RedirectResponse(f"/tickets?added={result['added']}&removed={result['removed']}", status_code=303)


@router.get("/static/tickets.js")
def tickets_js(user: str = Depends(require_login)):
    """Autosave for the ticket grid (served behind the login, like every page)."""
    return Response((Path(__file__).parent.parent / "static" / "tickets.js").read_text(),
                    media_type="text/javascript", headers={"Cache-Control": "no-store"})


@router.post("/tickets/{number}")
async def ticket_update(number: str, request: Request, db: Session = Depends(get_db), user: str = Depends(require_login)):
    autosave = request.headers.get("x-autosave") == "1"
    if not crypto.is_unlocked():
        return Response(status_code=423) if autosave else _locked(request)
    form = await request.form()
    ticket = db.get(Ticket, number)
    if ticket is None:  # removed by an import in the meantime
        return Response(status_code=404) if autosave else RedirectResponse("/tickets", status_code=303)
    update(ticket, {f: str(form[f]) for f, _ in FIELDS if f in form})
    db.commit()
    if autosave:
        return Response(status_code=204)
    back = str(form.get("back", ""))
    return RedirectResponse(back if back.startswith("/tickets") and "\\" not in back else "/tickets", status_code=303)
