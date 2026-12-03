"""Per-site settings (Settings page): values that differ between organizations live in the database, not in code.

Stored as key/value rows in app_settings (migration 0018 seeds the defaults below). A key without a row falls back to
its default, so databases built without migrations (tests) work too. Every value is validated before it is saved;
the AD script path and marker are also pasted into PowerShell, where app.adcommands quotes them (ps_quote).
"""
import re

from sqlalchemy import select

from app.models import AppSetting

# key -> (label, default, help text)
FIELDS = {
    "ad_script_path": ("AD add-to-OU script", r"C:\home\tools\Add-ComputerToOU.ps1",
                       "Full Windows path of the PowerShell script the \"Copy add to OU\" command runs."),
    "ad_description_marker": ("AD description marker", "CHANGE ME",
                              "Start of the AD computer description written by add-to-OU; the AD check uses it to "
                              "spot recreated objects."),
    "guideline_default_title": ("Guideline default title", "IT Purchasing Guideline",
                                "Title used when the guideline has no title saved yet."),
    "guideline_author": ("Guideline author", "IT", "Author written into the purchasing guideline .docx."),
    "tickets_number_column": ("Tickets: number column", "Ticket #",
                              "Column header of the ticket number in your ticketing system's CSV export."),
    "tickets_summary_column": ("Tickets: summary column", "Summary Description",
                               "Column header of the ticket summary in the export (used once, at first import)."),
}
DEFAULTS = {k: v[1] for k, v in FIELDS.items()}

# PowerShell single quotes (' U+2018 U+2019 U+201A U+201B) and double quotes (" U+201C U+201D U+201E).
_QUOTES = set("'\u2018\u2019\u201a\u201b\"\u201c\u201d\u201e")
# Drive path (C:\...) or UNC path (\\server\share\...) to a .ps1 file; no characters Windows forbids in a path.
_WIN_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\[^\\/:*?\"<>|]+\\[^\\/:*?\"<>|]+\\)(?:[^\\/:*?\"<>|]+\\)*[^\\/:*?\"<>|]+\.ps1",
                       re.IGNORECASE)


def _single_line(value: str) -> bool:
    return value.isprintable() and value == value.strip()


def validate(key: str, value: str) -> str | None:
    """Error message for a bad value, else None."""
    label = FIELDS[key][0]
    if not value:
        return f"{label} is required."
    if not _single_line(value):
        return f"{label}: one line of printable text, no leading or trailing spaces."
    if key == "ad_script_path":
        if len(value) > 260 or any(c in _QUOTES for c in value) or not _WIN_PATH.fullmatch(value):
            return (f"{label}: a full Windows path to a .ps1 file, like C:\\Scripts\\Add-ComputerToOU.ps1 "
                    "(at most 260 characters, no quotes).")
    elif key == "ad_description_marker":
        # also no -like wildcards or the PowerShell escape character: the AD check matches it with -like
        if len(value) > 40 or any(c in _QUOTES or c in "*?[]`" for c in value):
            return f"{label}: at most 40 characters, no quotes and none of * ? [ ] `."
    elif key == "guideline_default_title":
        if len(value) > 200:
            return f"{label}: at most 200 characters."
    elif key in ("guideline_author", "tickets_number_column", "tickets_summary_column"):
        if len(value) > 100:
            return f"{label}: at most 100 characters."
    return None


def get_all(db) -> dict[str, str]:
    values = dict(DEFAULTS)
    for row in db.scalars(select(AppSetting).where(AppSetting.key.in_(FIELDS))):
        if validate(row.key, row.value) is None:  # a bad stored value never reaches a command or document
            values[row.key] = row.value
    return values


def get(db, key: str) -> str:
    return get_all(db)[key]


def save(db, values: dict[str, str]) -> dict[str, str]:
    """Validate and store every key in values. Returns {key: error}; nothing is stored if any value is bad."""
    errors = {k: e for k, v in values.items() if (e := validate(k, v))}
    if errors:
        return errors
    for key, value in values.items():
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        elif row.value != value:
            row.value = value
    db.flush()
    return {}
