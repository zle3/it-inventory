"""supplies: quantity-tracked supply items with history, plus the editable IT Device Purchasing Guideline.

Creates supply_items, supply_history, guideline_sections, guideline_meta and guideline_releases (published,
immutable guideline versions; none yet), then seeds generic example content for a fresh install:
  - a sample IT supplies list as supply items, quantity 0 and no reorder point, in category order;
  - an example purchasing guideline (generic categories and specifications, placeholder links, no prices),
    plus a "Default items" section where the default supply items are listed;
  - guideline version 1.0.2 with a short change note.
Every seeded row is ordinary editable data: replace it with your own site's policy and products in the app.

One item per physically different stock-keeping unit (monitor arms, privacy screens, patch cable lengths, power
cords, spare chargers and so on are separate items). Desktops and laptops are not stock items: the guideline's
device sections cover them.
Guideline defaults: monitors, docks, laptop accessories, cables, keyboard and mouse, audio and video, power.
Spares, desktop support tools and supplies are not defaults (editable in the app).

Data is frozen here (copied, not imported) so this migration never changes when the app does.
Portable SQL (SQLite and PostgreSQL); no explicit ids, so PostgreSQL sequences stay in step.

Revision ID: 0008
Revises: 0007
"""
import json
from datetime import datetime, timezone

from alembic import context, op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

EXAMPLE = "https://www.example.com/products/"  # placeholder shop; replace links with your own supplier's in the app

