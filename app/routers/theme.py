"""Dark (default) / light / auto theme preference, kept in a cookie (no personal data)."""
from fastapi import APIRouter, Depends, Form
from fastapi.responses import RedirectResponse

from app.auth import require_login

router = APIRouter()


@router.post("/theme")
def set_theme(theme: str = Form(""), back: str = Form("/devices"), user: str = Depends(require_login)):
    # Only local paths: no scheme, no "//" host, no backslashes.
    if not back.startswith("/") or back.startswith("//") or "\\" in back:
        back = "/devices"
    resp = RedirectResponse(back, status_code=303)
    if theme in ("light", "auto"):
        resp.set_cookie("theme", theme, max_age=365 * 86400, httponly=True, samesite="strict", path="/")
    else:
        resp.delete_cookie("theme", path="/")
    return resp
