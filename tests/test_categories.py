"""app.categories: the Desktop/Laptop mapping that replaced the single "Workstation" category."""
import pytest

from app.categories import computer_category, resolve_category

CASES = [
    # Lenovo
    ("ThinkPad P14s Gen 4", "Laptop"),
    ("ThinkBook 16 G6 IRL", "Laptop"),
    ("IdeaPad 5 2-in-1 16IAL10", "Laptop"),
    ("Yoga Slim 7 14IMH9", "Laptop"),
    ("Legion 5 15ACH6", "Laptop"),
    ("Lenovo V15 G4 IRU - Type 83CC", None),
    ("LAPTOPS-AND-NETBOOKS/LENOVO-V-SERIES-LAPTOPS/LENOVO-V15-G4-IRU/83CC/83CCA06WIN/FAKE", "Laptop"),
    ("ThinkCentre M70q Gen 4", "Desktop"),
    ("ThinkCentre neo 50s Gen 4", "Desktop"),
    ("ThinkStation P360 Tower", "Desktop"),
    ("WORKSTATIONS/THINKSTATION-P-SERIES/THINKSTATION-P3/30GS/FAKE", "Desktop"),
    ("IdeaCentre 5 14IAB7", "Desktop"),
    ("Yoga AIO 7 27ARH7", "Desktop"),
    ("Legion T5 26IOB6", "Desktop"),
    ("M75q Tiny Gen 2", "Desktop"),
    ("DESKTOPS-AND-ALL-IN-ONES/THINKCENTRE-M-SERIES-TINY/FAKE", "Desktop"),
    # Dell
    ("Latitude 5440", "Laptop"),
    ("Precision 5570", "Laptop"),
    ("Precision 7680", "Laptop"),
    ("Precision 3581", "Laptop"),
    ("Precision 7865 Tower", "Desktop"),
    ("Precision 5820", "Desktop"),
    ("Precision 3660", "Desktop"),
    ("OptiPlex 7010 Micro", "Desktop"),
    ("Inspiron 3020", None),
    ("XPS 13 9340", None),
    # HP
    ("EliteBook 840 G10", "Laptop"),
    ("ProBook 450 G9", "Laptop"),
    ("ZBook Firefly 14 G10", "Laptop"),
    ("EliteDesk 800 G6 SFF", "Desktop"),
    ("ProDesk 400 G7", "Desktop"),
    ("Z2 G9", "Desktop"),
    ("Elite Mini 800 G9", "Desktop"),
    # Apple / Microsoft
    ("MacBook Pro 14", "Laptop"),
    ("Mac mini M2", "Desktop"),
    ("iMac 24", "Desktop"),
    ("Surface Laptop 5", "Laptop"),
    ("Surface Pro 9", None),
    ("", None),
]


@pytest.mark.parametrize("text, expected", CASES)
def test_computer_category(text, expected):
    assert computer_category(text) == expected


def test_several_texts_and_none():
    assert computer_category(None, "Lenovo", "LAPTOPS-AND-NETBOOKS/X") == "Laptop"
    assert computer_category(None, None) is None


def test_resolve_category_legacy_only():
    assert resolve_category("Workstation", "ThinkPad T14") == "Laptop"
    assert resolve_category("Workstation", "OptiPlex 3000") == "Desktop"
    assert resolve_category("Workstation", "Mystery 9000") == "Workstation"
    assert resolve_category("Workstation") == "Workstation"
    assert resolve_category("Monitor", "ThinkPad T14") == "Monitor"   # only legacy values are mapped
    assert resolve_category("Desktop", "ThinkPad T14") == "Desktop"   # an explicit choice is kept
