# Portability

The code holds no organization-specific data, so the app can move to another site or organization as is.

## Where site data lives

- **The database**: devices, people (encrypted), supplies, the purchasing guideline, and the Settings page values.
- **`.env`**: secrets and host settings (database password, data key, allowed hosts). Made by `scripts/init-env`.
- **Settings page** (`/settings`, behind the normal login): per-site values the code used to hard-code:
  - AD add-to-OU script path (`ad_script_path`)
  - AD description marker (`ad_description_marker`)
  - Guideline default title (`guideline_default_title`)
  - Guideline .docx author (`guideline_author`)

A fresh install seeds generic example supplies and an example purchasing guideline (placeholder links, no prices,
"ATTN: <department>" shipping text). Edit them in the app to match the new site.

## Moving to a new site

Copy the code (a `git clone`) only. Do not copy:

- `.env` (secrets and the data key of the old site)
- `backups/` (database dumps)
- `data/` (the database volume)
- any database file or dump (`*.db`, `*.sql`, `*.sql.gz`)
- CSV exports of devices or people

Then run `scripts/init-env`, start the app, create the admin account, and fill in the Settings page.
