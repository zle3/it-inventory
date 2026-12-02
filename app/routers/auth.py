"""First-run setup, login, logout and password change for the single admin account."""
import time

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import auth, crypto
from app.db import get_db
from app.web import templates

router = APIRouter()

LOGIN_FAILURE_DELAY = 0.5  # seconds, fixed, on every failed login
GENERIC_LOGIN_ERROR = "Login failed. Check the username and password."


def _page(request: Request, name: str, status_code: int = 200, **context):
    return templates.TemplateResponse(request, f"auth/{name}", context, status_code=status_code)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@router.get("/setup")
def setup_form(request: Request, db: Session = Depends(get_db)):
    if auth.get_account(db) is not None:
        return _redirect("/login")
    return _page(request, "setup.html", error=None, username="")


@router.post("/setup")
def setup(request: Request, username: str = Form(""), password: str = Form(""),
          password2: str = Form(""), db: Session = Depends(get_db)):
    if auth.get_account(db) is not None:
        return _redirect("/login")
    username = username.strip()
    error = None
    if not auth.USERNAME_RE.match(username):
        error = "Username: 1-80 characters, letters, digits, '-' or '_' only."
    elif len(password) < auth.MIN_PASSWORD_LENGTH:
        error = f"Password must be at least {auth.MIN_PASSWORD_LENGTH} characters."
    elif password != password2:
        error = "The two passwords do not match."
    if error:
        return _page(request, "setup.html", status_code=400, error=error, username=username)
    auth.create_account(db, username, password)
    response = _redirect("/devices")
    auth.set_session_cookie(response, username)
    return response


@router.get("/login")
def login_form(request: Request, db: Session = Depends(get_db)):
    if auth.get_account(db) is None:
        return _redirect("/setup")
    return _page(request, "login.html", error=None)


@router.post("/login")
def login(request: Request, username: str = Form(""), password: str = Form(""),
          db: Session = Depends(get_db)):
    if auth.get_account(db) is None:
        return _redirect("/setup")
    account = auth.authenticate(db, username.strip(), password)
    if account is None:
        time.sleep(LOGIN_FAILURE_DELAY)
        return _page(request, "login.html", status_code=401, error=GENERIC_LOGIN_ERROR)
    response = _redirect("/devices")
    auth.set_session_cookie(response, account.username)
    return response


@router.get("/logout")
def logout(request: Request):
    # Only a request carrying a valid session may lock the app. Otherwise any page or local
    # process could GET /logout and wipe the in-memory data key (the session cookie is
    # SameSite=Strict, so cross-site requests never carry it).
    if auth.read_session(request.cookies.get(auth.COOKIE_NAME)) is not None:
        crypto.set_key(None)
        auth.rotate_session_secret()
    response = _redirect("/login")
    auth.clear_session_cookie(response)
    return response


@router.get("/account")
def account_page(request: Request, user: str = Depends(auth.require_login)):
    return _page(request, "account.html", user=user, error=None, message=None)


@router.post("/account/password")
def account_password(request: Request, current_password: str = Form(""), new_password: str = Form(""),
                     new_password2: str = Form(""), user: str = Depends(auth.require_login),
                     db: Session = Depends(get_db)):
    account = auth.get_account(db)
    error = None
    if len(new_password) < auth.MIN_PASSWORD_LENGTH:
        error = f"New password must be at least {auth.MIN_PASSWORD_LENGTH} characters."
    elif new_password != new_password2:
        error = "The two new passwords do not match."
    elif account is None or not auth.change_password(db, account, current_password, new_password):
        time.sleep(LOGIN_FAILURE_DELAY)
        error = "Current password is wrong."
    if error:
        return _page(request, "account.html", status_code=400, user=user, error=error, message=None)
    response = _page(request, "account.html", user=user, error=None, message="Password changed.")
    auth.set_session_cookie(response, user)  # change_password rotated the session secret
    return response
