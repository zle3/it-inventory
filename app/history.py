"""The one place device fields change. Every change is written to device_history."""
from datetime import date
from decimal import Decimal

from app.lifecycle import IllegalTransition, check_assignment, check_status_change
from app.models import Device, DeviceHistory

__all__ = ["IllegalTransition", "apply_changes", "record_assignment"]


def _text(v):
    if v is None or v == "":
        return None
    if isinstance(v, (date, Decimal)):
        return str(v)
    return str(v)


def apply_changes(db, device: Device, changes: dict, actor: str, manual: bool = False) -> list[str]:
    """Set fields on device and log each real change. Returns the changed field names.

    manual=True: a person set these values, so mark them manual (lookups will skip them).
    manual=False (lookup/import): fields already in device.manual_fields are left alone.
    A status change must be allowed by app.lifecycle; otherwise IllegalTransition is raised and nothing changes.
    """
    changed = []
    locked = set(device.manual_fields or [])
    if "status" in changes and (manual or "status" not in locked):
        check_status_change(device.status, changes["status"], assigned=device.assigned_person_id is not None)
    for field, new in changes.items():
        if not manual and field in locked:
            continue
        old = getattr(device, field)
        if _text(old) == _text(new):
            continue
        setattr(device, field, new)
        if device.id is not None:  # new devices get one "created" row instead
            db.add(DeviceHistory(device_id=device.id, actor=actor, field=field,
                                 old_value=_text(old), new_value=_text(new)))
        changed.append(field)
        if manual:
            locked.add(field)
    if manual:
        device.manual_fields = sorted(locked)
    return changed


def record_assignment(db, device: Device, person_id: int | None, actor: str):
    """Assign or unassign a device. History stores person ids only, never names.
    A device on the disposal path cannot be assigned (IllegalTransition, nothing changes)."""
    old = device.assigned_person_id
    if old == person_id:
        return
    check_assignment(device.status, person_id)
    device.assigned_person_id = person_id
    db.add(DeviceHistory(device_id=device.id, actor=actor, field="assigned_person",
                         old_value=f"person:{old}" if old else None,
                         new_value=f"person:{person_id}" if person_id else None))