# (category, name, min_specs, product_name, part_number, links, in_guideline, notes)
ITEMS = [
    ("Monitors", 'Monitor, 24" QHD',
     '24", 1440p (QHD), 1x DisplayPort, 1x HDMI, VESA 100 mount, height-adjustable stand',
     "Example 24-inch QHD monitor", None, [EXAMPLE + "monitor-24-qhd"], True, None),
    ("Monitors", "Monitor arm, single", 'VESA 75/100, clamp or grommet mount, holds a 24" monitor', None, None, [],
     True, None),
    ("Monitors", "Monitor arm, dual", 'VESA 75/100, clamp or grommet mount, holds two 24" monitors', None, None, [],
     True, None),
    ("Monitors", "Tiny desktop mount",
     "Bracket that mounts a mini desktop on the back of a monitor or under a desk", None, None, [], True, None),
    ("Docks", "Regular dock",
     "Thunderbolt 4, 100W to laptop, 2x DisplayPort, 1 Gb Ethernet, MAC address pass-through",
     "Example Thunderbolt 4 Dock", "EXAMPLE-DOCK-100", [EXAMPLE + "thunderbolt-4-dock"], True, None),
    ("Docks", "Workstation dock",
     "Thunderbolt 4, 170W to laptop, 2x DisplayPort, 1 Gb Ethernet, MAC address pass-through",
     "Example Thunderbolt 4 Workstation Dock", "EXAMPLE-DOCK-170", [EXAMPLE + "thunderbolt-4-workstation-dock"],
     True, "Order with the workstation dock split cable."),
    ("Docks", "Workstation dock split cable", "Split cable for the workstation dock, if the dock needs one",
     None, None, [], True, None),
    ("Laptop accessories", "USB-C charger, 65W", "65W USB-C, for standard laptops", None, None, [], True, None),
    ("Laptop accessories", "USB-C charger, 100W", "100W USB-C, for performance laptops", None, None, [], True, None),
    ("Laptop accessories", "Charger, 170W", "170W, for workstation laptops", None, None, [], True, None),
    ("Laptop accessories", 'Privacy screen, 14"', '14" laptops', None, None, [], True, None),
    ("Laptop accessories", 'Privacy screen, 16"', '16" laptops', None, None, [], True, None),
    ("Laptop accessories", "Cable lock", None, None, None, [], True, None),
    ("Cables", "DisplayPort to DisplayPort cable, 6 ft", "DP 1.4", None, None, [], True, None),
    ("Cables", "HDMI to HDMI cable, 6 ft", "HDMI 2.0", None, None, [], True, None),
    ("Cables", "USB-C to USB-C cable", "100W rated", None, None, [], True, None),
    ("Cables", "Thunderbolt 4 cable", "Dock replacement", None, None, [], True, None),
    ("Cables", "Ethernet patch cable, Cat6, 6 in", "Cat6", None, None, [], True, None),
    ("Cables", "Ethernet patch cable, Cat6, 1 ft", "Cat6", None, None, [], True, None),
    ("Cables", "Ethernet patch cable, Cat6, 3 ft", "Cat6", None, None, [], True, None),
    ("Cables", "Ethernet patch cable, Cat6, 7 ft", "Cat6", None, None, [], True, None),
    ("Cables", "Ethernet patch cable, Cat6, 14 ft", "Cat6", None, None, [], True, None),
    ("Cables", "Power cord, C13", "C13, for desktops and monitors", None, None, [], True, None),
    ("Cables", "Power cord, C5", "C5 (cloverleaf), for laptop chargers", None, None, [], True, None),
    ("Cables", "Power cord, C7", "C7 (figure 8), for laptop chargers", None, None, [], True, None),
    ("Keyboard and mouse", "Keyboard and mouse, wired", None, None, None, [], True, None),
    ("Keyboard and mouse", "Wireless keyboard and mouse combo", None, None, None, [], True, None),
    ("Keyboard and mouse", "Wireless keyboard with built-in touchpad", None, None, None, [], True, None),
    ("Keyboard and mouse", "Wireless mouse, ergonomic", None, None, None, [], True, None),
    ("Keyboard and mouse", "Wireless keyboard, ergonomic", None, None, None, [], True, None),
    ("Keyboard and mouse", "Washable keyboard and mouse", "For shared or wash-down areas", None, None, [], True, None),
    ("Audio and video", "Headset, wired", None, None, None, [], True, None),
    ("Audio and video", "Headset, wireless", None, None, None, [], True, None),
    ("Audio and video", "Webcam, 1080p", "1080p", None, None, [], True, None),
    ("Audio and video", "Conferencing device (speakerphone)", None, None, None, [], True, None),
    ("Power", "Surge protector power strip", None, None, None, [], True, None),
    ("Power", "UPS, non-rackmount", "Non-rackmount", None, None, [], True, None),
    ("Spares", "Spare laptop, standard", "See Specifications by device: Standard laptop", None, None, [], False, None),
    ("Spares", "Spare laptop, performance", "See Specifications by device: Performance laptop", None, None, [],
     False, None),
    ("Spares", "Spare desktop", "See Specifications by device: Standard desktop", None, None, [], False, None),
    ("Spares", "Spare monitor", "Same as Monitor, 24\" QHD", None, None, [], False, None),
    ("Spares", "Spare dock, regular", "Same as Regular dock", None, None, [], False, None),
    ("Spares", "Spare dock, workstation", "Same as Workstation dock", None, None, [], False, None),
    ("Spares", "Spare charger, 65W", "Same as USB-C charger, 65W", None, None, [], False, None),
    ("Spares", "Spare charger, 100W", "Same as USB-C charger, 100W", None, None, [], False, None),
    ("Spares", "Spare charger, 170W", "Same as Charger, 170W", None, None, [], False, None),
    ("Spares", "Spare keyboard and mouse", None, None, None, [], False, None),
    ("Desktop support tools", "USB flash drive for imaging", "32 GB or larger. IT use only", None, None, [], False,
     None),
    ("Desktop support tools", "External SSD", "Data transfer and recovery", None, None, [], False, None),
    ("Desktop support tools", "Drive enclosure", "Data transfer and recovery", None, None, [], False, None),
    ("Desktop support tools", "Toolkit", "Precision screwdrivers, spudgers, anti-static strap", None, None, [], False,
     None),
    ("Desktop support tools", "Ethernet cable tester", None, None, None, [], False, None),
    ("Desktop support tools", "Compressed air", None, None, None, [], False, None),
    ("Desktop support tools", "Screen wipes", None, None, None, [], False, None),
    ("Desktop support tools", "Isopropyl alcohol", None, None, None, [], False, None),
    ("Supplies", "Label printer", None, None, None, [], False, None),
    ("Supplies", "Label printer tape", None, None, None, [], False, None),
    ("Supplies", "Velcro cable ties", None, None, None, [], False, None),
]

