"""Privacy and security review: regression tests across all areas. Fake people only."""
import csv
import io
import logging
import re
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from app import auth, crypto
from app.history import record_assignment
from app.main import app
from app.models import AdminAccount, Device, DeviceHistory, Person
from app.routers import auth as auth_router
from app.routers.reports import cell

ROOT = Path(__file__).resolve().parent.parent
PW = "correct horse battery"
NAME, EMAIL, EMP, DEPT = "Test Person 1", "test.person1@example.invalid", "EMP-TEST-0001", "Test Dept Zeta"
PUBLIC = {"/setup", "/login", "/health"}


@pytest.fixture
def real(client, monkeypatch):
    """Shared client with the real require_login and a locked data key."""
    app.dependency_overrides.pop(auth.require_login, None)
    crypto.set_key(None)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_DELAY", 0)
    return client


def _setup(c):
    return c.post("/setup", data={"username": "admin", "password": PW, "password2": PW}, follow_redirects=False)


def _login(c):
    return c.post("/login", data={"username": "admin", "password": PW}, follow_redirects=False)


def _api_routes(routes):
    """Every APIRoute, also inside included routers (FastAPI >= 0.16x wraps them lazily)."""
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif (inner := getattr(r, "original_router", None)) is not None:
            assert not getattr(getattr(r, "include_context", None), "prefix", ""), "prefix not handled"
            yield from _api_routes(inner.routes)


def _route_calls():
    for r in _api_routes(app.routes):
        path = re.sub(r"\{[^}]+\}", "1", r.path)
        for m in sorted(r.methods - {"HEAD"}):
            yield r.path, m, path


def _assert_all_protected(c, expected_location):
    checked = 0
    for raw, method, path in _route_calls():
        if raw in PUBLIC or raw == "/":
            continue
        r = c.request(method, path, follow_redirects=False)
        assert r.status_code == 303, f"{method} {raw} answered {r.status_code} while logged out"
        # /logout needs no session: it only clears the cookie and always goes to /login.
        want = "/login" if raw == "/logout" else expected_location
        assert r.headers["location"] == want, f"{method} {raw}"
        checked += 1
    assert checked > 25  # every area's routes are really enumerated


def test_every_route_requires_login(real, db):
    # No account yet: everything except the public routes goes to /setup.
    _assert_all_protected(real, "/setup")
    _setup(real)
    real.cookies.clear()
    # Account exists, no cookie: /login.
    _assert_all_protected(real, "/login")
    # Valid cookie but key not loaded (e.g. after a restart): still /login.
    _login(real)
    crypto.set_key(None)
    _assert_all_protected(real, "/login")
    # "/" only redirects and returns no data.
    r = real.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.text == ""


def test_health_reveals_nothing(real, db):
    _setup(real)
    db.add(Person(name_enc=crypto.encrypt(NAME)))
    db.add(Device(serial="PRIVTEST1"))
    db.commit()
    real.cookies.clear()
    r = real.get("/health")
    assert r.status_code == 200 and set(r.json()) == {"status", "version", "schema"}
    assert "PRIVTEST1" not in r.text and NAME not in r.text


