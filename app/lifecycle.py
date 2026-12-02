"""Lifecycles, in one place: device status (with the assignment rule tied to it), review progress and Lenovo
lookup state. Plain values only (no models import), so app.models can build on it.

Device status
-------------
Device.status holds one DeviceStatus value. app.history.apply_changes and app.history.record_assignment call the
guards below before they change anything, so every route (edit form, bulk edit, CSV import, scan, assignment,
review completion) follows the same rules:

- A working status (New ... Repair) may move to any other status: people skip setup steps and correct mistakes.
- The disposal path (Pulled for parts / HDD pulled -> E-waste -> Disposed) only moves forward, or back to
  "Needs review" when a unit is rescued (its condition is then unknown again).
- Disposed is nearly final: the unit is gone (there is no hard delete; Disposed is the delete), but it may go back
  to "Needs review" like the rest of the disposal path.
- A device on the disposal path ("gone") cannot be assigned to a person, and an assigned device cannot be moved
  onto the disposal path: unassign it first.

A status the table does not know (a value written before these rules) may move to any status, so old rows are
never stuck.
"""
from enum import StrEnum


class IllegalTransition(ValueError):
    """A change the lifecycle does not allow. The message is safe to show (no personal data)."""


class DeviceStatus(StrEnum):
    # In rough lifecycle order (also the order forms and filters offer them).
    NEW = "New"                        # new in box (Scan/Import pages); needs no review
    IN_STOCK = "In stock"
    NEEDS_REVIEW = "Needs review"      # condition unknown: work through the review checklist
    VERIFIED = "Verified"              # setup path: Verified -> Imaged -> Domain joined -> Deployed
    IMAGED = "Imaged"
    DOMAIN_JOINED = "Domain joined"
    DEPLOYED = "Deployed"
    REPAIR = "Repair"
    PULLED_FOR_PARTS = "Pulled for parts"  # disposal path from here on
    HDD_PULLED = "HDD pulled"
    E_WASTE = "E-waste"
    DISPOSED = "Disposed"


S = DeviceStatus
WORKING_STATUSES = frozenset({S.NEW, S.IN_STOCK, S.NEEDS_REVIEW, S.VERIFIED, S.IMAGED, S.DOMAIN_JOINED, S.DEPLOYED,
                              S.REPAIR})
# Statuses that mean the unit is gone (disposal path): left out of stock counts, never assigned.
GONE_STATUSES = frozenset({S.PULLED_FOR_PARTS, S.HDD_PULLED, S.E_WASTE, S.DISPOSED})

# Allowed moves: status -> the statuses it may change to.
STATUS_TRANSITIONS: dict[DeviceStatus, frozenset[DeviceStatus]] = {
    **{s: frozenset(DeviceStatus) - {s} for s in WORKING_STATUSES},
    S.PULLED_FOR_PARTS: frozenset({S.HDD_PULLED, S.E_WASTE, S.DISPOSED, S.NEEDS_REVIEW}),
    S.HDD_PULLED: frozenset({S.PULLED_FOR_PARTS, S.E_WASTE, S.DISPOSED, S.NEEDS_REVIEW}),
    S.E_WASTE: frozenset({S.DISPOSED, S.NEEDS_REVIEW}),
    S.DISPOSED: frozenset({S.NEEDS_REVIEW}),
}


def is_gone(status) -> bool:
    return status in GONE_STATUSES


def allowed_statuses(current) -> list[str]:
    """Statuses a device with status `current` may be set to, the current one included, in lifecycle order."""
    if current not in STATUS_TRANSITIONS:
        return [s.value for s in DeviceStatus]
    nxt = STATUS_TRANSITIONS[DeviceStatus(current)] | {DeviceStatus(current)}
    return [s.value for s in DeviceStatus if s in nxt]


def check_status_change(old, new, assigned: bool) -> None:
    """Raise IllegalTransition unless a device with status `old` (None: a device being created) may get `new`."""
    if new == old:
        return
    if new not in DeviceStatus:
        raise IllegalTransition(f"Unknown status \"{new}\".")
    if old in STATUS_TRANSITIONS and new not in STATUS_TRANSITIONS[DeviceStatus(old)]:
        if old == S.DISPOSED:
            raise IllegalTransition("A disposed device can only be set back to \"Needs review\".")
        raise IllegalTransition(f"Status cannot change from \"{old}\" to \"{new}\".")
    if assigned and is_gone(new):
        raise IllegalTransition(f"The device is assigned to a person. Unassign it before setting \"{new}\".")


def check_assignment(status, person_id) -> None:
    """Raise IllegalTransition if a device with this status may not be assigned (person_id None: unassign, always ok)."""
    if person_id is not None and is_gone(status):
        raise IllegalTransition(f"A device with status \"{status}\" cannot be assigned to a person.")


# ---------------------------------------------------------------- device reviews

class ReviewState(StrEnum):
    """DeviceReview progress: in progress (completed_at empty) -> completed (completed_at set). Completed is final."""
    IN_PROGRESS = "in progress"
    COMPLETED = "completed"


# ---------------------------------------------------------------- Lenovo lookups

class LookupState(StrEnum):
    """Lookup outcome derived from Device.looked_up_at / lookup_error, which only app.lenovo.apply_result writes.
    Every lookup may run again from any state; "pending" lists group never-run and failed."""
    NOT_RUN = "not run"     # looked_up_at empty
    FAILED = "failed"       # lookup_error set
    OK = "ok"


PENDING_LOOKUP_STATES = frozenset({LookupState.NOT_RUN, LookupState.FAILED})
