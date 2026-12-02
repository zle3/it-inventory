"""AD copy buttons on the device page. Fake data only."""
import os

import pytest

from app.adcommands import ad_commands, is_valid_computer_name, ps_quote
from app.models import Device


def company_terms():
    """Company terms from the local, never-committed denylist used by tools/portable-check (empty if absent)."""
    path = os.environ.get("PORTABLE_DENYLIST") or os.path.expanduser("~/.config/portable-denylist.txt")
    try:
        with open(path, encoding="utf-8-sig") as f:
            return [t.strip() for t in f if t.strip() and not t.lstrip().startswith("#")]
    except OSError:
        return []


@pytest.mark.parametrize("name", ["PF1234AB", "a", "ABC-123", "A" * 15, "1A", "-x"])
def test_valid_names(name):
    assert is_valid_computer_name(name)


@pytest.mark.parametrize("name", [None, "", "12345", "A" * 16, "PC 1", "PC'1", "PC;1", "PC.1", "PC_1", "PC$", "É1", "a\n"])
def test_invalid_names(name):
    assert not is_valid_computer_name(name)


def test_quote_doubles_single_quotes():
    assert ps_quote("a'b") == "'a''b'"


def test_command_strings():
    cmds = dict(ad_commands("Laptop", "PF1234AB"))
    assert cmds["Copy add to OU"] == r"& 'C:\home\tools\Add-ComputerToOU.ps1' -ComputerName 'PF1234AB' -Description ('CHANGE ME ' + (Get-Date -Format 'yyyy-MM-dd HH:mm'))"


def _check(serial="PF1234AB"):
    return dict(ad_commands("Laptop", serial))["Copy AD check"]


def test_check_script_read_only_and_per_dc():
    import re
    cmd = _check()
    assert cmd.startswith("$n = 'PF1234AB'; ") and "\n" not in cmd
    assert "Get-ADDomainController -Filter * -ErrorAction Stop" in cmd
    assert "Get-ADComputer -Identity $n -Server $h -Properties whenCreated,whenChanged,Description,DistinguishedName -ErrorAction Stop" in cmd
    assert cmd.count("Get-ADComputer") == 1
    assert not re.search(r"\b(New|Set|Remove|Move|Add|Rename|Unlock|Disable|Enable)-AD\w*", cmd)
    assert "return" not in cmd and "exit" not in cmd.replace("Exit", "")
    assert cmd.count("catch [Microsoft.ActiveDirectory.Management.ADIdentityNotFoundException] { }") == 1
    assert "catch { $m = $_.Exception.Message }" in cmd and "ERROR: $m" in cmd


def test_check_script_summaries_and_hints():
    cmd = _check()
    for s in ["Cannot list domain controllers: $le", "Could not check $k DC(s)", "Not in AD on any DC",
              "Different objects on different DCs (created times differ)",
              "replication in progress, check again in a few minutes", "In AD on all $t DCs (created $($f[0].Created))",
              "MIXED: in AD on $($f.Count) of $t DCs", "created/updated by add-to-OU", "possibly recreated by a domain join",
              "Recreated after deletion?", "-like 'CHANGE ME*'"]:
        assert s in cmd, s
    for c in ["Red", "Yellow", "Green"]:
        assert f"-ForegroundColor {c}" in cmd


def test_check_script_quoting():
    from unittest.mock import patch
    with patch("app.adcommands.is_valid_computer_name", return_value=True):
        cmd = dict(ad_commands("Laptop", "A'B\u2019C;x"))["Copy AD check"]
    assert cmd.startswith("$n = 'A''B\u2019\u2019C;x'; $dcs")


def test_open_aduc_script():
    cmds = dict(ad_commands("Desktop", "PF1234AB"))
    cmd = cmds["Copy open ADUC"]
    assert list(cmds)[:2] == ["Copy AD check", "Copy open ADUC"]
    assert cmd.startswith("$n = 'PF1234AB'; ") and "\n" not in cmd
    assert "(Get-ADDomain -ErrorAction Stop).PDCEmulator" in cmd
    assert 'Start-Process dsa.msc -ArgumentList "/server=$dc"' in cmd
    assert 'Write-Host "Opening ADUC on $dc (PDC emulator)" -ForegroundColor Cyan' in cmd
    assert "Cannot find the PDC emulator: $de" in cmd and "-ForegroundColor Red" in cmd
    assert "In ADUC: press F5 to refresh, then search for $n" in cmd