# (level, heading, kind, body). A generic example guideline: edit every section in the app to match your site.
SECTIONS = [
    (1, "Purpose", "text",
     "Example guideline: replace this text with your own policy. This document sets a baseline for device categories"
     " and specifications so that every device can be managed and supported as an organization device. Editions that"
     " cannot join your directory (for example, Windows 11 Home) do not qualify."),
    (1, "Categories", "text",
     "| Category | Device type |\n|---|---|\n| Shared workstation | Desktop only |\n"
     "| Standard user | Laptop or desktop |\n| Power user | Laptop or desktop |"),
    (1, "Business-grade definition", "text",
     "A business-grade device is one the manufacturer sells and supports for managed fleets. Brand alone does not"
     " qualify a device. The exact part number must meet all of the following:\n\n"
     "- It belongs to the manufacturer's commercial product line and ships with Windows 11 Pro or higher.\n"
     "- It includes a 3-year manufacturer warranty with next-business-day onsite support.\n"
     "- The manufacturer publishes model-specific Windows 11 drivers and BIOS updates, and provides enterprise"
     " tools, including driver packs, to automate deployment and updates.\n"
     "- IT can deploy, manage, and track it using manufacturer or in-house tools.\n\n"
     "Look up driver packs and deployment details on the manufacturer's"
     " [deployment page](https://www.example.com/deployment). A listed model must still meet every requirement in"
     " this guideline."),
    (1, "Preferred manufacturer", "text",
     "Example: name your preferred manufacturer here and say why. Staying with one manufacturer means IT can use the"
     " same driver and BIOS update tools, warranty process, and device management tools across all devices.\n\n"
     "Any other manufacturer must meet every requirement in this guideline."),
    (1, "Warranty and support", "text",
     "Every device should be purchased with a 3-year warranty that includes onsite support.\n\n"
     "| Coverage | Why it matters |\n|---|---|\n"
     "| Next-business-day onsite support | A technician comes onsite the next business day after remote"
     " troubleshooting, which limits downtime. |\n"
     "| Accidental damage protection | Covers accidental damage such as spills and drops. Standard warranty coverage"
     " does not include this damage. |\n"
     "| Keep your drive | If a drive fails, it stays with you instead of going back to the manufacturer, so the data"
     " stays in your custody. |"),
    (1, "Minimum specifications for all devices", "text",
     "| Item | Requirement |\n|---|---|\n"
     "| Operating system | Windows 11 Pro or higher |\n"
     "| Processor type | Intel or AMD x64 processor. Standard devices use a 5-tier processor or higher. Performance"
     " devices use a 7-tier processor or higher. |\n"
     "| Networking | Wi-Fi 6 or newer and a 1 Gb RJ-45 Ethernet port |\n"
     "| Security | TPM 2.0 |\n"
     "| Warranty and support | 3-year warranty with next-business-day onsite support |\n"
     "| Drivers | Model-specific updates delivered through the manufacturer's enterprise tools and driver packs |\n"
     "| Management | Fleet management and warranty tracking available |"),
    (1, "Specifications by device", "text", ""),
    (2, "STANDARD DESKTOP (Shared workstation, Standard user)", "text",
     "| Models | Example: mini or small form factor business desktop |\n"
     "| Processor | Intel Core Ultra 5 or AMD Ryzen 5, or higher |\n"
     "| Memory | 16 GB DDR5 minimum |\n"
     "| Storage | 512 GB SSD minimum |"),
    (2, "STANDARD LAPTOP (Standard user)", "text",
     "| Models | Example: 14\" or 16\" business laptop |\n"
     "| Processor | Intel Core Ultra 5 or AMD Ryzen AI 5, or higher |\n"
     "| Memory | 16 GB DDR5 or LPDDR5X minimum |\n"
     "| Storage | 512 GB SSD minimum |\n"
     '| Screen size | 14", 16" |\n'
     "| Display | Non-touch |"),
    (2, "PERFORMANCE DESKTOP (Power user)", "text",
     "| Models | Example: small form factor or tower business desktop |\n"
     "| Processor | Intel Core Ultra 7 or AMD Ryzen 7, or higher |\n"
     "| Memory | 32 GB DDR5 minimum |\n"
     "| Storage | 1 TB SSD minimum |"),
    (2, "PERFORMANCE LAPTOP (Power user)", "text",
     "| Models | Example: 14\" or 16\" mobile workstation |\n"
     "| Processor | Intel Core Ultra 7 or AMD Ryzen AI 7, or higher |\n"
     "| Memory | 32 GB DDR5 or LPDDR5X minimum |\n"
     "| Storage | 1 TB SSD minimum |\n"
     '| Screen size | 14", 16" |\n'
     "| Display | Non-touch |"),
    (1, "Bulk purchasing and refresh", "text",
     "Devices should be purchased and refreshed in bulk whenever possible, rather than one at a time. Planned batches"
     " let you request volume pricing from a reseller or directly from the manufacturer. They also keep more devices"
     " on the same model, which simplifies support."),
    (1, "Pre-approved products", "text",
     "Example: list the exact products people may buy without a quote. Replace the rows below with your own.\n\n"
     "| Category | Product | Link |\n|---|---|---|\n"
     f"| Standard desktop | Example desktop, Core Ultra 5, 16 GB, 512 GB SSD, Windows 11 Pro | [Example]({EXAMPLE}"
     "standard-desktop) |\n"
     f"| Standard laptop | Example laptop, Ryzen AI 5, 16 GB, 512 GB SSD, Windows 11 Pro | [Example]({EXAMPLE}"
     "standard-laptop) |"),
    (1, "Default items", "supplies",
     "Desktops and laptops: see Specifications by device and Pre-approved products.\n\n"
     "These are the standard monitors, docks, accessories, cables and peripherals. Buy the listed part number when"
     " one is given; otherwise buy a product that meets the minimum specifications."),
]

