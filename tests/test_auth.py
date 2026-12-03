"""Auth area: real setup/login/logout flow (require_login is NOT bypassed here). Fake data only."""
import time

import pytest

from app import auth, crypto
from app.main import app
from app.models import AdminAccount, Person
from app.routers import auth as auth_router

PW = "correct horse battery"
PW2 = "another long passphrase"


@pytest.fixture
def real(client, monkeypatch):
    """The shared client, but with the real require_login and a locked data key."""
    app.dependency_overrides.pop(auth.require_login, None)
    crypto.set_key(None)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_DELAY", 0)
    return client


def setup_admin(c, username="admin", password=PW):
    return c.post("/setup", data={"username": username, "password": password, "password2": password},
                  follow_redirects=False)


def login(c, username="admin", password=PW):
    return c.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def test_no_account_redirects_everything_to_setup(real):
    for path in ("/account", "/login"):
        r = real.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup"
    assert real.get("/setup").status_code == 200


def test_setup_validates_input(real, db):
    r = real.post("/setup", data={"username": "admin", "password": "short", "password2": "short"})
    assert r.status_code == 400 and "12 characters" in r.text
    r = real.post("/setup", data={"username": "admin", "password": PW, "password2": PW + "x"})
    assert r.status_code == 400 and "do not match" in r.text
    r = real.post("/setup", data={"username": "bad name!", "password": PW, "password2": PW})
    assert r.status_code == 400
    assert db.query(AdminAccount).count() == 0


def test_setup_creates_account_logs_in_and_is_then_impossible(real, db):
    r = setup_admin(real)
    assert r.status_code == 303 and r.headers["location"] == "/devices"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert crypto.is_unlocked()
    acc = db.query(AdminAccount).one()
    assert acc.password_hash != PW.encode() and len(acc.password_hash) == 32
    assert real.get("/account").status_code == 200

    # A second setup is refused and does not replace the account.
    assert real.get("/setup", follow_redirects=False).headers["location"] == "/login"
    r = setup_admin(real, username="intruder", password="x" * 20)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert [a.username for a in db.query(AdminAccount).all()] == ["admin"]


def test_logout_locks_and_redirects(real):
    setup_admin(real)
    r = real.get("/logout", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert not crypto.is_unlocked()
    r = real.get("/account", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_success_unlocks(real):
    setup_admin(real)
    real.get("/logout")
    r = login(real)
    assert r.status_code == 303 and r.headers["location"] == "/devices"
    assert crypto.is_unlocked()
    assert real.get("/account").status_code == 200


def test_login_failures_are_generic(real):
    setup_admin(real)
    real.get("/logout")
    wrong_pw = login(real, password="not the password")
    wrong_user = login(real, username="nobody", password=PW)
    assert wrong_pw.status_code == wrong_user.status_code == 401
    assert auth_router.GENERIC_LOGIN_ERROR in wrong_pw.text
    assert auth_router.GENERIC_LOGIN_ERROR in wrong_user.text
    assert "set-cookie" not in wrong_pw.headers
    assert not crypto.is_unlocked()
    assert real.get("/account", follow_redirects=False).status_code == 303


def test_login_failure_has_fixed_delay(real, monkeypatch):
    setup_admin(real)
    real.get("/logout")
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_DELAY", 0.5)
    t = time.monotonic()
    login(real, password="not the password")
    assert time.monotonic() - t >= 0.5


def test_tampered_or_expired_cookie_is_rejected(real):
    setup_admin(real)
    good = real.cookies.get(auth.COOKIE_NAME)
    assert auth.read_session(good) == "admin"
    real.cookies.set(auth.COOKIE_NAME, good[:-1] + ("0" if good[-1] != "0" else "1"))
    assert real.get("/account", follow_redirects=False).headers["location"] == "/login"
    old = auth.make_session("admin", now=time.time() - auth.SESSION_LIFETIME - 10)
    assert auth.read_session(old) is None
    assert auth.read_session("garbage") is None and auth.read_session(None) is None


def test_session_without_key_is_treated_as_logged_out(real):
    setup_admin(real)
    crypto.set_key(None)  # e.g. key lost while the cookie is still valid
    assert real.get("/account", follow_redirects=False).headers["location"] == "/login"


def test_password_change_keeps_people_data_readable(real, db):
    setup_admin(real)
    db.add(Person(name_enc=crypto.encrypt("Test Person 1")))
    db.commit()

    r = real.post("/account/password", data={"current_password": "wrong password!!",
                                             "new_password": PW2, "new_password2": PW2})
    assert r.status_code == 400 and "Current password is wrong" in r.text
    r = real.post("/account/password", data={"current_password": PW, "new_password": "short",
                                             "new_password2": "short"})
    assert r.status_code == 400

    r = real.post("/account/password", data={"current_password": PW, "new_password": PW2,
                                             "new_password2": PW2})
    assert r.status_code == 200 and "Password changed" in r.text

    real.get("/logout")
    assert login(real, password=PW).status_code == 401
    assert login(real, password=PW2).status_code == 303
    person = db.query(Person).one()
    assert crypto.decrypt(person.name_enc) == "Test Person 1"


def test_wrapped_key_roundtrip():
    key = b"\x01" * 32
    wrapped = auth.wrap_key(key, PW, b"s" * 16)
    assert key not in wrapped
    assert auth.unwrap_key(wrapped, PW, b"s" * 16) == key
    with pytest.raises(Exception):
        auth.unwrap_key(wrapped, PW2, b"s" * 16)


