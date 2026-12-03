# Working on IT Inventory

Barebones local inventory for IT equipment. FastAPI + SQLAlchemy + Jinja, PostgreSQL in Docker, SQLite for local dev/tests.

## Privacy rule (non-negotiable)
- Personal data (people, assignments) is encrypted with `app.crypto`. Never store a name, email or employee id in plaintext, logs, history rows or error messages.
- Developers and AI agents never read the live database or its Docker volume. Tests use fake people only.
- The only real-world data agents may handle is device data (serial numbers, specs, warranty).

## File ownership
Each area edits only its own files. Shared files (`app/models.py`, `app/history.py`, `app/filters.py`,
`app/crypto.py`, `app/web.py`, `app/main.py`, `app/templates/base.html`, `tests/conftest.py`) change only if your area
cannot work without it; keep such changes minimal and additive.

| Area | Files |
|---|---|
| devices | `app/routers/devices.py`, `app/templates/devices/`, `tests/test_devices.py` |
| lenovo + import | `app/lenovo.py`, `app/routers/imports.py`, `app/templates/imports/`, `tests/test_lenovo.py`, `tests/test_imports.py`, `tests/fixtures/` |
| reports | `app/routers/reports.py`, `app/templates/reports/`, `tests/test_reports.py` |
| people | `app/routers/people.py`, `app/templates/people/`, `tests/test_people.py` |
| auth | `app/auth.py`, `app/routers/auth.py`, `app/templates/auth/`, `tests/test_auth.py` |
| settings | `app/site_settings.py`, `app/routers/settings.py`, `app/templates/settings.html`, `tests/test_settings.py`, `docs/PORTABILITY.md` |
| infra | `Dockerfile`, `docker-compose.yml`, `README.md`, `scripts/init-env`, `scripts/backup`, `scripts/package`, `.env.example`, `.dockerignore`, `tests/test_infra.py` |
| reviews | `app/checklist.py`, `app/routers/reviews.py`, `app/templates/reviews/`, `tests/test_reviews.py` |
| purchasing | `app/purchasing.py`, `app/routers/purchasing.py`, `app/templates/purchasing/`, `app/static/purchasing.js`, `tests/test_purchasing.py` |
| tickets | `app/tickets.py`, `app/routers/tickets.py`, `app/templates/tickets/`, `app/static/tickets.js`, `tests/test_tickets.py` |
| export | `app/export.py`, `tests/test_export.py` (every table in `/reports/export.zip`; a new module's table needs nothing here) |
| updates | `alembic.ini`, `migrations/`, `app/migrate.py`, `app/routers/health.py`, `scripts/update`, `scripts/rollback`, `scripts/diagnose`, `scripts/migrate-project`, `docs/UPDATING.md`, `tests/test_migrations.py`, `tests/test_rename.py` |

## Rules of the code
- Every device field change goes through `app.history.apply_changes` (or `record_assignment`), so history and manual-override locks stay correct.
- Lifecycles (device status transitions, the assigned/disposal rule, review and lookup states) live in `app/lifecycle.py`; `apply_changes`/`record_assignment` enforce them and raise `IllegalTransition`.
- List views and CSV reports both use `app.filters.DeviceFilter`.
- Every page route depends on `app.auth.require_login`.
- No JavaScript frameworks, no CSS frameworks. Plain HTML forms.
- No organization-specific literals in code, migrations or tests (company names, people, internal paths, vendor
  accounts, prices, real serials). Per-site values go on the Settings page (`app/site_settings.py`, add a key with
  a migration) or are looked up at run time; seeds stay generic examples. See `docs/PORTABILITY.md`.

## Updating without touching live data
Nobody but the owner ever sees the live database. So:
- Any change to `app/models.py` must ship with an Alembic migration in `migrations/versions/` and keep `tests/test_migrations.py` passing
  (upgrade from an older schema with fake rows preserves data; models and migrations stay in sync).
- The owner deploys with `sudo scripts/update` (backup, build, migrate, health check, automatic rollback on failure).
- Bugs are reported with `sudo scripts/diagnose` output (versions, row counts, errors; no records) and reproduced with fake data.
- Application logs must never contain personal data or request query strings.

## Merge queue
Work in your own worktree on your own branch, commit, then run `scripts/mq submit` from the worktree.
It rebases onto main, runs `pytest`, checks the app imports, and fast-forwards main. On rejection, fix and resubmit.
After the merge it runs `scripts/package` (portable `.7z` in `dist/`, leak-checked by `tools/portable-check`). A `REJECT-PACKAGE` line means the merge stands but no package was written: remove the flagged data and run `scripts/package`.
Tests: `../kotone-itsm/.venv/bin/python -m pytest -q` (shared venv in the main checkout).
