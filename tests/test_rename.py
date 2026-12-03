"""Rename to Kotone ITSM: legacy data-key label upgrade, and scripts/migrate-project against a fake docker."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import auth, crypto
from app.models import AdminAccount

REPO = Path(__file__).resolve().parent.parent


def test_legacy_wrapped_key_unlocks_and_is_rewrapped(db):
    data_key, salt = os.urandom(32), os.urandom(16)
    nonce = os.urandom(12)
    legacy = nonce + AESGCM(auth._scrypt("fake password 1", salt)).encrypt(nonce, data_key, auth._LEGACY_WRAP_AAD)
    psalt = os.urandom(16)
    db.add(AdminAccount(username="admin", password_hash=auth.hash_password("fake password 1", psalt), password_salt=psalt,
                        key_salt=salt, wrapped_data_key=legacy))
    db.commit()
    crypto.set_key(None)
    assert auth.authenticate(db, "admin", "fake password 1") is not None
    assert crypto.is_unlocked()
    account = auth.get_account(db)
    assert account.wrapped_data_key != legacy
    assert auth._unwrap(account.wrapped_data_key, "fake password 1", salt) == (data_key, False)
    assert auth.authenticate(db, "admin", "wrong password!!") is None


FAKE_DOCKER = r"""#!/bin/bash
echo "docker $*" >> "$CALLS"
case "$*" in
  "volume inspect"*) [ -n "${MIGRATED:-}" ] && exit 0 || exit 1 ;;
  ps*service=db*) echo c1 ;;
  ps*) echo c1 c2 ;;
  exec*pg_dump*) echo "SELECT 1;" ;;
  "compose exec -T db psql"*) cat > /dev/null; exit "${FAIL_RESTORE:-0}" ;;
esac
exit 0
"""


def _run(tmp_path, **env):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "migrate-project", repo / "scripts")
    (repo / ".env").write_text("POSTGRES_PASSWORD=fake\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True)
    version = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=repo, capture_output=True, text=True,
                             check=True).stdout.strip()
    (repo / ".gitignore").write_text("backups/\n.gitignore\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fakes = {"docker": FAKE_DOCKER, "id": "#!/bin/sh\necho 0\n", "chown": "#!/bin/sh\nexit 0\n",
             "curl": f'#!/bin/sh\necho \'{{"status":"ok","version":"{version}"}}\'\n'}
    for name, body in fakes.items():
        (bindir / name).write_text(body)
        (bindir / name).chmod(stat.S_IRWXU)
    calls = tmp_path / "calls"
    calls.touch()
    r = subprocess.run([str(repo / "scripts" / "migrate-project")], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "CALLS": str(calls), **env})
    return r, calls.read_text().splitlines(), repo


def test_migrate_project_success(tmp_path):
    r, calls, repo = _run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "MIGRATION OK" in r.stdout
    order = [c for c in calls if c.split()[1] in ("exec", "stop", "compose")]
    assert order[0].startswith("docker exec c1 pg_dump -U inventory -d inventory")
    assert order[1] == "docker stop c1 c2"
    assert order[2] == "docker compose up -d --wait db" and order[3].startswith("docker compose exec -T db psql")
    assert "-U itsm -d itsm" in order[3]
    assert not any(c.startswith(("docker rm", "docker volume rm", "docker compose down")) for c in calls)
    dumps = list((repo / "backups").glob("migrate-*.sql.gz"))
    assert len(dumps) == 1 and stat.S_IMODE(dumps[0].stat().st_mode) == 0o600


def test_migrate_project_failure_restores_old_stack(tmp_path):
    r, calls, _ = _run(tmp_path, FAIL_RESTORE="3")
    assert r.returncode == 1 and "MIGRATION FAILED" in r.stdout
    assert "docker compose down -v" in calls and calls[-1] == "docker start c1 c2"
    assert not any("build" in c for c in calls)


def test_migrate_project_runs_once(tmp_path):
    r, calls, _ = _run(tmp_path, MIGRATED="1")
    assert r.returncode == 0 and "Already migrated" in r.stdout
    assert not any(c.startswith(("docker stop", "docker exec")) for c in calls)


def test_update_refuses_before_migration():
    update = (REPO / "scripts" / "update").read_text()
    assert "label=com.docker.compose.project=it-inventory" in update and "scripts/migrate-project" in update
    assert "name: kotone-itsm" in (REPO / "docker-compose.yml").read_text()