def test_open_aduc_quoting():
    from unittest.mock import patch
    with patch("app.adcommands.is_valid_computer_name", return_value=True):
        cmd = dict(ad_commands("Laptop", "A'B\u2019C;x"))["Copy open ADUC"]
    assert cmd.startswith("$n = 'A''B\u2019\u2019C;x'; $dc")


def test_check_script_marks_pdc():
    cmd = _check()
    assert "$pdc = (Get-ADDomain -ErrorAction Stop).PDCEmulator } catch { }" in cmd
    assert "Role = $(if ($pdc -and $h -ieq $pdc) { 'PDC' } else { '' })" in cmd
    assert 'Write-Host "PDC emulator ${pdc}: ' in cmd
    assert cmd.index("PDC emulator ${pdc}") < cmd.index("Not in AD on any DC")


@pytest.mark.parametrize("serial", ["PF1234AB", "x-1", "ABC-123"])
def test_no_company_literals_in_any_script(serial):
    for label, cmd in ad_commands("Laptop", serial, "Ann Lee"):
        for bad in (".net", ".com", ".local", *company_terms()):
            assert bad.lower() not in cmd.lower(), (label, bad)


def test_delete_script():
    cmd = dict(ad_commands("Desktop", "PF1234AB"))["Copy AD delete"]
    assert cmd.startswith("$n = 'PF1234AB'; $dc = $null; $de = $null; try { $dc = (Get-ADDomain -ErrorAction Stop).PDCEmulator }")
    assert "\n" not in cmd
    assert "-Confirm:" not in cmd and "Remove-ADObject -Server $dc -Recursive -Confirm -ErrorAction Stop" in cmd
    assert cmd.count("Get-ADComputer") == 2 and cmd.count("Get-ADComputer -Identity $n -Server $dc -ErrorAction Stop") == 2
    assert cmd.count("-Server $dc") == 3
    assert "Not in AD: $n - nothing to delete." in cmd and "-ForegroundColor Yellow" in cmd
    assert "FAILED to delete ${n}: $($_.Exception.Message)" in cmd and "NOT deleted: $n is still in AD." in cmd
    assert "Deleted: $n is no longer in AD (checked on PDC emulator $dc)." in cmd and "-ForegroundColor Green" in cmd


def test_delete_script_only_typed_not_found_means_gone():
    cmd = dict(ad_commands("Desktop", "PF1234AB"))["Copy AD delete"]
    nf = "catch [Microsoft.ActiveDirectory.Management.ADIdentityNotFoundException] { }"
    assert cmd.count(nf) == 2
    assert "catch { $null }" not in cmd
    assert "(Get-ADDomain -ErrorAction Stop).PDCEmulator" in cmd and "-Discover" not in cmd
    assert "Cannot reach a domain controller: $de" in cmd
    assert "Lookup failed for ${n}: $e" in cmd and "Could not verify deletion of ${n}: $e2" in cmd
    assert "return" not in cmd and "exit" not in cmd
    # green "Deleted" only after verify lookup had no error and found nothing
    assert cmd.index("if ($e2)") < cmd.index("elseif ($still)") < cmd.index("Deleted:")


def test_delete_script_quotes_name_and_rejects_unusual_serials():
    from unittest.mock import patch
    with patch("app.adcommands.is_valid_computer_name", return_value=True):
        cmd = dict(ad_commands("Laptop", "A'B\u2019C;x"))["Copy AD delete"]
    assert cmd.startswith("$n = 'A''B\u2019\u2019C;x'; $dc")
    for bad in ["PC'1", "PC;1", "PC 1", "a\n", "", None, "123456"]:
        assert ad_commands("Laptop", bad) is None


def test_no_commands_for_other_category_or_bad_name():
    assert ad_commands("Monitor", "PF1234AB") is None
    assert ad_commands("Desktop", "123456") is None


def _page(client, db, category, serial):
    d = Device(category=category, serial=serial)
    db.add(d); db.flush()
    return client.get(f"/devices/{d.id}")


@pytest.mark.parametrize("category", ["Desktop", "Laptop"])
def test_buttons_shown(client, db, category):
    t = _page(client, db, category, "PF1234AB").text
    assert "Copy AD check" in t and "Copy add to OU" in t and "-ComputerName &#39;PF1234AB&#39;" in t
    assert '<script src="/static/copy.js"></script>' in t


def test_ad_section_compact_layout(client, db):
    t = _page(client, db, "Laptop", "PF1234AB").text
    assert t.count("<details") == 1 and "<summary>Show commands</summary>" in t
    d = t[t.index("<details"):t.index("</details>")]
    for label in ("Copy AD check", "Copy add to OU", "Copy AD delete"):
        assert t.index(f">{label}</span>") < t.index("<details")  # button outside details
        assert f"<strong>{label}</strong>" in d  # label listed with its full text inside
    assert "Remove-ADObject" in d and "Get-ADDomainController" in d
    assert "<code" not in t[:t.index("<details")].split("Active Directory")[-1]
    assert "Deletes computer + BitLocker keys" in t
    assert t.index("<h2>Details</h2>") < t.index("<h2>Active Directory</h2>")


