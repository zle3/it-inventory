"""Data fix: remove the Lenovo barcode prefix that scanners stored as part of the serial.

Scanning a Lenovo serial label types "S" + serial (or "1S" + machine type/model + serial). Devices added that
way were stored as e.g. "SPF0FAKE1" instead of "PF0FAKE1", so warranty/spec lookups failed. For Lenovo devices
(manufacturer Lenovo or last looked up at Lenovo) whose serial has that shape:
  - the prefix is removed, a device_history row records old -> new serial, and the lookup status is reset
    (looked_up_at and lookup_error cleared) so "Retry pending lookups" on the Import page looks it up again;
  - if another device already has the stripped serial, nothing changes and a history note is written once.
Only the "S" + 8 letters-and-digits (mixed) and the 20-char "1S" forms match, the same rule as
app.lenovo.strip_barcode_prefix (copied here so this migration never changes when the app does).
Real 8-char serials starting with S (e.g. SD00FAKE) do not match. Idempotent: fixed serials no longer match,
and the conflict note is written only once. Offline (--sql) runs emit nothing for this data step.

Revision ID: 0006
Revises: 0005
"""
import re
from datetime import datetime, timezone

from alembic import context, op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

ACTOR = "serial-fix-0006"
NOTE_FIELD = "serial_fix"

_BARCODE_S = re.compile(r"^S([A-Z0-9]{8})$")
_BARCODE_1S = re.compile(r"^1S[A-Z0-9]{10}([A-Z0-9]{8})$")
_LETTER_AND_DIGIT = re.compile(r"^(?=.*[A-Z])(?=.*[0-9])")


def _strip(serial: str) -> str:
    s = (serial or "").strip().upper()
    if m := _BARCODE_1S.match(s):
        return m.group(1)
    if (m := _BARCODE_S.match(s)) and _LETTER_AND_DIGIT.match(m.group(1)):
        return m.group(1)
    return serial


devices = sa.table(
    "devices",
    sa.column("id", sa.Integer), sa.column("serial", sa.String), sa.column("manufacturer", sa.String),
    sa.column("lookup_source", sa.String), sa.column("looked_up_at", sa.DateTime(timezone=True)),
    sa.column("lookup_error", sa.Text), sa.column("updated_at", sa.DateTime(timezone=True)),
)
history = sa.table(
    "device_history",
    sa.column("id", sa.Integer), sa.column("device_id", sa.Integer), sa.column("at", sa.DateTime(timezone=True)),
    sa.column("actor", sa.String), sa.column("field", sa.String),
    sa.column("old_value", sa.Text), sa.column("new_value", sa.Text),
)


def upgrade():
    if context.is_offline_mode():
        return
    conn = op.get_bind()
    now = datetime.now(timezone.utc)
    lenovo = sa.or_(sa.func.lower(devices.c.manufacturer) == "lenovo", devices.c.lookup_source == "lenovo")
    rows = conn.execute(sa.select(devices.c.id, devices.c.serial).where(lenovo).order_by(devices.c.id)).all()
    for device_id, serial in rows:
        fixed = _strip(serial)
        if fixed == serial:
            continue
        other = conn.execute(sa.select(devices.c.id).where(devices.c.serial == fixed)).scalar()
        if other is None:
            conn.execute(devices.update().where(devices.c.id == device_id).values(
                serial=fixed, looked_up_at=None, lookup_error=None, updated_at=now))
            conn.execute(history.insert().values(device_id=device_id, at=now, actor=ACTOR, field="serial",
                                                 old_value=serial, new_value=fixed))
            continue
        note = f"Barcode prefix not removed: serial {fixed} is already used by device #{other}"
        seen = conn.execute(sa.select(history.c.id).where(
            history.c.device_id == device_id, history.c.actor == ACTOR, history.c.field == NOTE_FIELD)).first()
        if seen is None:
            conn.execute(history.insert().values(device_id=device_id, at=now, actor=ACTOR, field=NOTE_FIELD,
                                                 old_value=serial, new_value=note))


def downgrade():
    # Data fix only: the prefixed serials were wrong, so there is nothing to restore. Schema is unchanged.
    pass
