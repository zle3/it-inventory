"""Hardware review checklist for a device (app/checklist.py) and the Lenovo support call sheet.

Completing a review of a device whose status is "Needs review" sets it to "Repair" (any item failed) or
"In stock" (nothing failed). Review notes are device notes: never type people's names into them.
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app import checklist
from app.auth import require_login
from app.db import get_db
from app.history import apply_changes
from app.lifecycle import DeviceStatus, IllegalTransition, ReviewState
from app.models import Device, DeviceHistory, DeviceReview, utcnow
from app.web import templates

router = APIRouter()

TEXT_FIELDS = {"diag_result_code": 80, "diag_final_code": 80, "bios_version": 80, "battery_health": 40,
               "lenovo_case": 80}


def _review(db, review_id: int) -> DeviceReview:
    r = db.get(DeviceReview, review_id)
    if r is None:
        raise HTTPException(404, "Review not found")
    return r


def _open_review(db, device_id: int) -> DeviceReview | None:
    return db.scalar(select(DeviceReview).where(DeviceReview.device_id == device_id,
                                        DeviceReview.state == ReviewState.IN_PROGRESS.value)
                     .order_by(DeviceReview.id.desc()))


def _page(request, review, error=None, status_code=200):
    return templates.TemplateResponse(request, "reviews/form.html", {
        "review": review, "device": review.device, "groups": checklist.GROUPS, "results": review.results or {},
        "trouble": checklist.TROUBLESHOOTING, "labels": checklist.RESULTS, "error": error,
        "failed": checklist.failed(review.results or {}), "untested": checklist.untested(review.results or {}),
    }, status_code=status_code)


@router.get("/reviews")
def list_reviews(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    rows = db.scalars(select(DeviceReview).order_by(DeviceReview.completed_at.is_not(None), DeviceReview.id.desc())).all()
    waiting = db.scalars(select(Device).where(Device.status == DeviceStatus.NEEDS_REVIEW).order_by(Device.id)).all()
    reviewing = {r.device_id for r in rows if r.state is ReviewState.IN_PROGRESS}
    return templates.TemplateResponse(request, "reviews/list.html", {
        "reviews": rows, "waiting": [d for d in waiting if d.id not in reviewing], "failed": checklist.failed})


@router.post("/devices/{device_id}/review")
def start_review(device_id: int, db=Depends(get_db), user: str = Depends(require_login)):
    """Open the device's unfinished review, or start a new one."""
    if db.get(Device, device_id) is None:
        raise HTTPException(404, "Device not found")
    review = _open_review(db, device_id)
    if review is None:
        review = DeviceReview(device_id=device_id, reviewer=user, results={})
        db.add(review)
        db.commit()
    return RedirectResponse(f"/reviews/{review.id}", status_code=303)


@router.get("/reviews/{review_id}")
def show_review(review_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    return _page(request, _review(db, review_id))


def _apply_form(review: DeviceReview, form):
    results = {}
    for item in checklist.ITEMS.values():
        r = form.get(f"r_{item.key}") or ""
        note = (form.get(f"n_{item.key}") or "").strip()[:500]
        done = sorted({int(v) for v in form.getlist(f"d_{item.key}") if str(v).isdigit()})
        if r in checklist.RESULTS or note or done:
            results[item.key] = {"r": r if r in checklist.RESULTS else "", "note": note, "done": done}
    review.results = results
    for field, length in TEXT_FIELDS.items():
        setattr(review, field, (form.get(field) or "").strip()[:length] or None)
    review.notes = (form.get("notes") or "").strip() or None


@router.post("/reviews/{review_id}")
async def save_review(review_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    review = _review(db, review_id)
    try:
        review.check_editable()
    except IllegalTransition as e:
        return _page(request, review, str(e), 409)
    form = await request.form()
    _apply_form(review, form)
    if form.get("action") != "complete":
        db.commit()
        return RedirectResponse(f"/reviews/{review.id}?saved=1", status_code=303)
    missing = checklist.untested(review.results)
    if missing:
        db.commit()
        return _page(request, review, f"{len(missing)} item(s) not answered yet: "
                     + ", ".join(i.label for i in missing) + ". Mark each Pass, Fail or N/A.", 422)
    fails = checklist.failed(review.results)
    review.complete(utcnow())
    device = review.device
    db.add(DeviceHistory(device_id=device.id, actor=user, field="review",
                         new_value=f"review #{review.id} completed: {len(fails)} failed"))
    if device.status == DeviceStatus.NEEDS_REVIEW:
        apply_changes(db, device, {"status": DeviceStatus.REPAIR if fails else DeviceStatus.IN_STOCK}, user)
    db.commit()
    return RedirectResponse(f"/reviews/{review.id}", status_code=303)


@router.get("/reviews/{review_id}/support")
def support_sheet(review_id: int, request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    """Printable summary for a Lenovo support call: device, codes, failed items and the steps already done."""
    review = _review(db, review_id)
    d = review.device
    warranty = ("unknown" if not d.warranty_end else
                f"active until {d.warranty_end}" if d.warranty_end >= date.today() else f"expired {d.warranty_end}")
    return templates.TemplateResponse(request, "reviews/support.html", {
        "review": review, "device": d, "warranty": warranty, "failed": checklist.failed(review.results or {}),
        "results": review.results or {}, "trouble": checklist.TROUBLESHOOTING, "service": checklist.SERVICE_REQUEST})
