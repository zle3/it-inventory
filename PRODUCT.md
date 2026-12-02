# Product

A local web app for tracking IT equipment in a small organization. It runs on one PC, is reachable only from that machine, and is meant to be portable: nothing in code is specific to one company.

## Users
One IT administrator (single admin login). Not a multi-tenant or public service.

## What it does
- **Scan:** add or update a device by scanning or typing a serial or barcode; choose device type and status at scan time; an existing device is updated, not duplicated.
- **Devices:** list, filter, edit; every field change is recorded in history. Lifecycle statuses (New through Deployed, Repair, and end-of-life statuses) with allowed transitions in `app/lifecycle.py`; assignment is tied to status.
- **Lenovo lookup:** warranty and spec lookup by Lenovo serial, with lookup states and a manual-override lock.
- **Bulk edit:** change a field on many devices at once; a blank field leaves values unchanged.
- **People and assignment:** encrypted storage; assign by name.
- **AD helper commands:** generates PowerShell/Active Directory commands for the admin to run elsewhere (the app runs none of them).
- **Reports and import:** CSV imports, CSV reports sharing the list filters, supplies, reviews/checklists.
- **Settings page:** per-site values (names, defaults) stored in the database, so the code stays generic.

## Principles
- Privacy first: people data encrypted, never in logs, history or errors; developers and agents never see live data.
- Barebones: plain HTML forms, no JS or CSS frameworks.
- Portable: a leak-checked `.7z` package is built after every merge; no company names, domains, people, prices or real serials in code, migrations or tests.
- Updates never need the live data seen by anyone but the owner (Alembic migrations, `sudo scripts/update` with automatic rollback).

## Not goals
Cloud hosting, multi-user roles, public access, marketing pages, inventing data.