TITLE = "IT Device Purchasing Guideline"
VERSION = "1.0.2"
CHANGE_NOTE = ("Added default items: monitors, docks, laptop accessories, cables, keyboard and mouse, audio and video,"
               " and power.")


def _missing(table: str) -> bool:
    """True if the table does not exist yet. Offline (--sql) runs always create."""
    return context.is_offline_mode() or not sa.inspect(op.get_bind()).has_table(table)


def upgrade():
    # Idempotent: a re-run after a manual stamp back (tests do this for 0006/0007) creates and seeds only what is
    # missing, so existing items, history and guideline edits are never touched.
    if _missing("supply_items"):
        _create_and_seed()


def _create_and_seed():
    op.create_table(
        "supply_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("min_specs", sa.Text(), nullable=True),
        sa.Column("product_name", sa.String(length=200), nullable=True),
        sa.Column("part_number", sa.String(length=80), nullable=True),
        sa.Column("links", sa.JSON(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reorder_at", sa.Integer(), nullable=True),
        sa.Column("location", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("in_guideline", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "supply_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("field", sa.String(length=40), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(["item_id"], ["supply_items.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_supply_history_item_id", "supply_history", ["item_id"], unique=False)
    sections = op.create_table(
        "guideline_sections",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    meta = op.create_table(
        "guideline_meta",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("version", sa.String(length=20), nullable=False),
        sa.Column("change_note", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "guideline_releases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("change_note", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_by", sa.String(length=80), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("docx", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version"),
    )

    now = datetime.now(timezone.utc)
    positions = {}
    rows = []
    for category, name, specs, product, part, links, default, notes in ITEMS:
        positions[category] = positions.get(category, 0) + 1
        rows.append(dict(category=category, position=positions[category], name=name, min_specs=specs,
                         product_name=product, part_number=part, links=json.dumps(links), quantity=0, reorder_at=None,
                         location=None, notes=notes, active=True, in_guideline=default, created_at=now,
                         updated_at=now))
    # links as JSON text: renders as a plain string literal in offline (--sql) runs too; both databases accept it.
    types = dict(category=sa.String, position=sa.Integer, name=sa.String, min_specs=sa.Text, product_name=sa.String,
                 part_number=sa.String, links=sa.Text, quantity=sa.Integer, reorder_at=sa.Integer, location=sa.String,
                 notes=sa.Text, active=sa.Boolean, in_guideline=sa.Boolean, created_at=sa.DateTime(timezone=True),
                 updated_at=sa.DateTime(timezone=True))
    supply_items = sa.table("supply_items", *(sa.column(k, t) for k, t in types.items()))
    op.bulk_insert(supply_items, rows)
    op.bulk_insert(sections, [dict(position=i, level=level, heading=heading, kind=kind, body=body)
                              for i, (level, heading, kind, body) in enumerate(SECTIONS, 1)])
    op.bulk_insert(meta, [dict(title=TITLE, version=VERSION, change_note=CHANGE_NOTE, updated_at=now)])


def downgrade():
    op.drop_table("guideline_releases")
    op.drop_table("guideline_meta")
    op.drop_table("guideline_sections")
    op.drop_index("ix_supply_history_item_id", table_name="supply_history")
    op.drop_table("supply_history")
    op.drop_table("supply_items")
