"""PowerShell commands for the device page: check a computer in AD, add it to the OU, delete it.

The computer name is the device serial. It comes from the database and is pasted into an admin PowerShell, so
it must be a valid NetBIOS computer name (1-15 chars of A-Z a-z 0-9 -, not all digits) and is single-quoted.
Those characters cannot break out of single quotes; the quoting is a second guard.
The add-to-OU script path and the description marker are per-site settings (app.site_settings, validated there) and
are single-quoted with ps_quote too.
"""
import re
import unicodedata

from app.site_settings import DEFAULTS

_NETBIOS = re.compile(r"[A-Za-z0-9-]{1,15}")
WORKSTATION_CATEGORIES = ("Desktop", "Laptop")
DELETE_LABEL = "Copy AD delete"
DELETE_WARNING = "Deletes the computer and its BitLocker recovery keys from AD. Use only for retired devices."
SCRIPT = DEFAULTS["ad_script_path"]  # default; the Settings page can change it
MARKER = DEFAULTS["ad_description_marker"]  # default; the Settings page can change it


def is_valid_computer_name(name: str | None) -> bool:
    return bool(name) and _NETBIOS.fullmatch(name) is not None and not name.isdigit()


# PowerShell treats these as single quotes too: ' U+2018 U+2019 U+201A U+201B.
_PS_QUOTES = re.compile("['\u2018\u2019\u201a\u201b]")
MAX_DESCRIPTION = 256  # AD allows 1024; keep pasted commands short


def ps_quote(text: str) -> str:
    """Single-quoted PowerShell string for any text: every quote character is doubled."""
    return "'" + _PS_QUOTES.sub(lambda m: m.group() * 2, text) + "'"


def clean_description(name: str | None) -> str:
    """Person name as one safe line: control characters and newlines become spaces, whitespace collapsed, capped."""
    if not name:
        return ""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in name)
    return " ".join(text.split())[:MAX_DESCRIPTION].strip()


NOT_FOUND = "[Microsoft.ActiveDirectory.Management.ADIdentityNotFoundException]"


_CHECK = (
    "$n = @@Q@@; $dcs = $null; $le = $null; $pdc = $null; "
    "try { $dcs = @(Get-ADDomainController -Filter * -ErrorAction Stop) } catch { $le = $_.Exception.Message }; "
    "try { $pdc = (Get-ADDomain -ErrorAction Stop).PDCEmulator } catch { }; "
    "if ($le -or -not $dcs) { Write-Host \"Cannot list domain controllers: $le\" -ForegroundColor Red } else { "
    "$rows = @(foreach ($d in $dcs) { $h = $d.HostName; $o = $null; $m = $null; "
    "try { $o = Get-ADComputer -Identity $n -Server $h -Properties whenCreated,whenChanged,Description,DistinguishedName -ErrorAction Stop } "
    "catch [Microsoft.ActiveDirectory.Management.ADIdentityNotFoundException] { } catch { $m = $_.Exception.Message }; "
    "[pscustomobject]@{ DC = $h; Role = $(if ($pdc -and $h -ieq $pdc) { 'PDC' } else { '' }); Result = $(if ($m) { \"ERROR: $m\" } elseif ($o) { 'In AD' } else { 'Not in AD' }); "
    "Created = $o.whenCreated; Changed = $o.whenChanged; Description = $o.Description; "
    "OU = $(if ($o) { $o.DistinguishedName -replace '^CN=(?:[^,\\\\]|\\\\.)+,' } else { $null }) } }); "
    "$rows | Format-Table -AutoSize | Out-Host; "
    "if ($pdc) { $p = @($rows | Where-Object { $_.Role -eq 'PDC' }); "
    "Write-Host \"PDC emulator ${pdc}: $(if ($p) { $p[0].Result } else { 'not in the DC list' })\" } "
    "$f = @($rows | Where-Object { $_.Result -eq 'In AD' }); $k = @($rows | Where-Object { $_.Result -like 'ERROR*' }).Count; "
    "$t = $rows.Count; $cr = @($f | ForEach-Object { $_.Created } | Sort-Object -Unique).Count; "
    "if ($k -gt 0) { Write-Host \"Could not check $k DC(s)\" -ForegroundColor Red } "
    "elseif ($f.Count -eq 0) { Write-Host 'Not in AD on any DC' -ForegroundColor Yellow } "
    "elseif ($cr -gt 1) { Write-Host 'Different objects on different DCs (created times differ)' -ForegroundColor Red } "
    "elseif ($f.Count -lt $t) { Write-Host \"MIXED: in AD on $($f.Count) of $t DCs - replication in progress, check again in a few minutes\" -ForegroundColor Yellow } "
    "else { Write-Host \"In AD on all $t DCs (created $($f[0].Created))\" -ForegroundColor Green }; "
    "foreach ($x in $f) { "
    "if ($x.Description -like @@M@@) { Write-Host \"Recreated after deletion? $($x.DC): created/updated by add-to-OU\" } "
    "elseif (-not $x.Description -and $x.Created -gt (Get-Date).AddHours(-24)) { Write-Host \"Recreated after deletion? $($x.DC): possibly recreated by a domain join\" } } }"
)


