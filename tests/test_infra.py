"""Infra checks: compose exposes only the app on 127.0.0.1, image runs non-root, backups behave.

Line-based parsing on purpose (no yaml dependency).
"""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = (ROOT / "docker-compose.yml").read_text()
DOCKERFILE = (ROOT / "Dockerfile").read_text()


def services() -> dict[str, list[str]]:
    """Map service name -> its lines (everything indented under it in the top-level services: block)."""
    out: dict[str, list[str]] = {}
    in_services = False
    current = None
    for line in COMPOSE.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_services = line.rstrip() == "services:"
            current = None
            continue
        if not in_services:
            continue
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            current = m.group(1)
            out[current] = []
        elif current:
            out[current].append(line)
    return out


def has_key(lines: list[str], key: str) -> bool:
    return any(re.match(rf"^\s+{key}:", line) for line in lines)


def port_mappings(lines: list[str]) -> list[str]:
    ports, inside, indent = [], False, 0
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("ports:"):
            inside, indent = True, len(line) - len(stripped)
            continue
        if inside:
            if stripped.startswith("- ") and len(line) - len(stripped) >= indent:
                ports.append(stripped[2:].strip().strip("\"'"))
            else:
                inside = False
    return ports


def test_compose_has_expected_services():
    assert {"db", "app", "backup"} <= set(services())


def test_app_port_binds_localhost_only():
    ports = port_mappings(services()["app"])
    assert ports == ["127.0.0.1:8080:8000"]
    for p in ports:
        assert p.startswith("127.0.0.1:")
    assert "0.0.0.0" not in COMPOSE


def test_db_publishes_no_ports():
    assert not has_key(services()["db"], "ports")


def test_backup_service_exists_and_publishes_no_ports():
    backup = services()["backup"]
    assert not has_key(backup, "ports")
    text = "\n".join(backup)
    assert "postgres:17-alpine" in text
    assert "./scripts/backup-loop.sh:/backup-loop.sh:ro" in text
    assert "./backups:/backups" in text
    assert "restart: unless-stopped" in text
    assert "service_healthy" in text


def test_every_published_port_is_localhost():
    for name, lines in services().items():
        for p in port_mappings(lines):
            assert p.startswith("127.0.0.1:"), (name, p)


def test_db_uses_named_volume_and_secret_from_env():
    db = "\n".join(services()["db"])
    assert "pgdata:/var/lib/postgresql/data" in db
    assert "${POSTGRES_PASSWORD" in db
    assert "pg_isready" in db


def test_app_healthcheck_and_database_url():
    app = "\n".join(services()["app"])
    assert "/health" in app
    assert "postgresql+psycopg2://inventory:${POSTGRES_PASSWORD}@db:5432/inventory" in app


def test_dockerfile_non_root_no_access_log_version():
    assert "FROM python:3.14-slim" in DOCKERFILE
    assert re.search(r"^USER (?!root)\S+", DOCKERFILE, re.M)
    assert "--no-access-log" in DOCKERFILE
    assert "pip install --no-cache-dir -r requirements.txt" in DOCKERFILE
    assert "requirements-dev" not in DOCKERFILE
    assert "ARG APP_VERSION" in DOCKERFILE and "ENV APP_VERSION" in DOCKERFILE


def test_dockerignore_keeps_secrets_and_backups_out():
    ignored = (ROOT / ".dockerignore").read_text().split()
    for entry in (".env", "backups/", ".git", ".venv/"):
        assert entry in ignored


def test_psycopg2_pinned():
    reqs = (ROOT / "requirements.txt").read_text()
    assert re.search(r"^psycopg2-binary==\d+\.\d+\.\d+$", reqs, re.M)
    assert "pytest" not in reqs


def test_scripts_syntax():
    for script in ("init-env", "backup"):
        subprocess.run(["bash", "-n", str(ROOT / "scripts" / script)], check=True)
    subprocess.run(["sh", "-n", str(ROOT / "scripts" / "backup-loop.sh")], check=True)


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_backup_once_naming_mode_retention_and_log(tmp_path):
    """Run the backup script against a fake pg_dump (no database involved)."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "pg_dump"
    fake.write_text("#!/bin/sh\necho '-- fake dump of device rows'\n")
    fake.chmod(0o755)
    backups = tmp_path / "backups"
    backups.mkdir()
    for i in range(35):  # older backups that retention must prune down to 30 in total
        old = backups / f"inventory-2020010{i // 10}-{i:04d}.sql.gz"
        old.write_bytes(b"x")
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "BACKUP_DIR": str(backups)}
    r = subprocess.run(["sh", str(ROOT / "scripts" / "backup-loop.sh"), "--once"],
                       env=env, capture_output=True, text=True, check=True)
    new = Path(r.stdout.strip().splitlines()[-1])
    assert re.fullmatch(r"inventory-\d{8}-\d{4}\.sql\.gz", new.name)
    assert new.exists() and new.stat().st_size > 0
    assert stat.S_IMODE(new.stat().st_mode) == 0o600
    files = sorted(backups.glob("inventory-*.sql.gz"))
    assert len(files) == 30 and new in files
    assert not (backups / "inventory-20200100-0000.sql.gz").exists()
    log = (backups / "backup.log").read_text().strip().splitlines()
    assert len(log) == 1 and log[0].endswith(" ok") and new.name in log[0]
    assert "fake dump" not in (backups / "backup.log").read_text()


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")
def test_backup_failure_is_logged(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "pg_dump"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    backups = tmp_path / "backups"
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "BACKUP_DIR": str(backups)}
    r = subprocess.run(["sh", str(ROOT / "scripts" / "backup-loop.sh"), "--once"],
                       env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert list(backups.glob("inventory-*")) == []
    assert list(backups.glob(".*partial")) == []
    assert (backups / "backup.log").read_text().strip().endswith(" failed")


def test_env_example_lists_compose_variables_with_placeholders_only():
    example = (ROOT / ".env.example").read_text()
    keys = dict(re.findall(r"^#?\s*([A-Z_]+)=(.*)$", example, re.M))
    for name in set(re.findall(r"\$\{([A-Z_]+)", COMPOSE)):
        assert name in keys, name
    assert keys["POSTGRES_PASSWORD"].startswith("change-me")
    for name in ("DATABASE_URL", "LENOVO_LOOKUP", "ALLOWED_HOSTS"):
        assert name in keys and name in (ROOT / "app" / "config.py").read_text()


def test_package_script_uses_tracked_files_only_and_dist_is_ignored():
    script = (ROOT / "scripts" / "package").read_text()
    assert "git -C \"$REPO\" archive" in script and "portable-check" in script
    assert os.access(ROOT / "scripts" / "package", os.X_OK)
    assert "dist/" in (ROOT / ".gitignore").read_text().split()
    assert "dist/" in (ROOT / ".dockerignore").read_text().split()
    assert "scripts/package" in (ROOT / "scripts" / "mq").read_text()
