"""Supplies pages: quantity-tracked stock without serial numbers (list with filters, quick +/- and bulk adjust,
add/edit/deactivate, item page with history, stock per barcode (UPC, EAN, FNSKU...), barcode scan box).

Every change goes through app.supplies (apply_supply_changes / adjust_quantity), which writes supply_history.
No hard delete: deactivate an item instead. Supplies hold no personal data.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select

from app.auth import require_login
from app.db import get_db
from app.models import SUPPLY_CATEGORIES, SupplyHistory, SupplyItem, SupplyUpc
from app.supplies import (LABELS, MAX_LINKS, MAX_QUANTITY, MAX_UPC_LABEL, NO_UPC, PriceError, SupplyFilter, UpcError,
                          add_upc, adjust_quantity, adjust_upc, apply_supply_changes, category_options, find_upc,
                          group_by_category, link_label, parse_price, parse_upc, remove_upc, safe_links,
                          set_upc_label, stock_value, usd)
from app.web import templates

templates.env.filters["usd"] = usd  # "$1,234.50", "" when unset (supplies templates)

router = APIRouter()

EDIT_FIELDS = ["category", "name", "min_specs", "product_name", "part_number", "links", "reorder_at", "typical_price",
               "location", "notes", "in_guideline"]
MAX_LEN = {"name": 200, "product_name": 200, "part_number": 80, "location": 120, "min_specs": 2000, "notes": 5000}


def _back(raw, default="/supplies") -> str:
    """Only a path inside the supplies pages (no open redirect)."""
    raw = (raw or "").strip()
    if not raw.startswith("/supplies") or raw.startswith("//") or "\\" in raw:
        return default
    return raw


def _int(raw: str, label: str, errors: list, minimum=0, maximum=MAX_QUANTITY, signed=False):
    raw = (raw or "").strip()
    if raw == "":
        return None
    try:
        v = int(raw)
    except ValueError:
        errors.append(f"{label}: must be a whole number.")
        return None
    lo = -maximum if signed else minimum
    if not lo <= v <= maximum:
        errors.append(f"{label}: must be between {lo} and {maximum}.")
        return None
    return v


def parse_item_form(form, current_category=None) -> tuple[dict, list[str]]:
    values, errors = {}, []
    category = (form.get("category") or "").strip()
    allowed = SUPPLY_CATEGORIES + ([current_category] if current_category and current_category not in SUPPLY_CATEGORIES
                                   else [])
    if category not in allowed:
        errors.append("Category: choose one of the listed categories.")
        category = SUPPLY_CATEGORIES[0]
    values["category"] = category
    for field in ("name", "min_specs", "product_name", "part_number", "location", "notes"):
        raw = (form.get(field) or "").strip()
        if len(raw) > MAX_LEN[field]:
            errors.append(f"{LABELS[field]}: at most {MAX_LEN[field]} characters.")
        values[field] = raw or None
    if not values["name"]:
        errors.append("Name is required.")
    links = [ln.strip() for ln in (form.get("links") or "").splitlines() if ln.strip()]
    bad = [u for u in links if not u.lower().startswith(("https://", "http://")) or len(u) > 500 or " " in u]
    if bad:
        errors.append("Purchase links: one web address per line, each starting with https:// or http:// (no spaces).")
    if len(links) > MAX_LINKS:
        errors.append(f"Purchase links: at most {MAX_LINKS}.")
    values["links"] = links
    values["reorder_at"] = _int(form.get("reorder_at"), LABELS["reorder_at"], errors)
    try:
        values["typical_price"] = parse_price(form.get("typical_price"))
    except PriceError as e:
        errors.append(str(e))
        values["typical_price"] = (form.get("typical_price") or "").strip()[:40]  # shown back in the form
    values["in_guideline"] = bool(form.get("in_guideline"))
    return values, errors


def _get(db, item_id: int) -> SupplyItem:
    item = db.get(SupplyItem, item_id)
    if item is None:
        raise HTTPException(404, "Supply item not found")
    return item


def _locations(db):
    col = SupplyItem.location
    return list(db.scalars(select(col).where(col.is_not(None), col != "").distinct().order_by(col)))


def _form_page(request, db, item, values, errors, status_code=200, source=None):
    links = values.get("links") or []
    price = values.get("typical_price")
    price_text = price if isinstance(price, str) else ("" if price is None else f"{price:.2f}")
    return templates.TemplateResponse(request, "supplies/form.html", {
        "item": item, "values": values, "errors": errors, "labels": LABELS, "categories": SUPPLY_CATEGORIES,
        "upc_label_max": MAX_UPC_LABEL,
        "links_text": "\n".join(links) if isinstance(links, list) else links, "locations": _locations(db),
        "price_text": price_text, "source": source,
    }, status_code=status_code)


@router.get("/supplies")
def list_supplies(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    flt = SupplyFilter.from_params(request.query_params)
    items = list(db.scalars(flt.query()))
    qs = flt.query_string()
    current = "/supplies" + ("?" + qs if qs else "")
    adjusted = request.query_params.get("adjusted", "")
    adjusted_item = db.get(SupplyItem, int(adjusted)) if adjusted.isdigit() else None
    low_count = db.scalar(select(func.count()).select_from(SupplyItem).where(
        SupplyItem.active.is_(True), SupplyItem.reorder_at.is_not(None), SupplyItem.quantity <= SupplyItem.reorder_at))
    groups = group_by_category(items)
    return templates.TemplateResponse(request, "supplies/list.html", {
        "groups": groups, "group_values": {c: stock_value(g) for c, g in groups}, "total_value": stock_value(items), "count": len(items), "flt": flt, "categories": category_options(db),
        "current_url": current, "export_url": "/reports/supplies.csv" + ("?" + qs if qs else ""),
        "select_all": request.query_params.get("select") == "all",
        "select_all_url": current + ("&" if qs else "?") + "select=all",
        "updated": request.query_params.get("updated", ""), "adjusted_item": adjusted_item,
        "low_count": low_count, "locations": _locations(db),
    })


def _source_item(db, raw) -> SupplyItem | None:
    """The active item a new item is a copy of (?from= / hidden from_id); None when missing, bad or inactive."""
    raw = str(raw or "").strip()
    if not raw.isascii() or not raw.isdigit() or len(raw) > 9:
        return None
    src = db.get(SupplyItem, int(raw))
    return src if src is not None and src.active else None


@router.get("/supplies/new")
def new_supply(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    category = request.query_params.get("category", "")
    try:
        upc = parse_upc(request.query_params.get("upc"))  # from the scan page: "Create a new item with this barcode"
    except UpcError:
        upc = None
    values = {"category": category if category in SUPPLY_CATEGORIES else SUPPLY_CATEGORIES[0], "links": [],
              "in_guideline": False, "quantity": 0, "upc": upc or ""}
    source = _source_item(db, request.query_params.get("from"))
    if source is not None:  # Duplicate: copy the fields, never the count or the (unique) barcode
        values |= {f: getattr(source, f) for f in EDIT_FIELDS}
        values["links"] = list(source.links or [])
        values["upc"] = ""
    return _form_page(request, db, None, values, [], source=source)


@router.post("/supplies")
async def create_supply(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    values, errors = parse_item_form(form)
    source = _source_item(db, form.get("from_id"))
    quantity = _int(form.get("quantity"), LABELS["quantity"], errors) or 0
    upc = None
    try:
        upc = parse_upc(form.get("upc"))
        if upc and find_upc(db, upc):
            errors.append(f"Barcode {upc} is already on another item.")
    except UpcError as e:
        errors.append(str(e))
    if errors:
        upc_text = upc or (form.get("upc") or "").strip()[:40]
        return _form_page(request, db, None, values | {"quantity": quantity, "upc": upc_text}, errors, 400, source=source)
    top = db.scalar(select(func.max(SupplyItem.position)).where(SupplyItem.category == values["category"])) or 0
    item = SupplyItem(**values, quantity=0, position=top + 1, active=True)
    db.add(item)
    add_upc(db, item, upc, user, quantity=quantity, log=False)  # the count goes on that barcode row (or No barcode)
    db.flush()
    note = "; ".join(p for p in (f"Duplicated from #{source.id} {source.name}" if source else "",
                                 f"Barcode {upc}" if upc else "", f"on hand {quantity}" if quantity else "") if p)
    db.add(SupplyHistory(item_id=item.id, actor=user, field="created", new_value=item.name, note=note or None))
    db.commit()
    return RedirectResponse(f"/supplies/{item.id}?saved=1", status_code=303)


@router.post("/supplies/bulk")
async def bulk_supplies(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    back = _back(form.get("back")).replace("&select=all", "").replace("?select=all", "")
    ids = {int(raw) for raw in form.getlist("ids") if str(raw).isdigit()}
    errors: list[str] = []
    delta = _int(form.get("bulk_delta"), "Change on hand by", errors, signed=True)
    set_to = _int(form.get("bulk_set"), "Set on hand to", errors)
    reorder = _int(form.get("bulk_reorder_at"), "Reorder at", errors)
    price_raw = (form.get("bulk_price") or "").strip()
    try:
        price = parse_price(price_raw)
    except PriceError as e:
        errors.append(str(e))
    if errors:
        raise HTTPException(400, errors[0])
    location = (form.get("bulk_location") or "").strip()
    if len(location) > MAX_LEN["location"]:
        raise HTTPException(400, "Location too long")
    changes = {}
    if location:
        changes["location"] = None if location == "__clear__" else location
    if reorder is not None:
        changes["reorder_at"] = reorder
    if form.get("bulk_reorder_clear"):
        changes["reorder_at"] = None
    if price is not None:
        changes["typical_price"] = price
    if form.get("bulk_price_clear"):
        changes["typical_price"] = None
    guideline = form.get("bulk_guideline") or ""
    if guideline in ("yes", "no"):
        changes["in_guideline"] = guideline == "yes"
    active = form.get("bulk_active") or ""
    if active in ("yes", "no"):
        changes["active"] = active == "yes"
    note = (form.get("bulk_note") or "").strip()[:200]
    count = 0
    if ids and (changes or delta or set_to is not None):
        for item in db.scalars(select(SupplyItem).where(SupplyItem.id.in_(ids))):
            changed = bool(apply_supply_changes(db, item, changes, actor=user))
            if set_to is not None:
                changed |= adjust_quantity(db, item, user, set_to=set_to, note=note)
            elif delta:
                changed |= adjust_quantity(db, item, user, delta=delta, note=note)
            count += changed
        db.commit()
    sep = "&" if "?" in back else "?"
    return RedirectResponse(f"{back}{sep}updated={count}", status_code=303)


# Fixed messages for ?upc_error= on the item page (the query value is never shown).
UPC_ERRORS = {"invalid": "Barcode: letters, digits and - . / only, 4 to 40 characters.",
              "taken": "That barcode is already on another item.",
              "here": "That barcode is already on this item.", "label": "A further No barcode row needs a label.",
              "qty": "Enter a whole number to change the count by, or a count of 0 or more.",
              "notempty": "Only a row with 0 on hand can be removed."}
SCAN_LIMIT = 200


def _upc_error_code(e: UpcError) -> str:
    msg = str(e)
    return ("here" if "this item" in msg else "taken" if "another item" in msg else "label" if "needs a label" in msg
            else "notempty" if "0 on hand" in msg else "invalid")


@router.get("/supplies/scan")
def scan_supply(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Scan box (a USB scanner types the code and Enter). Known barcode: its item page with that row highlighted.
    Unknown: offer to attach it to an existing item (search narrows the list) or create a new item with it."""
    raw = request.query_params.get("upc", "")
    try:
        upc = parse_upc(raw)
    except UpcError as e:
        return templates.TemplateResponse(request, "supplies/scan.html", {
            "upc": None, "raw": raw.strip()[:40], "error": str(e), "items": [], "q": ""}, status_code=400)
    if upc is None:
        return RedirectResponse("/supplies", status_code=303)
    row = find_upc(db, upc)
    if row is not None:
        return RedirectResponse(f"/supplies/{row.item_id}?upc={upc}#upc-{row.id}", status_code=303)
    q = (request.query_params.get("q") or "").strip()[:200]
    items = list(db.scalars(SupplyFilter(q=q).query().limit(SCAN_LIMIT)))
    return templates.TemplateResponse(request, "supplies/scan.html", {
        "upc": upc, "raw": upc, "error": None, "items": items, "q": q, "limit": SCAN_LIMIT})