def test_setup_cannot_be_rerun(real, db):
    _setup(real)
    real.cookies.clear()
    r = real.post("/setup", data={"username": "other", "password": "y" * 20, "password2": "y" * 20},
                  follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert [a.username for a in db.query(AdminAccount).all()] == ["admin"]


def test_unauthenticated_logout_does_not_wipe_key(real):
    """Finding: GET /logout used to wipe the data key for anyone (any web page could lock the app)."""
    _setup(real)
    assert crypto.is_unlocked()
    good = real.cookies.get(auth.COOKIE_NAME)
    real.cookies.clear()
    real.get("/logout", follow_redirects=False)
    assert crypto.is_unlocked()
    real.cookies.set(auth.COOKIE_NAME, "admin.1.forged")
    real.get("/logout", follow_redirects=False)
    assert crypto.is_unlocked()
    real.cookies.set(auth.COOKIE_NAME, good)
    real.get("/logout", follow_redirects=False)
    assert not crypto.is_unlocked()


def test_old_cookie_invalid_after_logout_and_relogin(real):
    """Finding: a copied cookie stayed valid after logout once the admin logged in again."""
    _setup(real)
    stolen = real.cookies.get(auth.COOKIE_NAME)
    real.get("/logout")
    _login(real)
    assert real.get("/account").status_code == 200
    real.cookies.set(auth.COOKIE_NAME, stolen)
    assert real.get("/account", follow_redirects=False).headers["location"] == "/login"


def test_password_change_ends_other_sessions_keeps_own(real):
    _setup(real)
    other = real.cookies.get(auth.COOKIE_NAME)
    new = "another long passphrase"
    r = real.post("/account/password", data={"current_password": PW, "new_password": new, "new_password2": new})
    assert r.status_code == 200
    assert real.get("/account").status_code == 200  # fresh cookie for this browser
    real.cookies.set(auth.COOKIE_NAME, other)
    assert real.get("/account", follow_redirects=False).headers["location"] == "/login"


def test_session_cookie_flags_and_expiry(real):
    r = _setup(real)
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc and "path=/" in sc and "max-age=43200" in sc
    username, issued, sig = real.cookies.get(auth.COOKIE_NAME).rsplit(".", 2)
    assert auth.read_session(f"{username}.{int(issued) - 1}.{sig}") is None  # signature covers time
    assert auth.read_session(auth.make_session("admin", now=time.time() + 3600)) is None  # future


def test_data_key_never_stored_in_plaintext(real, db):
    _setup(real)
    key = crypto._key
    acct = db.query(AdminAccount).one()
    for v in (acct.wrapped_data_key, acct.password_hash, acct.key_salt, acct.password_salt):
        assert key not in v
    assert PW.encode() not in acct.wrapped_data_key and PW.encode() not in acct.password_hash


def _all_db_bytes(db):
    out = []
    for table in ("people", "devices", "device_history", "admin_account"):
        for row in db.connection().exec_driver_sql(f"SELECT * FROM {table}"):
            for v in row:
                out.append(v if isinstance(v, bytes) else str(v).encode())
    return b"\n".join(out)


def test_personal_data_never_plaintext_in_db_urls_or_logs(client, db, caplog):
    caplog.set_level(logging.DEBUG)
    r = client.post("/people", data={"name": NAME, "email": EMAIL, "employee_id": EMP, "department": DEPT},
                    follow_redirects=False)
    assert r.status_code == 303
    locations = [r.headers["location"]]
    pid = int(re.search(r"/people/(\d+)", r.headers["location"]).group(1))
    d = Device(serial="PRIVTEST2", status="In stock")
    db.add(d)
    db.commit()
    r = client.post(f"/devices/{d.id}/assign", data={"person_id": str(pid)}, follow_redirects=False)
    locations.append(r.headers["location"])
    r = client.post(f"/people/{pid}", data={"name": NAME + "x", "email": EMAIL, "employee_id": EMP,
                                             "department": DEPT}, follow_redirects=False)
    locations.append(r.headers["location"])
    r = client.post("/people/search", data={"q": NAME})
    assert NAME in r.text  # it works, but via POST body
    csv_text = "name,email,employee_id,department\r\nTest Person 2,tp2@example.invalid,EMP-TEST-0002,Test Dept Zeta\r\n"
    client.post("/people/import", files={"file": ("p.csv", csv_text.encode(), "text/csv")})

    blob = _all_db_bytes(db)
    for secret in (NAME, EMAIL, EMP, DEPT, "Test Person 2", "tp2@example.invalid", "EMP-TEST-0002"):
        assert secret.encode() not in blob, "plaintext personal data in the database"
        assert secret not in caplog.text
        for loc in locations:
            assert secret not in loc and "@" not in loc
    hist = db.query(DeviceHistory).filter_by(field="assigned_person").one()
    assert hist.new_value == f"person:{pid}"


def test_locked_pages_show_no_names(client, db):
    p = Person(name_enc=crypto.encrypt(NAME))
    db.add(p)
    db.flush()
    d = Device(serial="PRIVTEST3")
    db.add(d)
    db.flush()
    record_assignment(db, d, p.id, "test")
    db.commit()
    crypto.set_key(None)  # require_login is bypassed here; simulate a locked key
    for path in ("/devices", f"/devices/{d.id}", "/people", f"/people/{p.id}", "/reports/people.csv",
                 "/reports/devices.csv", "/reports/export.zip", "/reports/history.csv"):
        r = client.get(path)
        assert r.status_code in (200, 423), path
        assert NAME not in r.text


def test_export_zip_excludes_admin_account(real, db):
    _setup(real)
    acct = db.query(AdminAccount).one()
    r = real.get("/reports/export.zip")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert not any("admin" in n for n in z.namelist())
    body = b"".join(z.read(n) for n in z.namelist())
    assert acct.password_hash.hex().encode() not in body and b"wrapped_data_key" not in body


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", " =1+1", "\n=HYPERLINK(\"x\")",
                                   "  @cmd"])
def test_csv_cells_neutralise_formulas(value):
    assert cell(value).startswith("'")


def test_csv_exports_neutralise_formulas_end_to_end(client, db):
    p = Person(name_enc=crypto.encrypt(" =HYPERLINK(\"http://x\")"), email_enc=crypto.encrypt("@x"))
    db.add(p)
    db.add(Device(serial="PRIVTEST4", notes="=cmd|' /C calc'!A0", location=" -2+3"))
    db.commit()
    for path in ("/reports/people.csv", "/reports/devices.csv", "/reports/history.csv", "/reports/export.zip"):
        r = client.get(path)
        assert r.status_code == 200
        texts = ([zipfile.ZipFile(io.BytesIO(r.content)).read(n).decode("utf-8-sig")
                  for n in zipfile.ZipFile(io.BytesIO(r.content)).namelist() if n.endswith(".csv")]
                 if path.endswith(".zip") else [r.content.decode("utf-8-sig")])
        for t in texts:
            for row in csv.reader(io.StringIO(t)):
                for c in row:
                    assert not c.lstrip(" \t\r\n").startswith(("=", "+", "@")) or c.startswith("'"), (path, c)
                    if c.startswith("-") and not re.fullmatch(r"-?\d+(\.\d+)?", c):
                        pytest.fail(f"{path}: unquoted cell {c!r}")


