"""Jinja templates shared by all routers."""
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app import crypto
from app.warranty import warranty_info
from app.models import CATEGORIES, DISPOSITIONS, STATUSES

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
# {{ person.name_enc | decrypt }} shows a person's name; only works while unlocked (after admin login).
templates.env.filters["decrypt"] = crypto.decrypt
templates.env.globals.update(CATEGORIES=CATEGORIES, STATUSES=STATUSES, DISPOSITIONS=DISPOSITIONS,
                             is_unlocked=crypto.is_unlocked, warranty_info=warranty_info)
