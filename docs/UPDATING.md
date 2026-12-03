# Updating Kotone ITSM

Nobody but the owner ever sees the live database. Developers (and AI assistants) fix bugs with fake data;
the owner deploys, rolls back and reports problems with three scripts.

## Developer workflow
1. Reproduce the bug with fake data (`Test Person 1`, made-up serials) in a test. Never ask for the live database,
   a backup or `.env`. Ask the owner for `sudo scripts/diagnose` output instead.
2. Fix it in your worktree, run `.venv/bin/python -m pytest -q`, commit.
3. `scripts/mq submit` - rebases on main, runs all tests, fast-forwards main.
4. Tell the owner to run `sudo scripts/update`.

### The migration rule
Any change to `app/models.py` ships with an Alembic migration in `migrations/versions/` in the same commit:

    DATABASE_URL=sqlite:///./dev.db .venv/bin/alembic upgrade head
    DATABASE_URL=sqlite:///./dev.db .venv/bin/alembic revision --autogenerate -m "add devices.foo"

Review the generated file, name it `000N_<what>.py` with `revision = "000N"`. Keep it portable (SQLite and PostgreSQL 17,
no raw dialect SQL); batch mode is on, so column changes work on SQLite. Data migrations must keep existing rows.
`tests/test_migrations.py` fails when models and migrations differ, so a model change without a migration cannot merge.
The app runs `alembic upgrade head` itself on startup. An old `dev.db` made before migrations existed: delete it.

## Owner workflow
Run from the repo folder.

| Task | Command |
|---|---|
| Install the newest code | `sudo scripts/update` |
| Once, on an install from before the rename to Kotone ITSM | `sudo scripts/migrate-project` (see README) |
| Undo the last update | `sudo scripts/rollback` (previous image + newest backup; asks you to type YES) |
| Restore a specific backup | `sudo scripts/rollback backups/<file>.sql.gz` |
| Report a problem | `sudo scripts/diagnose > diagnose.txt` and send that file |

`scripts/update` refuses to run with uncommitted changes, keeps the running image as `kotone-itsm-app:previous`, takes a
backup, builds, starts, and waits up to 60 s for `/health` to report the new version. If that fails it rolls back by
itself. Its log is `backups/update.log` (steps only, no data).

Backups: the app is backed up daily while it runs, and before every update. `scripts/diagnose` warns when the newest
backup is more than a day old. Rollback replaces the database with the backup: anything entered after it is lost.

## Never
- Share `.env` (it holds the database password and keys) or anything in `backups/` (they contain real people).
- Give a developer or AI access to the live database or its Docker volume.
- Add yourself or anyone to the `docker` group (that is root access); use `sudo` for the scripts.
- Edit files on the server by hand; changes arrive through the merge queue so `scripts/update` stays clean.