def test_assign_referer_open_redirect(client, db):
    p = Person(name_enc=crypto.encrypt(NAME))
    d = Device(serial="PRIVTEST5")
    db.add_all([p, d])
    db.commit()
    for ref in ("http://evil.example/x", "//evil.example/x", "http://testserver//evil.example/x",
                "http://testserver/\\evil.example", "javascript:alert(1)"):
        r = client.post(f"/devices/{d.id}/assign", data={"person_id": ""}, headers={"referer": ref},
                        follow_redirects=False)
        loc = r.headers["location"]
        assert loc.startswith("/") and not loc.startswith("//") and "evil" not in loc, (ref, loc)
    r = client.post("/devices/bulk", data={"back": "//evil.example/devices"}, follow_redirects=False)
    assert r.headers["location"].startswith("/devices")


def test_sort_and_filter_params_are_not_sql(client, db):
    db.add(Device(serial="PRIVTEST6"))
    db.commit()
    for params in ({"sort": "serial; DROP TABLE devices--"}, {"sort": "id desc, (select 1)"},
                   {"q": "' OR 1=1 --"}, {"status": "x' OR '1'='1"}, {"warranty": "1;--"}, {"dir": "desc;--"}):
        assert client.get("/devices", params=params).status_code == 200
        assert client.get("/reports/devices.csv", params=params).status_code == 200
    r = client.get("/devices", params={"q": "' OR 1=1 --"})
    assert "PRIVTEST6" not in r.text
    assert db.query(Device).count() == 1


def test_user_values_are_html_escaped(client, db):
    xss = "<script>alert(1)</script>"
    p = Person(name_enc=crypto.encrypt(xss))
    d = Device(serial="PRIVTEST7", notes=xss, location=xss)
    db.add_all([p, d])
    db.commit()
    record_assignment(db, d, p.id, "test")
    db.commit()
    for path in ("/devices", f"/devices/{d.id}", "/people", f"/people/{p.id}"):
        r = client.get(path)
        assert xss not in r.text and "&lt;script&gt;" in r.text, path


def test_no_safe_filter_in_templates():
    for t in (ROOT / "app" / "templates").rglob("*.html"):
        src = t.read_text()
        assert "|safe" not in src.replace(" ", "") and "autoescape false" not in src, t


def test_security_headers(client):
    r = client.get("/devices")
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    # Scripts only from the app's own files: no inline, eval or outside scripts.
    assert "script-src 'self';" in r.headers["content-security-policy"]
    assert "unsafe-inline' ;" not in r.headers["content-security-policy"].split("style-src")[0]
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_no_outbound_hosts_except_lenovo():
    urls = []
    for f in (ROOT / "app").rglob("*.py"):
        urls += re.findall(r"https?://[^\s\"')]+", f.read_text())
    # Vendor support pages the device page links to; the browser opens them, the app never calls them.
    link_only = ("www.dell.com", "support.hp.com", "www.asus.com")
    for u in urls:
        host = re.match(r"https?://([^/:]+)", u).group(1)
        assert host.endswith("lenovo.com") or host in ("127.0.0.1", "localhost") or host in link_only, u
    # httpx is used only by app.lenovo; no other module opens network connections.
    for f in (ROOT / "app").rglob("*.py"):
        imports = re.findall(r"^\s*(?:import|from)\s+([\w.]+)", f.read_text(), re.M)
        net = {m for m in imports if m.split(".")[0] in ("socket", "httpx", "requests", "urllib3", "aiohttp")
               or m.startswith(("urllib.request", "http.client"))}
        assert not net or (f.name == "lenovo.py" and net == {"httpx"}), (f, net)


def test_compose_binds_localhost_and_db_unpublished():
    text = (ROOT / "docker-compose.yml").read_text()
    ports = re.findall(r"^\s*-\s*\"?([^\"\n]*:\d+)\"?\s*$", text, re.M)
    port_lines = [p for p in ports if re.search(r":\d+$", p) and not p.startswith(".")]
    assert port_lines == ["127.0.0.1:8080:8000"], port_lines
    db_block = text.split("\n  db:")[1].split("\n  app:")[0]
    assert "ports" not in db_block and "expose" not in db_block
    assert "--no-access-log" in (ROOT / "Dockerfile").read_text()


def test_lenovo_fixtures_use_fake_serials():
    """The repository is published: recorded Lenovo responses must carry made-up serials, never real ones."""
    import json
    from pathlib import Path
    for path in (Path(__file__).parent / "fixtures").glob("lenovo_*_*.json"):
        serial = path.stem.rsplit("_", 1)[1]
        if serial == "notfound":  # the "unknown serial" response
            continue
        assert "FAKE" in serial, f"{path.name}: rename to a made-up serial like PF0FAKE9"
        text = path.read_text(encoding="utf-8")
        json.loads(text)
        assert '"requestId"' not in text or "FAKE" in json.loads(text).get("requestId", "FAKE"), path.name