def check_script(q: str, marker: str = MARKER) -> str:
    """Read-only one-line PowerShell: look the computer up on every DC and say why results differ. q is ps_quote'd.

    marker: the description marker (validated: no quotes or -like wildcards); quoted here."""
    return _CHECK.replace("@@M@@", ps_quote(marker + "*")).replace("@@Q@@", q)


_ADUC = (
    "$n = @@Q@@; $dc = $null; $de = $null; "
    "try { $dc = (Get-ADDomain -ErrorAction Stop).PDCEmulator } catch { $de = $_.Exception.Message }; "
    "if (-not $dc) { Write-Host \"Cannot find the PDC emulator: $de\" -ForegroundColor Red } else { "
    "Write-Host \"Opening ADUC on $dc (PDC emulator)\" -ForegroundColor Cyan; "
    "Start-Process dsa.msc -ArgumentList \"/server=$dc\"; "
    "Write-Host \"In ADUC: press F5 to refresh, then search for $n\" }"
)


def aduc_script(q: str) -> str:
    """Open ADUC on the PDC emulator (looked up at run time). Read-only. q is ps_quote'd."""
    return _ADUC.replace("@@Q@@", q)


def delete_script(q: str) -> str:
    """One-line PowerShell: find on the PDC emulator (looked up at run time), show, delete with prompt, verify on the same DC. q is already ps_quote'd.

    Only ADIdentityNotFoundException means "not in AD"; any other error is reported and makes no claim.
    No return/exit: flags and if/else nesting only.
    """
    get = "Get-ADComputer -Identity $n -Server $dc -ErrorAction Stop"

    def lookup(obj: str, err: str) -> str:
        return f"${obj} = $null; ${err} = $null; try {{ ${obj} = {get} }} catch {NOT_FOUND} {{ }} catch {{ ${err} = $_.Exception.Message }}; "

    return (
        f"$n = {q}; $dc = $null; $de = $null; "
        "try { $dc = (Get-ADDomain -ErrorAction Stop).PDCEmulator } "
        "catch { $de = $_.Exception.Message }; "
        "if (-not $dc) { Write-Host \"Cannot reach a domain controller: $de\" -ForegroundColor Red } else { "
        + lookup("c", "e") +
        "if ($e) { Write-Host \"Lookup failed for ${n}: $e\" -ForegroundColor Red } "
        "elseif (-not $c) { Write-Host \"Not in AD: $n - nothing to delete.\" -ForegroundColor Yellow } else { "
        "Write-Host \"Will delete: $n ($($c.DistinguishedName))\"; "
        "try { $c | Remove-ADObject -Server $dc -Recursive -Confirm -ErrorAction Stop } "
        "catch { Write-Host \"FAILED to delete ${n}: $($_.Exception.Message)\" -ForegroundColor Red }; "
        + lookup("still", "e2") +
        "if ($e2) { Write-Host \"Could not verify deletion of ${n}: $e2\" -ForegroundColor Red } "
        "elseif ($still) { Write-Host \"NOT deleted: $n is still in AD.\" -ForegroundColor Red } "
        "else { Write-Host \"Deleted: $n is no longer in AD (checked on PDC emulator $dc).\" -ForegroundColor Green } } }"
    )


DESC_STAMP = "(Get-Date -Format 'yyyy-MM-dd HH:mm')"  # evaluated when the command runs; renders 16 characters
DESC_FIXED = len(MARKER) + 1 + 16  # with the default marker; ou_description uses the marker it is given
DESC_SEP = " - "


def ou_description(person_name: str | None, marker: str = MARKER) -> str:
    """PowerShell expression: "<marker> <timestamp>[ - <person>]". The person is trimmed, never the marker."""
    prefix = marker + " "
    expr = f"({ps_quote(prefix)} + {DESC_STAMP}"
    name = clean_description(person_name)[: MAX_DESCRIPTION - len(prefix) - 16 - len(DESC_SEP)].strip()
    if name:
        expr += f" + {ps_quote(DESC_SEP + name)}"
    return expr + ")"


def ad_commands(category: str | None, serial: str | None, person_name: str | None = None, *,
                script: str = SCRIPT, marker: str = MARKER) -> list[tuple[str, str]] | None:
    """[(button label, command)] for a Desktop/Laptop with a valid name, else None.

    script, marker: the site's settings (app.site_settings.get_all); the defaults are the built-in values."""
    if category not in WORKSTATION_CATEGORIES or not is_valid_computer_name(serial):
        return None
    q = ps_quote(serial)
    add = f"& {ps_quote(script)} -ComputerName {q} -Description {ou_description(person_name, marker)}"
    return [
        ("Copy AD check", check_script(q, marker)),
        ("Copy open ADUC", aduc_script(q)),
        ("Copy add to OU", add),
        (DELETE_LABEL, delete_script(q)),
    ]
