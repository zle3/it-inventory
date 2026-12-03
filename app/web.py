"""Jinja templates shared by all routers."""
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app import crypto
from app.warranty import warranty_info
from app.models import CATEGORIES, DISPOSITIONS, STATUSES

# Themes, in button order. The "theme" cookie holds "dark" or "light"; absent (or anything else) = kotone.
THEMES = ("kotone", "dark", "light")


def current_theme(request) -> str:
    theme = request.cookies.get("theme")
    return theme if theme in THEMES else "kotone"


# Modules of the platform, in switcher order: name, home page, tile icon (SVG path data, 24x24 stroke icon),
# top-bar nav (href, label). A path belongs to the module
# whose nav has it (or a sub-path of it); platform pages (Settings, Account, login) show the first module.
# Add a module here when it lands (IPAM, racks, floor plans).
MODULES = [
    {"name": "IT Inventory", "home": "/devices", "extra": ("/scan",),
     "icon": "M4 6h16v10H4z M2 19h20 M9 16v3 M15 16v3",
     "nav": [("/devices", "Devices"), ("/supplies", "Supplies"), ("/purchasing", "Purchasing"), ("/reviews", "Reviews"),
             ("/imports", "Add devices"), ("/people", "People"), ("/reports", "Reports"), ("/templates", "Templates")]},
    {"name": "Tickets", "home": "/tickets", "extra": (), "nav": [("/tickets", "Tickets")],
     "icon": "M3 7a2 2 0 0 0 2-2h14a2 2 0 0 0 2 2v3a2 2 0 0 0 0 4v3a2 2 0 0 0-2 2H5a2 2 0 0 0-2-2v-3a2 2 0 0 0 0-4z M9 9h6 M9 12h6 M9 15h4"},
]


def current_module(path: str) -> dict:
    for m in MODULES:
        if any(path == h or path.startswith(h + "/") for h, _ in m["nav"]) or path in m["extra"]:
            return m
    return MODULES[0]

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
# {{ person.name_enc | decrypt }} shows a person's name; only works while unlocked (after admin login).
templates.env.filters["decrypt"] = crypto.decrypt
templates.env.globals.update(CATEGORIES=CATEGORIES, STATUSES=STATUSES, DISPOSITIONS=DISPOSITIONS,
                             is_unlocked=crypto.is_unlocked, warranty_info=warranty_info,
                             THEMES=THEMES, current_theme=current_theme,
                             MODULES=MODULES, current_module=current_module)
