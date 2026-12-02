"""Desktop or laptop? The one place a computer's category is worked out from its model / product name.

"Workstation" used to be a single category for every computer; it was split into "Desktop" and "Laptop".
computer_category(*texts) looks at any device text (model, manufacturer, Lenovo product name or product path such
as "LAPTOPS-AND-NETBOOKS/THINKPAD-P-SERIES-LAPTOPS/...") and returns "Laptop", "Desktop" or None (unknown).
It never guesses: None means keep "Workstation" (app.models.UNCLASSIFIED_COMPUTER) so a person can decide.

Rules, checked in this order on the texts joined, lower-cased, with - _ / turned into spaces:
  1. Desktop form factor words: all-in-one / AIO, tower, desktop, SFF / small form factor, tiny, USFF, micro,
     mini PC, Mac mini, rack.
  2. Laptop form factor words: laptop, notebook, netbook, 2-in-1, mobile workstation, chromebook.
  3. Desktop families: ThinkCentre (incl. neo), ThinkStation, IdeaCentre, Legion T-series (Legion T5/T7),
     Dell OptiPlex, Dell Precision 32xx/36xx/58xx/78xx/79xx, HP EliteDesk/ProDesk/EliteOne/ProOne/Elite Mini,
     HP Z workstations (Z1/Z2/Z4/Z6/Z8, not ZBook), iMac, Mac Pro, Mac Studio.
  4. Laptop families: ThinkPad, ThinkBook, IdeaPad, Yoga, Legion, Dell Latitude, Dell Precision
     35xx/54xx-57xx/75xx-77xx (mobile), HP EliteBook/ProBook/ZBook, MacBook, Surface Laptop/Book.
Form factor words win over families, so "Yoga AIO 7" and "Precision 5820 Tower" are desktops and
"Precision 7680 Mobile Workstation" is a laptop. Anything else (e.g. Dell Inspiron/Vostro/XPS without a form
factor word, Lenovo V-series without a product path) is None.

migrations/versions/0007_split_workstation.py holds a frozen copy of these rules; tests check they agree.
"""
import re

from app.models import CATEGORIES, LEGACY_CATEGORIES, UNCLASSIFIED_COMPUTER

LAPTOP, DESKTOP = "Laptop", "Desktop"

_RULES = [
    (DESKTOP, re.compile(r"\b(all in ones?|aio|towers?|desktops?|sff|small form factor|tiny|usff|micro|mini pc"
                         r"|mac mini|rack)\b")),
    (LAPTOP, re.compile(r"\b(laptops?|notebooks?|netbooks?|2 in 1|mobile workstations?|chromebooks?)\b")),
    (DESKTOP, re.compile(r"\b(thinkcentre|thinkstation|ideacentre|legion t\d|optiplex"
                         r"|precision (32|36|58|78|79)\d\d|elitedesk|prodesk|eliteone|proone|elite mini|z[12468]( g\d+)?"
                         r"|imac|mac pro|mac studio)\b")),
    (LAPTOP, re.compile(r"\b(thinkpad|thinkbook|ideapad|yoga|legion|latitude|precision (35|54|55|56|57|75|76|77)\d\d"
                        r"|elitebook|probook|zbook|macbook|surface (laptop|book))\b")),
]


def _norm(texts) -> str:
    return re.sub(r"[\s\-_/]+", " ", " ".join(t for t in texts if t)).lower()


def computer_category(*texts: str | None) -> str | None:
    """'Laptop', 'Desktop' or None (not recognized). See the module docstring for the rules."""
    text = _norm(texts)
    for category, pattern in _RULES:
        if pattern.search(text):
            return category
    return None


def is_computer(category: str | None) -> bool:
    return category in (LAPTOP, DESKTOP, *LEGACY_CATEGORIES)


def resolve_category(category: str, *texts: str | None) -> str:
    """A category from input (CSV import). Legacy "Workstation" goes through computer_category(model, ...);
    unrecognized ones stay "Workstation". Other categories are returned as given."""
    if category in LEGACY_CATEGORIES:
        return computer_category(*texts) or UNCLASSIFIED_COMPUTER
    return category


def filter_options(db) -> list[str]:
    """Categories for filter drop-downs: the current ones, plus a legacy one only while some device still has it."""
    from sqlalchemy import select
    from app.models import Device
    present = set(db.scalars(select(Device.category).where(Device.category.in_(LEGACY_CATEGORIES)).distinct()))
    return CATEGORIES + [c for c in LEGACY_CATEGORIES if c in present]
