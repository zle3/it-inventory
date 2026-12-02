"""Device filter shared by the list views and the CSV reports, so a report exports exactly what a view shows."""
from dataclasses import dataclass, fields
from datetime import date, timedelta

from sqlalchemy import or_, select

from app.models import Device


@dataclass
class DeviceFilter:
    q: str = ""             # substring of serial, model, asset tag, location or notes; or an internal number
    category: str = ""      # one category, or several comma-separated ("Desktop,Laptop")
    manufacturer: str = ""
    status: str = ""
    location: str = ""
    disposition: str = ""
    warranty: str = ""      # active | expired | expiring | unknown  (expiring = active, ends within 90 days)
    assigned: str = ""      # yes | no
    hide: str = ""          # comma-separated statuses to leave out, e.g. "E-waste,Disposed"

    @classmethod
    def from_params(cls, params) -> "DeviceFilter":
        values = {f.name: (params.get(f.name) or "").strip() for f in fields(cls)}
        # hide comes as repeated tick boxes (hide=A&hide=B) or one comma-separated value.
        raw = params.getlist("hide") if hasattr(params, "getlist") else [params.get("hide") or ""]
        values["hide"] = ",".join(s for s in (p.strip() for v in raw for p in v.split(",")) if s)
        return cls(**values)

    def categories(self) -> list[str]:
        return [c for c in (p.strip() for p in self.category.split(",")) if c]

    def hidden(self) -> list[str]:
        return [s for s in self.hide.split(",") if s]

    def as_params(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name)}

    def query(self, today: date | None = None):
        today = today or date.today()
        s = select(Device)
        if self.q:
            like = f"%{self.q}%"
            conds = [Device.serial.ilike(like), Device.model.ilike(like), Device.asset_tag.ilike(like),
                     Device.location.ilike(like), Device.notes.ilike(like)]
            if self.q.lstrip("#").isdigit():
                conds.append(Device.internal_number == int(self.q.lstrip("#")))
            s = s.where(or_(*conds))
        if cats := self.categories():
            s = s.where(Device.category.in_(cats))
        for name in ("manufacturer", "status", "location", "disposition"):
            if v := getattr(self, name):
                s = s.where(getattr(Device, name) == v)
        if self.hidden():
            s = s.where(Device.status.not_in(self.hidden()))
        if self.warranty == "active":
            s = s.where(Device.warranty_end >= today)
        elif self.warranty == "expired":
            s = s.where(Device.warranty_end < today)
        elif self.warranty == "expiring":
            s = s.where(Device.warranty_end >= today, Device.warranty_end <= today + timedelta(days=90))
        elif self.warranty == "unknown":
            s = s.where(Device.warranty_end.is_(None))
        if self.assigned == "yes":
            s = s.where(Device.assigned_person_id.is_not(None))
        elif self.assigned == "no":
            s = s.where(Device.assigned_person_id.is_(None))
        return s.order_by(Device.id)