@pytest.mark.parametrize("category", ["Desktop", "Laptop"])
def test_delete_button_shown_danger_with_warning(client, db, category):
    t = _page(client, db, category, "PF1234AB").text
    assert 'class="danger copybtn" data-copy=' in t and ">Copy AD delete</span>" in t
    assert "Remove-ADObject -Server $dc -Recursive -Confirm" in t
    assert "Deletes the computer and its BitLocker recovery keys from AD. Use only for retired devices." in t


def test_delete_absent_where_ad_commands_absent(client, db):
    assert "Copy AD delete" not in _page(client, db, "Monitor", "PF1234AB").text
    assert "Copy AD delete" not in _page(client, db, "Laptop", "12345").text


def test_buttons_absent_for_monitor_and_invalid_name(client, db):
    assert "Copy AD check" not in _page(client, db, "Monitor", "PF1234AB").text
    t = _page(client, db, "Laptop", "12345").text
    assert "Copy AD check" not in t and "not a valid computer name" in t


def test_copy_js_served(client):
    r = client.get("/static/copy.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "clipboard" in r.text


from app import crypto
from app.adcommands import clean_description
from app.models import Person

OU = r"& 'C:\home\tools\Add-ComputerToOU.ps1' -ComputerName 'PF1234AB'"
D = "-Description ('CHANGE ME ' + (Get-Date -Format 'yyyy-MM-dd HH:mm')"


def _ou(person):
    return dict(ad_commands("Laptop", "PF1234AB", person))["Copy add to OU"]


def test_description_added_and_quotes_doubled():
    assert _ou(None) == f"{OU} {D})"
    assert _ou("Ann Lee") == f"{OU} {D} + ' - Ann Lee')"
    assert _ou("Pat O'Brien") == f"{OU} {D} + ' - Pat O''Brien')"
    assert _ou("Pat O\u2019Brien \u2018x\u201a\u201b") == f"{OU} {D} + ' - Pat O\u2019\u2019Brien \u2018\u2018x\u201a\u201a\u201b\u201b')"


def test_description_prefix_timestamp_and_no_suffix_without_person():
    for p in (None, "", "   ", "\n"):
        cmd = _ou(p)
        assert cmd.startswith(OU) and "'CHANGE ME '" in cmd and "Get-Date -Format 'yyyy-MM-dd HH:mm'" in cmd
        assert "' - " not in cmd and cmd.endswith("'yyyy-MM-dd HH:mm'))")


def test_description_trims_person_not_prefix():
    from app.adcommands import DESC_FIXED, MAX_DESCRIPTION
    cmd = _ou("x" * 5000)
    name = cmd.split("' - ", 1)[1].rstrip("')")
    assert len("CHANGE ME ") + 16 == DESC_FIXED
    assert DESC_FIXED + 3 + len(name) <= MAX_DESCRIPTION and len(name) > 200
    assert "'CHANGE ME '" in cmd


def test_description_newlines_controls_whitespace_and_cap():
    assert clean_description("Ann\nLee\r\n; calc\x00  x\u2028y") == "Ann Lee ; calc x y"
    assert "\n" not in _ou("A\nB")
    assert clean_description("   ") == "" and clean_description(None) == ""
    assert len(clean_description("x" * 5000)) <= 256
    assert _ou("\n") == f"{OU} {D})"


def test_page_shows_assigned_person_in_command(client, db):
    p = Person(name_enc=crypto.encrypt("Pat O'Brien"))
    db.add(p); db.flush()
    d = Device(category="Laptop", serial="PF1234AB", assigned_person_id=p.id)
    db.add(d); db.flush()
    t = client.get(f"/devices/{d.id}").text
    assert "&#39; - Pat O&#39;&#39;Brien&#39;)" in t


def test_copy_buttons_reserve_label_width(client, db):
    t = _page(client, db, "Laptop", "PF1234AB").text
    assert t.count('class="cb-live" aria-live="polite"') == t.count('data-copy="') >= 4
    assert t.count('class="cb-ghost" aria-hidden="true">Copy failed') == t.count('data-copy="')
    assert "visibility: hidden" in t and "grid-area: 1 / 1" in t
    assert 'cb-live' in client.get("/static/copy.js").text
