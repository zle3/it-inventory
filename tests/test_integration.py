"""End-to-end checks across areas with the real login, plus regressions found while driving the running app.
Fake people only."""
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from app import auth, crypto
from app.main import app
from app.models import Device, DeviceHistory, Person
from app.routers import auth as auth_router

ROOT = Path(__file__).resolve().parent.parent
PW = "integration passphrase 1"
PW2 = "integration passphrase 2"


@pytest.fixture
def real(client, monkeypatch):
    """Shared client with the real require_login and a locked data key."""
    app.dependency_overrides.pop(auth.require_login, None)
    crypto.set_key(None)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_DELAY", 0)
    return client


def test_full_flow_with_real_login(real, db):
    c = real
    assert c.post("/setup", data={"username": "admin", "password": PW, "password2": PW},
                  follow_redirects=False).status_code == 303
    # Every area's pages work behind the real dependency.
    for url in ("/devices", "/devices/new", "/imports", "/people", "/people/new", "/reports", "/account",
                "/reports/devices.csv", "/reports/people.csv", "/reports/history.csv", "/reports/export.zip"):
        assert c.get(url).status_code == 200, url
    csv = "serial,manufacturer,model,status,location\r\nCN0FAKE001,Dell,P2422H,In stock,HQ\r\n"
    assert c.post("/imports/csv", files={"file": ("d.csv", csv.encode(), "text/csv")}).status_code == 200
    dev = db.scalar(select(Device).where(Device.serial == "CN0FAKE001"))
    r = c.post("/people", data={"name": "Test Person 1", "email": "tp1@example.invalid"}, follow_redirects=False)
    pid = int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])
    assert c.post(f"/devices/{dev.id}/assign", data={"person_id": str(pid)}, follow_redirects=False).status_code == 303
    assert "Test Person 1" in c.get("/devices").text

    # Password change keeps the data key; names still decrypt after logout/login.
    assert c.post("/account/password", data={"current_password": PW, "new_password": PW2,
                                             "new_password2": PW2}).status_code == 200
    c.get("/logout", follow_redirects=False)
    assert not crypto.is_unlocked()
    assert c.get("/people", follow_redirects=False).headers["location"] == "/login"
    assert c.post("/login", data={"username": "admin", "password": PW2}, follow_redirects=False).status_code == 303
    assert "Test Person 1" in c.get("/people").text
    assert "Test Person 1" in c.get("/reports/people.csv").text

    # Nothing personal in plaintext rows or history.
    raw = db.scalar(select(Person)).name_enc
    assert b"Test Person" not in raw
    for h in db.scalars(select(DeviceHistory)):
        assert "Test Person" not in f"{h.old_value}{h.new_value}"


def test_people_import_accepts_spaced_headers(client, db):
    csv = "\ufeffName,Email,Employee ID,Department\r\nTest Person 7,tp7@example.invalid,T-0007,QA\r\n"
    assert client.post("/people/import", files={"file": ("p.csv", csv.encode(), "text/csv")}).status_code == 200
    p = db.scalar(select(Person))
    assert crypto.decrypt(p.employee_id_enc) == "T-0007"


def test_csv_timestamps_carry_utc_offset(client, db):
    client.post("/imports/csv", files={"file": ("d.csv", b"serial\r\nCN0FAKE002\r\n", "text/csv")})
    text = client.get("/reports/history.csv").text
    assert re.search(r",\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00,", text)


# ------------------------------------------------------------------ daily backups (loop mode of the backup service)

def _run_loop(tmp_path, existing_age_hours=None):
    """Run backup-loop.sh in loop mode with a fake pg_dump; a fake sleep records its argument and stops the loop."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "pg_dump").write_text("#!/bin/sh\necho '-- fake dump'\n")
    (bindir / "sleep").write_text(f"#!/bin/sh\necho \"$1\" > {tmp_path}/slept\nkill -TERM $PPID\n")
    for f in bindir.iterdir():
        f.chmod(0o755)
    backups = tmp_path / "backups"
    backups.mkdir()
    if existing_age_hours is not None:
        old = backups / "kotone-itsm-20200101-0000.sql.gz"
        old.write_bytes(b"x")
        t = time.time() - existing_age_hours * 3600
        os.utime(old, (t, t))
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "BACKUP_DIR": str(backups)}
    subprocess.run(["sh", str(ROOT / "scripts" / "backup-loop.sh")], env=env, capture_output=True, timeout=20)
    assert (tmp_path / "slept").read_text().strip() == "3600"  # checks again every hour
    return sorted(p.name for p in backups.glob("kotone-itsm-*.sql.gz"))


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_backup_loop_backs_up_at_start_when_none(tmp_path):
    assert len(_run_loop(tmp_path)) == 1


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_backup_loop_skips_when_recent(tmp_path):
    assert _run_loop(tmp_path, existing_age_hours=2) == ["kotone-itsm-20200101-0000.sql.gz"]


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_backup_loop_backs_up_after_a_day(tmp_path):
    assert len(_run_loop(tmp_path, existing_age_hours=25)) == 2


def test_backup_service_runs_with_the_app():
    compose = (ROOT / "docker-compose.yml").read_text()
    block = compose.split("\n  backup:\n", 1)[1].split("\nvolumes:", 1)[0]
    assert "restart: unless-stopped" in block and "backup-loop.sh" in block
