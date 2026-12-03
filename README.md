# Kotone ITSM

One local web app with modules for IT work: **IT Inventory** and **Tickets** today (IPAM, racks and floor plans
later), sharing one login, one theme, one Settings page and one full data export (`/reports/export.zip`: every table
as CSV plus `data.json`, so all data can move to other software). The 9-dot button in the top bar switches modules.
Docker project `kotone-itsm` (pinned with `name:` in `docker-compose.yml`, so the folder name does not matter), Postgres
user and database `itsm`.

**Upgrading an install from before the rename** (Docker project `it-inventory`, user and database `inventory`): run
`sudo scripts/migrate-project` once instead of `sudo scripts/update`. It dumps the old database, stops the old
containers, restores into the new project, and checks health; any failure starts the old stack again. Nothing old is
deleted: it prints the commands for that. Everyone logs in once more (the session cookie was renamed). Until it has
run, `scripts/update` refuses.

**IT Inventory** module: devices (serials, specs, Lenovo warranty
lookups, status, location, disposition), the people they are assigned to, full change history, CSV
imports and reports. FastAPI + server-rendered HTML forms, PostgreSQL in Docker, runs on one PC
under Ubuntu WSL.

## Privacy model

- **People data is encrypted.** Names, emails, employee ids and departments are stored only
  encrypted (`app/crypto.py`). The data key is wrapped with the admin password; it is unwrapped at
  login and held only in the app's memory. Logs, history rows, error messages and URLs never
  contain personal data, and the app runs without access logs (query strings stay out of logs).
- **Root-only storage.** The database lives in a Docker volume and `.env` (database password) is
  `root:root`, mode 600. Backups in `backups/` are root-only too.
- **No `docker` group.** Your user is deliberately *not* added to the `docker` group: membership is
  root-equivalent. Every Docker command is run with `sudo`.
- **Local only.** The app port is bound to `127.0.0.1:8080` inside WSL, so it is reachable only at
  <http://localhost:8080> from this PC, not from the network. The database publishes no ports.

> **WARNING: do not lose the admin password.** Without it the people data (names, emails, ids,
> departments, who has which device) cannot be decrypted by anyone. There is no recovery. Device
> data is not affected.

## Install (Ubuntu on WSL)

```sh
sudo apt-get install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
cd kotone-itsm
sudo scripts/init-env               # once: creates .env with a random database password
sudo docker compose up -d --build
```

Open <http://localhost:8080/setup> and create the admin password (first run only). After that,
log in at <http://localhost:8080/login>.

`scripts/init-env` refuses to overwrite an existing `.env`: a new password would lock the app out
of its existing database.

## Backups

- **Daily, automatic.** The `backup` service runs while the stack is up. On start it backs up
  immediately if the newest backup is older than 24 hours (or there is none), then every 24 hours.
- **Files:** `backups/kotone-itsm-YYYYmmdd-HHMM.sql.gz` (time in UTC), mode 600, directory root-only. Backups from before
  the rename (`inventory-*.sql.gz`) are kept, never pruned, and still restore with `scripts/rollback`.
  The newest 30 backup files are kept; older ones are deleted.
- **Status:** `sudo tail backups/backup.log` shows one line per run (time, file, size, ok/failed).
- **On demand:** `sudo scripts/backup` (same naming; prints the new file's path).
- **Restore:** use `sudo scripts/rollback` (see [docs/UPDATING.md](docs/UPDATING.md)).

Backups contain people data only in encrypted form, but device data (serials, specs, locations)
in plaintext. Keep `backups/` private and copy it only to storage you control. A backup is
useless for people data without the admin password that was valid when it was taken.

## Updating

`sudo scripts/update` backs up, rebuilds, migrates, checks `/health` and rolls back automatically
on failure. Details, rollback and bug reporting (`sudo scripts/diagnose`): [docs/UPDATING.md](docs/UPDATING.md).

## Export everything (migration to another system)

Logged in, open <http://localhost:8080/reports/export.zip>: every table as CSV. It can contain
people data readable for the logged-in admin, so treat the file as personal data.

## Portable package

Every merge through `scripts/mq` also writes `dist/kotone-itsm-<yyyymmdd>-<shortsha>.7z` (run `scripts/package` by
hand for the same). It holds only the files tracked in git (`git archive`), so `.env`, `backups/` and local
databases never go in. Before the archive is written, `tools/portable-check` scans the staged files for site
data (`.env`, `*.db`, `backups/`, secrets, private keys) and for company terms from a local denylist
(`~/.config/portable-denylist.txt`, never committed); any hit means no archive. A new organization unpacks it,
then follows "Install" below (`sudo scripts/init-env` creates its own `.env`; `.env.example` lists the keys)
and fills in its own values on the Settings page.

## Development

Local development and tests use SQLite and fake people only. Never point a dev setup at the live
database.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
DATABASE_URL=sqlite:///./dev.db LENOVO_LOOKUP=0 .venv/bin/uvicorn app.main:app --reload --no-access-log
```

Contributor rules (file ownership, history, privacy) are in [AGENTS.md](AGENTS.md).

### Merge queue

Work on a branch in your own worktree, commit, then:

```sh
scripts/mq submit   # rebase onto main, run all tests, build check, fast-forward main
scripts/mq log      # show queue history
```

On rejection (conflict or failing tests), fix, commit and submit again.

## Tickets module

`/tickets`: import the ticketing system's CSV or TSV export; each import syncs the list (numbers missing from the
export are deleted, new ones added, existing rows and your notes untouched). Per ticket: summary (from the export at
first import, then yours), topic / system, blocker, owner, ideal resolution, and age since first import. Sort by
number or age, search, edits save as you type. The export's column headers are site settings (Settings page:
"Tickets: number column", "Tickets: summary column"). Ticket text can name people, so it is encrypted like People and
needs the unlocked data key.

