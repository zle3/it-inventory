"""Purchasing pages: the list to paste into purchase emails (copy selected rows), mark ordered, add/edit/archive,
and import from a pasted list. Every change is written to purchase_history. No hard delete: archive instead.
Plain POST forms; the session cookie is SameSite=strict (see app.auth), like every other write in the app.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app.auth import require_login
from app.db import get_db
from app.models import PurchaseHistory, PurchaseItem
from app.purchasing import (LABELS, MAX_PASTE_CHARS, MAX_PASTE_LINES, MAX_QUANTITY, PurchaseFilter, apply_purchase_changes,
                            classify, import_rows, mark_ordered, parse_paste, validate_item)
from app.web import templates

router = APIRouter()


def _back(raw, default="/purchasing") -> str:
    """Only a path inside the purchasing pages (no open redirect)."""
    raw = (raw or "").strip()
    if not raw.startswith("/purchasing") or raw.startswith("//") or "\\" in raw:
        return default
    return raw


def _get(db, item_id: int) -> PurchaseItem:
    item = db.get(PurchaseItem, item_id)
    if item is None:
        raise HTTPException(404, "Purchase item not found")
    return item


def _ids(form) -> set[int]:
    return {int(r) for r in form.getlist("ids") if str(r).isascii() and str(r).isdigit() and len(str(r)) < 10}


def _redirect(back: str, **params) -> RedirectResponse:
    sep = "&" if "?" in back else "?"
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return RedirectResponse(f"{back}{sep}{qs}", status_code=303)


@router.get("/purchasing")
def list_purchasing(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    flt = PurchaseFilter.from_params(request.query_params)
    items = list(db.scalars(flt.query()))
    qs = flt.query_string()
    q = request.query_params
    return templates.TemplateResponse(request, "purchasing/list.html", {
        "items": items, "flt": flt, "current_url": "/purchasing" + ("?" + qs if qs else ""),
        "ordered": q.get("ordered", ""), "imported": q.get("imported", ""), "skipped": q.get("skipped", ""),
        "updated": q.get("updated", ""), "saved": q.get("saved", ""), "bad": q.get("bad", ""),
    })


def _form_page(request, db, item, values, errors, status_code=200):
    history = [] if item is None else list(db.scalars(
        select(PurchaseHistory).where(PurchaseHistory.item_id == item.id).order_by(PurchaseHistory.id.desc()).limit(100)))
    return templates.TemplateResponse(request, "purchasing/form.html", {
        "item": item, "values": values, "errors": errors, "history": history, "labels": LABELS,
        "max_quantity": MAX_QUANTITY}, status_code=status_code)


@router.get("/purchasing/new")
def new_item(request: Request, user: str = Depends(require_login), db=Depends(get_db)):
    return _form_page(request, db, None, {"quantity": 1}, [])


@router.post("/purchasing")
async def create_item(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    values, errors = validate_item(form.get("name"), form.get("quantity"), form.get("purpose"), form.get("link"),
                                   form.get("vendor"), form.get("notes"))
    if errors:
        return _form_page(request, db, None, _raw(form), errors, 400)
    item = PurchaseItem(**values, archived=False)
    db.add(item)
    db.flush()
    db.add(PurchaseHistory(item_id=item.id, actor=user, field="created", new_value=item.name))
    db.commit()
    return RedirectResponse("/purchasing?saved=1", status_code=303)


def _raw(form) -> dict:
    return {k: (form.get(k) or "") for k in ("name", "quantity", "purpose", "link", "vendor", "notes")}


@router.get("/purchasing/import")
def import_page(request: Request, user: str = Depends(require_login)):
    return templates.TemplateResponse(request, "purchasing/import.html", {
        "rows": None, "text": "", "max_lines": MAX_PASTE_LINES, "counts": {}})


def _preview(request, db, text, status_code=200):
    rows = classify(db, parse_paste(text))
    counts = {s: sum(r.status == s for r in rows) for s in ("new", "duplicate", "invalid")}
    return templates.TemplateResponse(request, "purchasing/import.html", {
        "rows": rows, "text": text, "max_lines": MAX_PASTE_LINES, "counts": counts}, status_code=status_code)


@router.post("/purchasing/import")
async def import_preview(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    text = (form.get("text") or "")[:MAX_PASTE_CHARS]
    return _preview(request, db, text)


@router.post("/purchasing/import/confirm")
async def import_confirm(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    text = (form.get("text") or "")[:MAX_PASTE_CHARS]
    rows = classify(db, parse_paste(text))  # re-parsed and re-checked now, never trusting the earlier preview
    result = import_rows(db, rows, user, update_duplicates=bool(form.get("update_duplicates")))
    db.commit()
    return _redirect("/purchasing", imported=result["added"], updated=result["updated"], skipped=result["skipped"],
                     bad=sum(r.status == "invalid" for r in rows))


@router.post("/purchasing/mark-ordered")
async def mark_ordered_route(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    back = _back(form.get("back"))
    ids = _ids(form)
    items = list(db.scalars(select(PurchaseItem).where(PurchaseItem.id.in_(ids)))) if ids else []
    count = mark_ordered(db, items, user)
    db.commit()
    return _redirect(back, ordered=count)


@router.post("/purchasing/{item_id}/qty")
async def adjust_qty(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    item = _get(db, item_id)
    raw = (form.get("delta") or "").strip()
    delta = int(raw) if raw.lstrip("-").isdigit() and raw.isascii() and len(raw) < 8 else 0
    new = max(1, min(MAX_QUANTITY, item.quantity + delta))
    apply_purchase_changes(db, item, {"quantity": new}, user)
    db.commit()
    return RedirectResponse(_back(form.get("back")) + f"#item-{item.id}", status_code=303)


@router.get("/purchasing/{item_id}/edit")
def edit_item(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    item = _get(db, item_id)
    values = {k: getattr(item, k) or "" for k in ("name", "purpose", "link", "vendor", "notes")} | {"quantity": item.quantity}
    return _form_page(request, db, item, values, [])


@router.post("/purchasing/{item_id}")
async def update_item(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    item = _get(db, item_id)
    values, errors = validate_item(form.get("name"), form.get("quantity"), form.get("purpose"), form.get("link"),
                                   form.get("vendor"), form.get("notes"))
    if errors:
        return _form_page(request, db, item, _raw(form), errors, 400)
    apply_purchase_changes(db, item, values, user)
    db.commit()
    return RedirectResponse("/purchasing?saved=1", status_code=303)


@router.post("/purchasing/{item_id}/archive")
async def archive_item(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    item = _get(db, item_id)
    apply_purchase_changes(db, item, {"archived": form.get("archived") != "no"}, user)
    db.commit()
    return RedirectResponse(_back(form.get("back")), status_code=303)