@router.post("/supplies/scan/attach")
async def attach_scanned_upc(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Unknown barcode page: attach the barcode to the chosen item, then open that item with the new row highlighted."""
    form = await request.form()
    raw = str(form.get("item") or "")
    item = _get(db, int(raw)) if raw.isdigit() else None
    if item is None:
        raise HTTPException(400, "Choose an item")
    return _add_upc(db, item, form, user)


def _get_row(db, item: SupplyItem, row_id: int) -> SupplyUpc:
    row = db.get(SupplyUpc, row_id)
    if row is None or row.item_id != item.id:
        raise HTTPException(404, "Barcode row not found")
    return row


def _to_item(item: SupplyItem, row: SupplyUpc | None = None, error: str = "") -> RedirectResponse:
    params = []
    if error:
        params.append(f"upc_error={error}")
    elif row is not None:
        params.append("adjusted=1")
    if row is not None and row.upc:
        params.append(f"upc={row.upc}")
    anchor = f"#upc-{row.id}" if row is not None and row.id else "#upcs"
    return RedirectResponse(f"/supplies/{item.id}" + ("?" + "&".join(params) if params else "") + anchor,
                            status_code=303)


@router.post("/supplies/{item_id:int}/upcs")
async def add_supply_upc(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Attach a barcode, or a loose No barcode row (empty barcode, label), to an item; item page or scan page."""
    return _add_upc(db, _get(db, item_id), await request.form(), user)


def _add_upc(db, item: SupplyItem, form, user: str) -> RedirectResponse:
    errors: list[str] = []
    quantity = _int(form.get("quantity"), "On hand", errors) or 0
    if errors:
        return _to_item(item, error="qty")
    try:
        upc = parse_upc(form.get("upc"))
        row = add_upc(db, item, upc, user, label=form.get("label"), quantity=quantity)
    except UpcError as e:
        db.rollback()
        return _to_item(item, error=_upc_error_code(e))
    db.commit()
    return _to_item(item, row)


@router.post("/supplies/{item_id:int}/upcs/{row_id:int}/adjust")
async def adjust_supply_upc(item_id: int, row_id: int, request: Request, db=Depends(get_db),
                            user: str = Depends(require_login)):
    """+/- (delta=1 / -1), change by N or set to N on one barcode row; the item total follows."""
    item = _get(db, item_id)
    row = _get_row(db, item, row_id)
    form = await request.form()
    errors: list[str] = []
    set_to = _int(form.get("set"), "Set on hand to", errors)
    delta = _int(form.get("delta"), "Change by", errors, signed=True)
    if errors or (set_to is None and delta is None):
        return _to_item(item, row, error="qty")
    adjust_upc(db, row, user, delta=delta, set_to=set_to, note=form.get("note"))
    db.commit()
    return _to_item(item, row)


@router.post("/supplies/{item_id:int}/upcs/{row_id:int}/label")
async def label_supply_upc(item_id: int, row_id: int, request: Request, db=Depends(get_db),
                           user: str = Depends(require_login)):
    item = _get(db, item_id)
    row = _get_row(db, item, row_id)
    set_upc_label(db, row, (await request.form()).get("label"), user)
    db.commit()
    if request.headers.get("x-requested-with") == "autosave":  # blur-save from /static/upc-label.js
        return Response(status_code=204)
    return _to_item(item, row)


@router.post("/supplies/{item_id:int}/upcs/{row_id:int}/delete")
async def delete_supply_upc(item_id: int, row_id: int, request: Request, db=Depends(get_db),
                            user: str = Depends(require_login)):
    """Remove a barcode row; only when it holds 0."""
    item = _get(db, item_id)
    row = _get_row(db, item, row_id)
    try:
        remove_upc(db, row, user)
    except UpcError:
        return _to_item(item, row, error="notempty")
    db.commit()
    return _to_item(item)


@router.get("/supplies/{item_id:int}")
def supply_detail(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    item = _get(db, item_id)
    history = list(db.scalars(select(SupplyHistory).where(SupplyHistory.item_id == item.id)
                              .order_by(SupplyHistory.id.desc())))
    try:
        highlight = parse_upc(request.query_params.get("upc"))
    except UpcError:
        highlight = None
    return templates.TemplateResponse(request, "supplies/detail.html", {
        "item": item, "history": history, "labels": LABELS,
        "links": [(link_label(u), u) for u in safe_links(item.links)],
        "saved": request.query_params.get("saved") == "1", "adjusted": request.query_params.get("adjusted") == "1",
        "error": request.query_params.get("error", "") == "qty",
        "upc_error": UPC_ERRORS.get(request.query_params.get("upc_error", "")),
        "rows": item.upc_rows, "highlight": highlight, "no_upc": NO_UPC, "upc_label_max": MAX_UPC_LABEL,
        "has_no_upc": any(r.upc is None for r in item.upcs),
    })


@router.get("/supplies/{item_id:int}/edit")
def edit_supply(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    item = _get(db, item_id)
    return _form_page(request, db, item, {f: getattr(item, f) for f in EDIT_FIELDS}, [])


@router.post("/supplies/{item_id:int}")
async def update_supply(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    item = _get(db, item_id)
    values, errors = parse_item_form(await request.form(), current_category=item.category)
    if errors:
        return _form_page(request, db, item, values, errors, 400)
    if values["category"] != item.category:  # moved: goes to the end of its new category
        top = db.scalar(select(func.max(SupplyItem.position)).where(SupplyItem.category == values["category"])) or 0
        item.position = top + 1
    apply_supply_changes(db, item, values, actor=user)
    db.commit()
    return RedirectResponse(f"/supplies/{item.id}?saved=1", status_code=303)


@router.post("/supplies/{item_id:int}/adjust")
async def adjust_supply(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Quick +/- from the list (delta=1 / -1) or the item page (delta=N or set=N, optional note)."""
    item = _get(db, item_id)
    form = await request.form()
    errors: list[str] = []
    set_to = _int(form.get("set"), "Set on hand to", errors)
    delta = _int(form.get("delta"), "Change by", errors, signed=True)
    back = _back(form.get("back"), f"/supplies/{item.id}")
    if errors or (set_to is None and delta is None):
        return RedirectResponse(f"/supplies/{item.id}?error=qty#adjust", status_code=303)
    adjust_quantity(db, item, user, delta=delta, set_to=set_to, note=form.get("note"))
    db.commit()
    if back.startswith(f"/supplies/{item.id}"):
        return RedirectResponse(f"/supplies/{item.id}?adjusted=1#adjust", status_code=303)
    back = back.split("#")[0]
    sep = "&" if "?" in back else "?"
    return RedirectResponse(f"{back}{sep}adjusted={item.id}#item-{item.id}", status_code=303)


@router.post("/supplies/{item_id:int}/active")
async def set_active(item_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Deactivate (hidden from the list and the guideline, history kept) or reactivate an item."""
    item = _get(db, item_id)
    form = await request.form()
    apply_supply_changes(db, item, {"active": form.get("active") == "yes"}, actor=user)
    db.commit()
    return RedirectResponse(f"/supplies/{item.id}?saved=1", status_code=303)
