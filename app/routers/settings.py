"""Settings page: per-site values (app/site_settings.py) so the code holds no organization-specific data."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app import site_settings
from app.auth import require_login
from app.db import get_db
from app.web import templates

router = APIRouter()


def _page(request, values, errors=None, status_code=200):
    return templates.TemplateResponse(request, "settings.html", {
        "fields": site_settings.FIELDS, "values": values, "errors": errors or {},
        "saved": request.query_params.get("saved") == "1",
    }, status_code=status_code)


@router.get("/settings")
def settings_page(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    return _page(request, site_settings.get_all(db))


@router.post("/settings")
async def save_settings(request: Request, db=Depends(get_db), user: str = Depends(require_login)):
    form = await request.form()
    values = {k: str(form.get(k) or "").strip() for k in site_settings.FIELDS}
    if errors := site_settings.save(db, values):
        db.rollback()
        return _page(request, values, errors, 400)
    db.commit()
    return RedirectResponse("/settings?saved=1", status_code=303)
