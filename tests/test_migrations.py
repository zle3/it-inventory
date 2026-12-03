"""Migrations stay in sync with app/models.py and preserve data. Fake rows only."""
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

import app.models  # noqa: F401
from app.db import Base
from app.migrate import current_revision, head_revision, upgrade_to_head


def _file_engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'm.db'}")


def test_upgrade_empty_db_matches_models(tmp_path):
    engine = _file_engine(tmp_path)
    upgrade_to_head(engine)
    with engine.connect() as conn:
        mc = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(mc, Base.metadata)
    assert diff == [], f"models and migrations differ; add a migration: {diff}"
    assert current_revision(engine) == head_revision()


def test_single_head():
    from alembic.script import ScriptDirectory
    from app.migrate import alembic_config
    assert len(ScriptDirectory.from_config(alembic_config()).get_heads()) == 1


def test_data_survives_repeated_upgrade(tmp_path):
    engine = _file_engine(tmp_path)
    upgrade_to_head(engine)
    now = "2026-01-01 00:00:00.000000"  # strings: portable, no sqlite adapter warnings
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO people (id, name_enc, active, created_at) VALUES (1, :n, 1, :t)"),
            {"n": b"encrypted-Test Person 1", "t": now})
        conn.execute(text(
            "INSERT INTO devices (id, category, serial, status, disposition, manual_fields, warranty_end,"
            " assigned_person_id, created_at, updated_at) VALUES"
            " (1, 'Workstation', 'FAKESN001', 'Deployed', '', '[]', :w, 1, :t, :t),"
            " (2, 'Monitor', 'FAKESN002', 'In stock', 'Keep', '[\"location\"]', NULL, NULL, :t, :t)"),
            {"w": "2027-05-01", "t": now})
        conn.execute(text(
            "INSERT INTO device_history (device_id, at, actor, field, old_value, new_value)"
            " VALUES (1, :t, 'admin', 'status', 'In stock', 'Deployed')"), {"t": now})

    upgrade_to_head(engine)  # idempotent: already at head
    upgrade_to_head(engine)

    with engine.connect() as conn:
        devices = conn.execute(text("SELECT serial, status, assigned_person_id FROM devices ORDER BY id")).all()
        assert [tuple(r) for r in devices] == [("FAKESN001", "Deployed", 1), ("FAKESN002", "In stock", None)]
        assert conn.execute(text("SELECT name_enc FROM people")).scalar_one() == b"encrypted-Test Person 1"
        assert conn.execute(text("SELECT count(*) FROM device_history")).scalar_one() == 1
    assert current_revision(engine) == head_revision()


def _upgrade_to(engine, rev):
    from alembic import command
    from app.migrate import alembic_config
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, rev)


def test_0006_strips_lenovo_barcode_prefix(tmp_path):
    """Fake rows at 0005 -> upgrade: prefixed Lenovo serials fixed, conflicts noted once, others untouched."""
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0005")
    now = "2026-01-01 00:00:00.000000"
    rows = [  # id, serial, manufacturer, lookup_source, looked_up_at, lookup_error
        (1, "SFAKE0001", "Lenovo", "lenovo", now, "Warranty/specs not found at Lenovo"),
        (2, "1S21QR001EUSFAKE0002", "LENOVO", None, None, None),
        (3, "SFAKE0003", "Lenovo", "lenovo", now, "Warranty/specs not found at Lenovo"),  # conflicts with 4
        (4, "FAKE0003", "Lenovo", "lenovo", now, None),
        (5, "SD00FAKE", "Lenovo", "lenovo", now, None),          # real serial starting with S
        (6, "SFAKE0006", "Dell", None, None, None),               # not Lenovo
        (7, "SFAKE0007", None, "lenovo", now, "Serial not found at Lenovo"),
        (8, "SABCDEFGH", "Lenovo", None, None, None),             # 9 letters: not the barcode shape
    ]
    with engine.begin() as conn:
        for r in rows:
            conn.execute(text(
                "INSERT INTO devices (id, category, serial, manufacturer, lookup_source, looked_up_at, lookup_error,"
                " status, disposition, manual_fields, created_at, updated_at)"
                " VALUES (:id, 'Workstation', :s, :m, :src, :at, :err, 'In stock', '', '[]', :t, :t)"),
                {"id": r[0], "s": r[1], "m": r[2], "src": r[3], "at": r[4], "err": r[5], "t": now})

    upgrade_to_head(engine)
    upgrade_to_head(engine)  # idempotent

    with engine.connect() as conn:
        got = {r.id: tuple(r) for r in conn.execute(text(
            "SELECT id, serial, looked_up_at, lookup_error FROM devices ORDER BY id"))}
        hist = [tuple(r) for r in conn.execute(text(
            "SELECT device_id, actor, field, old_value, new_value FROM device_history"
            " WHERE actor = 'serial-fix-0006' ORDER BY id"))]
    assert got[1] == (1, "FAKE0001", None, None)                  # stripped, lookup reset -> pending
    assert got[2] == (2, "FAKE0002", None, None)
    assert got[3][1] == "SFAKE0003" and got[3][3] is not None    # conflict: left as it was
    assert got[4][1] == "FAKE0003"
    assert got[5][1] == "SD00FAKE" and got[6][1] == "SFAKE0006" and got[8][1] == "SABCDEFGH"
    assert got[7] == (7, "FAKE0007", None, None)
    assert hist == [
        (1, "serial-fix-0006", "serial", "SFAKE0001", "FAKE0001"),
        (2, "serial-fix-0006", "serial", "1S21QR001EUSFAKE0002", "FAKE0002"),
        (3, "serial-fix-0006", "serial_fix", "SFAKE0003",
         "Barcode prefix not removed: serial FAKE0003 is already used by device #4"),
        (7, "serial-fix-0006", "serial", "SFAKE0007", "FAKE0007"),
    ]

    # Running the data step again (e.g. after a manual stamp back) adds nothing new.
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0005'"))
    upgrade_to_head(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM device_history"
                                 " WHERE actor = 'serial-fix-0006'")).scalar_one() == 4


def test_0007_splits_workstation_into_desktop_and_laptop(tmp_path):
    """Fake rows at 0006 -> upgrade: recognized Workstations become Laptop/Desktop with history; unknown ones stay
    Workstation with one note; other categories untouched; saved views widened; re-running changes nothing."""
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0006")
    now = "2026-01-01 00:00:00.000000"
    rows = [  # id, category, model, manufacturer, vendor_product_id
        (1, "Workstation", "ThinkPad P14s Gen 4", "Lenovo", None),
        (2, "Workstation", None, "Lenovo", "DESKTOPS-AND-ALL-IN-ONES/THINKCENTRE-M-SERIES-TINY/M70Q/11DT/X/FAKE0002"),
        (3, "Workstation", "OptiPlex 7010 Micro", "Dell", None),
        (4, "Workstation", "Inspiron 3020", "Dell", None),       # ambiguous: not guessed
        (5, "Workstation", None, None, None),                     # nothing known
        (6, "Monitor", "ThinkVision T24", "Lenovo", None),        # other category: untouched
        (7, "Workstation", "Precision 7680", "Dell", None),
    ]
    with engine.begin() as conn:
        for r in rows:
            conn.execute(text(
                "INSERT INTO devices (id, category, serial, model, manufacturer, vendor_product_id, status,"
                " disposition, manual_fields, created_at, updated_at)"
                " VALUES (:id, :c, :s, :m, :mf, :p, 'In stock', '', '[]', :t, :t)"),
                {"id": r[0], "c": r[1], "s": f"FAKE000{r[0]}", "m": r[2], "mf": r[3], "p": r[4], "t": now})
        conn.execute(text("INSERT INTO saved_views (name, query, is_default, created_at)"
                          " VALUES ('Computers', 'category=Workstation&hide=Disposed', 0, :t),"
                          " ('Monitors', 'category=Monitor', 0, :t)"), {"t": now})

    upgrade_to_head(engine)

    def state():
        with engine.connect() as conn:
            cats = dict(conn.execute(text("SELECT id, category FROM devices")).all())
            hist = [tuple(r) for r in conn.execute(text(
                "SELECT device_id, actor, field, old_value, new_value FROM device_history ORDER BY id"))]
            vq = dict(conn.execute(text("SELECT name, query FROM saved_views")).all())
        return cats, hist, vq

    cats, hist, vq = state()
    assert cats == {1: "Laptop", 2: "Desktop", 3: "Desktop", 4: "Workstation", 5: "Workstation", 6: "Monitor",
                    7: "Laptop"}
    a = "category-split-0007"
    assert [h for h in hist if h[2] == "category"] == [
        (1, a, "category", "Workstation", "Laptop"), (2, a, "category", "Workstation", "Desktop"),
        (3, a, "category", "Workstation", "Desktop"), (7, a, "category", "Workstation", "Laptop")]
    assert [(h[0], h[1], h[2]) for h in hist if h[2] == "category_split"] == [
        (4, a, "category_split"), (5, a, "category_split")]
    assert vq["Computers"] == "category=Desktop%2CLaptop%2CWorkstation&hide=Disposed"
    assert vq["Monitors"] == "category=Monitor"

    # Run the data step again (stamp back to 0006): nothing new.
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0006'"))
    upgrade_to_head(engine)
    assert state() == (cats, hist, vq)


def test_0007_frozen_rules_match_app_helper():
    import importlib.util
    from pathlib import Path
    from app.categories import computer_category
    path = Path(__file__).parent.parent / "migrations" / "versions" / "0007_split_workstation.py"
    spec = importlib.util.spec_from_file_location("m0007", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    from test_categories import CASES
    for text_, expected in CASES:
        assert m.classify(text_) == computer_category(text_) == expected, text_


def test_0009_drops_untouched_spares_and_keeps_counted_ones(tmp_path):
    """Fake rows at 0008 -> upgrade: untouched Spares items (and their history) deleted; counted/edited ones kept
    inactive and out of the guideline with one note; other items and published releases untouched; re-run no-op."""
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0008")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        ids = dict(conn.execute(text("SELECT name, id FROM supply_items")).all())
        assert sum(1 for n in ids if n.startswith("Spare ")) == 10
        spares = {n: i for n, i in ids.items() if n.startswith("Spare ")}
        counted, reorder, off = ids["Spare charger, 65W"], ids["Spare monitor"], ids["Spare laptop, standard"]
        conn.execute(text("UPDATE supply_items SET quantity = 3, in_guideline = 1 WHERE id = :i"), {"i": counted})
        conn.execute(text("UPDATE supply_items SET reorder_at = 2 WHERE id = :i"), {"i": reorder})
        conn.execute(text("UPDATE supply_items SET active = 0 WHERE id = :i"), {"i": off})
        conn.execute(text(
            "INSERT INTO supply_history (item_id, at, actor, field, old_value, new_value) VALUES"
            " (:c, :t, 'admin', 'quantity', '0', '3'), (:c, :t, 'admin', 'in_guideline', 'no', 'yes'),"
            " (:r, :t, 'admin', 'reorder_at', NULL, '2'), (:o, :t, 'admin', 'active', 'yes', 'no')"),
            {"c": counted, "r": reorder, "o": off, "t": now})
        # an item a person added to Spares and never touched again: deleted with its "created" row
        conn.execute(text(
            "INSERT INTO supply_items (category, position, name, links, quantity, active, in_guideline, created_at,"
            " updated_at) VALUES ('Spares', 99, 'FAKE spare', '[]', 0, 1, 0, :t, :t)"), {"t": now})
        fake = conn.execute(text("SELECT id FROM supply_items WHERE name = 'FAKE spare'")).scalar_one()
        conn.execute(text("INSERT INTO supply_history (item_id, at, actor, field, new_value)"
                          " VALUES (:i, :t, 'admin', 'created', 'FAKE spare')"), {"i": fake, "t": now})
        conn.execute(text(
            "INSERT INTO guideline_releases (version, title, published_at, published_by, snapshot, docx)"
            " VALUES ('1.0.2', 'T', :t, 'admin', :s, :d)"),
            {"t": now, "s": '{"supplies": [{"category": "Spares", "items": [{"name": "Spare dock, regular"}]}]}',
             "d": b"FAKEDOCX"})
        others = conn.execute(text("SELECT count(*) FROM supply_items WHERE category != 'Spares'")).scalar_one()

    upgrade_to_head(engine)

    def state():
        with engine.connect() as conn:
            items = {r[0]: tuple(r[1:]) for r in conn.execute(text(
                "SELECT id, category, quantity, reorder_at, active, in_guideline FROM supply_items"
                " WHERE category = 'Spares'"))}
            hist = [tuple(r) for r in conn.execute(text(
                "SELECT item_id, actor, field, old_value, new_value FROM supply_history ORDER BY id"))]
            rel = tuple(conn.execute(text("SELECT snapshot, docx FROM guideline_releases")).one())
            n = conn.execute(text("SELECT count(*) FROM supply_items WHERE category != 'Spares'")).scalar_one()
        return items, hist, rel, n

    items, hist, rel, n = state()
    assert items == {counted: ("Spares", 3, None, 0, 0), reorder: ("Spares", 0, 2, 0, 0),
                     off: ("Spares", 0, None, 0, 0)}
    assert n == others
    gone = set(spares.values()) - set(items) | {fake}
    assert len(gone) == 8 and not [h for h in hist if h[0] in gone]
    a = "spares-drop-0009"
    assert sorted(h for h in hist if h[1] == a and h[2] != "spares_drop") == sorted([
        (counted, a, "active", "yes", "no"), (counted, a, "in_guideline", "yes", "no"),
        (reorder, a, "active", "yes", "no")])
    assert sorted(h[0] for h in hist if h[1] == a and h[2] == "spares_drop") == sorted([counted, reorder, off])
    assert "Spare dock, regular" in rel[0] and rel[1] == b"FAKEDOCX"  # published release untouched

    # Run the data step again (stamp back to 0008): nothing new.
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0008'"))
    upgrade_to_head(engine)
    assert state() == (items, hist, rel, n)


def test_0006_fixed_devices_are_pending_for_lookup(tmp_path):
    from sqlalchemy.orm import sessionmaker
    from app.models import Device
    from app.routers.imports import _pending_where
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0005")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO devices (id, category, serial, manufacturer, lookup_source, looked_up_at, status,"
            " disposition, manual_fields, created_at, updated_at) VALUES (1, 'Workstation', 'SFAKE0001', 'Lenovo',"
            " 'lenovo', '2026-01-01 00:00:00', 'In stock', '', '[]', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"))
    upgrade_to_head(engine)
    session = sessionmaker(bind=engine)()
    try:
        from sqlalchemy import select
        assert session.scalars(select(Device.serial).where(*_pending_where())).all() == ["FAKE0001"]
    finally:
        session.close()


def test_baseline_creates_every_model_table(tmp_path):
    engine = _file_engine(tmp_path)
    upgrade_to_head(engine)
    tables = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert "alembic_version" in tables


def test_health_reports_only_status_version_schema(client, db):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"status", "version", "schema"}
    assert body["status"] == "ok"
    assert body["version"] == "dev"


def test_health_schema_is_head_after_migration(tmp_path, client, db):
    from sqlalchemy.orm import sessionmaker
    from app.db import get_db
    from app.main import app as fastapi_app
    engine = _file_engine(tmp_path)
    upgrade_to_head(engine)
    session = sessionmaker(bind=engine)()
    fastapi_app.dependency_overrides[get_db] = lambda: session
    try:
        assert client.get("/health").json()["schema"] == head_revision()
    finally:
        session.close()


def test_health_needs_no_login(db):
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.main import app as fastapi_app
    fastapi_app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(fastapi_app, follow_redirects=False) as c:
            r = c.get("/health")
        assert r.status_code == 200
        assert r.json()["schema"] is None  # create_all db, never stamped
    finally:
        fastapi_app.dependency_overrides.clear()


def test_version_from_env(monkeypatch):
    import importlib
    from app import version
    monkeypatch.setenv("APP_VERSION", "v1.2.3-test")
    try:
        assert importlib.reload(version).APP_VERSION == "v1.2.3-test"
    finally:
        monkeypatch.delenv("APP_VERSION")
        importlib.reload(version)


def test_migrations_render_for_postgresql():
    """Offline (--sql) run against the PostgreSQL dialect: catches SQLite-only constructs. No server needed."""
    import io
    from alembic import command
    from app.migrate import alembic_config
    cfg = alembic_config()
    buf = io.StringIO()
    cfg.output_buffer = buf
    cfg.set_main_option("sqlalchemy.url", "postgresql://")
    command.upgrade(cfg, "head", sql=True)
    sql = buf.getvalue()
    assert "CREATE TABLE devices" in sql
    assert "BYTEA" in sql and "TIMESTAMP WITH TIME ZONE" in sql


# --- owner scripts (no docker here: syntax check + the log scrubber) ---
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.mark.parametrize("name", ["update", "rollback", "diagnose"])
def test_owner_scripts_are_valid_bash(name):
    path = SCRIPTS / name
    assert path.stat().st_mode & 0o111, f"{name} must be executable"
    subprocess.run(["bash", "-n", str(path)], check=True)


def test_diagnose_scrubber_removes_emails_and_query_strings():
    log = ('INFO: 172.18.0.1 - "GET /devices?q=Test+Person+1&status=Deployed HTTP/1.1" 200\n'
           "lookup failed for test.person1@example.com\n"
           "GET /devices/12 HTTP/1.1 200\n")
    out = subprocess.run([str(SCRIPTS / "diagnose"), "--scrub"], input=log, capture_output=True,
                         text=True, check=True).stdout
    assert "Test+Person" not in out and "status=Deployed" not in out
    assert "example.com" not in out and "person1" not in out
    assert "GET /devices?[removed] HTTP/1.1" in out
    assert "GET /devices/12 HTTP/1.1 200" in out


def test_0010_adds_empty_typical_price_and_downgrade_drops_it(tmp_path):
    """Fake rows at 0009 -> 0010: every item keeps its data and has no price (nothing prefilled); published releases
    untouched; downgrade to 0009 drops the column and keeps the rows; upgrading again works."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0009")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO supply_items (category, position, name, links, quantity, reorder_at, active, in_guideline,"
            " created_at, updated_at) VALUES ('Cables', 99, 'FAKE cable', '[]', 7, 2, 1, 0, :t, :t)"), {"t": now})
        conn.execute(text(
            "INSERT INTO guideline_releases (version, title, published_at, published_by, snapshot, docx)"
            " VALUES ('1.0.2', 'T', :t, 'admin', :s, :d)"),
            {"t": now, "s": '{"supplies": [{"category": "Cables", "items": [{"name": "FAKE cable"}]}]}',
             "d": b"FAKEDOCX"})
        before = conn.execute(text("SELECT count(*) FROM supply_items")).scalar_one()

    upgrade_to_head(engine)
    upgrade_to_head(engine)  # idempotent
    cols = {c["name"]: c for c in inspect(engine).get_columns("supply_items")}
    assert cols["typical_price"]["nullable"]
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM supply_items")).scalar_one() == before
        assert conn.execute(text("SELECT count(*) FROM supply_items WHERE typical_price IS NOT NULL")).scalar_one() == 0
        assert tuple(conn.execute(text("SELECT quantity, reorder_at FROM supply_items WHERE name = 'FAKE cable'"))
                     .one()) == (7, 2)
        conn.execute(text("UPDATE supply_items SET typical_price = 12.5 WHERE name = 'FAKE cable'"))
        rel = tuple(conn.execute(text("SELECT snapshot, docx FROM guideline_releases")).one())
    assert "typical_price" not in rel[0] and rel[1] == b"FAKEDOCX"

    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0009")
    assert "typical_price" not in {c["name"] for c in inspect(engine).get_columns("supply_items")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM supply_items")).scalar_one() == before
        assert tuple(conn.execute(text("SELECT quantity, reorder_at FROM supply_items WHERE name = 'FAKE cable'"))
                     .one()) == (7, 2)
    upgrade_to_head(engine)
    assert current_revision(engine) == head_revision()
    assert "typical_price" in {c["name"] for c in inspect(engine).get_columns("supply_items")}


def _sections(engine):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(
            "SELECT position, level, heading, body FROM guideline_sections ORDER BY position, id"))]


def _stamp(engine, rev):
    from alembic import command
    from app.migrate import alembic_config
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.stamp(cfg, rev)


def test_0011_adds_shipping_section_after_bulk_purchasing(tmp_path):
    """0010 -> 0011: "Shipping and delivery" lands right after "Bulk purchasing and refresh", later sections move
    down one, published releases untouched; a re-run adds nothing; downgrade removes it and closes the gap."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0010")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO guideline_releases (version, title, published_at, published_by, snapshot, docx)"
            " VALUES ('1.0.2', 'T', '2026-01-01 00:00:00.000000', 'admin', '{\"sections\": []}', :d)"),
            {"d": b"FAKEDOCX"})
    before = _sections(engine)
    heads = [h for _, _, h, _ in before]
    assert "Shipping and delivery" not in heads

    upgrade_to_head(engine)
    after = _sections(engine)
    got = [h for _, _, h, _ in after]
    i = got.index("Shipping and delivery")
    assert got[i - 1] == "Bulk purchasing and refresh" and got[i + 1] == "Pre-approved products"
    assert got[:i] + got[i + 1:] == heads
    assert len({p for p, *_ in after}) == len(after)  # positions stay distinct
    level, body = after[i][1], after[i][3]
    assert level == 1 and body.startswith("All packages must be addressed to ATTN: <department>.")
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT snapshot, docx FROM guideline_releases")).one()) == (
            '{"sections": []}', b"FAKEDOCX")

    _stamp(engine, "0010")  # re-run the data step: nothing new
    upgrade_to_head(engine)
    assert _sections(engine) == after

    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0010")
    assert _sections(engine) == before
    upgrade_to_head(engine)
    assert _sections(engine) == after


def test_0011_skips_when_owner_already_added_it(tmp_path):
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0010")
    with engine.begin() as conn:
        conn.execute(text("UPDATE guideline_sections SET body = body || :b WHERE heading = 'Purpose'"),
                     {"b": "\n\nShip everything to attn: Receiving."})
    before = _sections(engine)
    _upgrade_to(engine, "0015")
    assert _sections(engine) == before

    engine2 = create_engine(f"sqlite:///{tmp_path / 'm2.db'}")
    _upgrade_to(engine2, "0010")
    with engine2.begin() as conn:
        conn.execute(text("INSERT INTO guideline_sections (position, level, heading, kind, body)"
                          " VALUES (99, 1, 'Shipping and delivery', 'text', 'Owner text')"))
    before = _sections(engine2)
    _upgrade_to(engine2, "0015")
    assert _sections(engine2) == before


def test_0011_edited_section_survives_downgrade_and_renamed_anchors(tmp_path):
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0010")
    with engine.begin() as conn:  # owner renamed both anchors: falls back to just before "Default items"
        conn.execute(text("UPDATE guideline_sections SET heading = 'Buying in bulk'"
                          " WHERE heading = 'Bulk purchasing and refresh'"))
        conn.execute(text("UPDATE guideline_sections SET heading = 'Approved list' WHERE heading = 'Pre-approved products'"))
    upgrade_to_head(engine)
    got = [h for _, _, h, _ in _sections(engine)]
    assert got[got.index("Shipping and delivery") + 1] == "Default items"

    with engine.begin() as conn:
        conn.execute(text("UPDATE guideline_sections SET body = 'Owner edit. ATTN: Receiving.'"
                          " WHERE heading = 'Shipping and delivery'"))
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0010")
    assert "Shipping and delivery" in [h for _, _, h, _ in _sections(engine)]  # edited: kept


def test_0013_moves_each_item_quantity_to_a_no_upc_row_and_downgrade_sums_back(tmp_path):
    """Fake rows at 0012 -> 0013: every item gets exactly one "No UPC" row holding its quantity (a re-run adds
    nothing); downgrade copies the row sums back into supply_items.quantity and drops the table."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0012")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO supply_items (category, position, name, links, quantity, reorder_at, active, in_guideline,"
            " created_at, updated_at) VALUES ('Cables', 99, 'FAKE cable', '[]', 7, 2, 1, 0, :t, :t)"), {"t": now})
        items = conn.execute(text("SELECT count(*) FROM supply_items")).scalar_one()
        total = conn.execute(text("SELECT sum(quantity) FROM supply_items")).scalar_one()

    upgrade_to_head(engine)
    _stamp(engine, "0012")
    upgrade_to_head(engine)  # re-run: nothing new
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM supply_upcs")).scalar_one() == items
        assert conn.execute(text("SELECT count(*) FROM supply_upcs WHERE upc IS NOT NULL")).scalar_one() == 0
        assert conn.execute(text("SELECT sum(quantity) FROM supply_upcs")).scalar_one() == total
        assert conn.execute(text(
            "SELECT u.quantity FROM supply_upcs u JOIN supply_items i ON i.id = u.item_id"
            " WHERE i.name = 'FAKE cable'")).scalar_one() == 7
        fid = conn.execute(text("SELECT id FROM supply_items WHERE name = 'FAKE cable'")).scalar_one()
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                          " VALUES (:i, '012345678905', 5, :t, :t)"), {"i": fid, "t": now})

    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0012")
    assert "supply_upcs" not in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT quantity FROM supply_items WHERE name = 'FAKE cable'")).scalar_one() == 12
        assert conn.execute(text("SELECT count(*) FROM supply_items")).scalar_one() == items
    upgrade_to_head(engine)
    assert current_revision(engine) == head_revision()


def test_0014_widens_barcode_keeps_values_and_constraints_and_downgrade_refuses_to_truncate(tmp_path):
    """0013 -> 0014: supply_upcs.upc holds 40 characters, existing values unchanged, unique / one-No-barcode /
    quantity >= 0 still enforced; downgrade fails while a longer barcode exists and works once it is gone."""
    import pytest
    from alembic import command
    from sqlalchemy.exc import IntegrityError
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0013")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO supply_items (category, position, name, links, quantity, active, in_guideline,"
            " created_at, updated_at) VALUES ('Cables', 99, 'FAKE cable', '[]', 0, 1, 0, :t, :t)"), {"t": now})
        fid = conn.execute(text("SELECT id FROM supply_items WHERE name = 'FAKE cable'")).scalar_one()
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                          " VALUES (:i, '012345678905', 5, :t, :t), (:i, NULL, 1, :t, :t)"), {"i": fid, "t": now})
        rows = conn.execute(text("SELECT count(*) FROM supply_upcs")).scalar_one()

    _upgrade_to(engine, "0014")
    _stamp(engine, "0013")
    _upgrade_to(engine, "0014")  # re-run: skipped
    col = {c["name"]: c for c in inspect(engine).get_columns("supply_upcs")}["upc"]
    assert col["type"].length == 40
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM supply_upcs")).scalar_one() == rows
        assert conn.execute(text("SELECT quantity FROM supply_upcs WHERE upc = '012345678905'")).scalar_one() == 5
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                          " VALUES (:i, 'X004MO938B-LONG-FAKE', 0, :t, :t)"), {"i": fid, "t": now})
    for sql in ("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                " VALUES (:i, '012345678905', 0, :t, :t)",           # barcode unique
                "INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                " VALUES (:i, NULL, 0, :t, :t)",                     # one No barcode row per item
                "INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                " VALUES (:i, 'FAKE-NEG', -1, :t, :t)"):             # quantity >= 0
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text(sql), {"i": fid, "t": now})

    cfg = alembic_config()
    with pytest.raises(RuntimeError, match="longer than 14"), engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0013")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM supply_upcs WHERE upc = 'X004MO938B-LONG-FAKE'")).scalar_one()
        conn.execute(text("DELETE FROM supply_upcs WHERE upc = 'X004MO938B-LONG-FAKE'"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0013")
    assert {c["name"]: c for c in inspect(engine).get_columns("supply_upcs")}["upc"]["type"].length == 14
    upgrade_to_head(engine)
    assert current_revision(engine) == head_revision()


def test_0015_allows_several_loose_rows_and_downgrade_merges_them(tmp_path):
    """0014 -> 0015: existing rows untouched; several upc NULL rows per item allowed, barcodes still unique.
    Downgrade merges each item's loose rows into its oldest one (counts summed) and restores the one-row index."""
    import pytest
    from alembic import command
    from sqlalchemy.exc import IntegrityError
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0014")
    now = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO supply_items (category, position, name, links, quantity, active, in_guideline,"
            " created_at, updated_at) VALUES ('Docks', 99, 'FAKE dock', '[]', 0, 1, 0, :t, :t)"), {"t": now})
        fid = conn.execute(text("SELECT id FROM supply_items WHERE name = 'FAKE dock'")).scalar_one()
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, label, quantity, created_at, updated_at)"
                          " VALUES (:i, NULL, 'FAKE old', 2, :t, :t), (:i, 'FAKE-BAR-1', NULL, 5, :t, :t)"),
                     {"i": fid, "t": now})
        before = conn.execute(text("SELECT id, upc, label, quantity FROM supply_upcs ORDER BY id")).all()

    upgrade_to_head(engine)
    _stamp(engine, "0014")
    upgrade_to_head(engine)  # re-run: skipped
    with engine.begin() as conn:
        assert conn.execute(text("SELECT id, upc, label, quantity FROM supply_upcs ORDER BY id")).all() == before
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, label, quantity, created_at, updated_at)"
                          " VALUES (:i, NULL, 'FAKE used', 3, :t, :t), (:i, NULL, 'FAKE used 2', 4, :t, :t)"),
                     {"i": fid, "t": now})
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                          " VALUES (:i, 'FAKE-BAR-1', 0, :t, :t)"), {"i": fid, "t": now})

    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0014")
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT upc, label, quantity FROM supply_upcs WHERE item_id = :i ORDER BY id"),
                            {"i": fid}).all()
        assert [tuple(r) for r in rows] == [(None, "FAKE old", 9), ("FAKE-BAR-1", None, 5)]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO supply_upcs (item_id, upc, quantity, created_at, updated_at)"
                          " VALUES (:i, NULL, 0, :t, :t)"), {"i": fid, "t": now})
    upgrade_to_head(engine)
    assert current_revision(engine) == head_revision()


def test_0016_adds_fingerprint_reader_to_security_row_and_downgrade_reverses(tmp_path):
    """0015 -> 0016: the Security row of the minimum specs gains "fingerprint reader"; re-run is a no-op; an owner-edited
    row is left alone; downgrade restores the old text."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0015")

    def body():
        return [r[3] for r in _sections(engine) if r[2] == "Minimum specifications for all devices"][0]
    before = body()
    assert "| Security | TPM 2.0 |\n" in before and "ingerprint" not in before
    _upgrade_to(engine, "0016")
    after = body()
    assert "| Security | TPM 2.0 and fingerprint reader |\n" in after
    assert after == before.replace("| Security | TPM 2.0 |", "| Security | TPM 2.0 and fingerprint reader |")
    _stamp(engine, "0015")
    _upgrade_to(engine, "0016")
    assert body() == after
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0015")
    assert body() == before
    with engine.begin() as conn:  # owner edited the row: untouched
        conn.execute(text("UPDATE guideline_sections SET body = replace(body, 'TPM 2.0', 'TPM 2.0, BitLocker')"
                          " WHERE heading = 'Minimum specifications for all devices'"))
    edited = body()
    _upgrade_to(engine, "0016")
    assert body() == edited


def test_0017_fingerprint_reader_laptops_only_and_downgrade_reverses(tmp_path):
    """0016 -> 0017: Security row says laptops only; re-run no-op; owner-edited row untouched; downgrade restores."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0016")

    def body():
        return [r[3] for r in _sections(engine) if r[2] == "Minimum specifications for all devices"][0]
    before = body()
    assert "| Security | TPM 2.0 and fingerprint reader |\n" in before
    upgrade_to_head(engine)
    after = body()
    assert "| Security | TPM 2.0; laptops: fingerprint reader |\n" in after
    assert after == before.replace("TPM 2.0 and fingerprint reader", "TPM 2.0; laptops: fingerprint reader")
    _stamp(engine, "0016")
    upgrade_to_head(engine)
    assert body() == after
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0016")
    assert body() == before
    with engine.begin() as conn:
        conn.execute(text("UPDATE guideline_sections SET body = replace(body, 'TPM 2.0', 'TPM 2.0, BitLocker')"
                          " WHERE heading = 'Minimum specifications for all devices'"))
    edited = body()
    upgrade_to_head(engine)
    assert body() == edited


def test_0018_creates_settings_with_defaults_and_downgrade_drops_it(tmp_path):
    """0017 -> 0018: app_settings holds the four settings with the values formerly built into the code; a re-run
    keeps owner edits; downgrade drops the table."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0017")
    assert not inspect(engine).has_table("app_settings")
    _upgrade_to(engine, "0018")

    def rows():
        with engine.connect() as conn:
            return dict(conn.execute(text("SELECT key, value FROM app_settings")).all())

    assert rows() == {"ad_script_path": r"C:\home\tools\Add-ComputerToOU.ps1", "ad_description_marker": "CHANGE ME",
                      "guideline_default_title": "IT Purchasing Guideline", "guideline_author": "IT"}
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_settings SET value = 'FAKE Desk' WHERE key = 'guideline_author'"))
    edited = rows()
    _stamp(engine, "0017")  # re-run: the existing table and its values are kept
    _upgrade_to(engine, "0018")
    assert rows() == edited
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0017")
    assert not inspect(engine).has_table("app_settings")
    _upgrade_to(engine, "0018")
    assert rows()["guideline_author"] == "IT"


def test_0020_creates_tickets_and_seeds_its_settings(tmp_path):
    """0019 -> 0020: empty tickets table and the two export-column settings; downgrade removes both."""
    from alembic import command
    from app.migrate import alembic_config
    engine = _file_engine(tmp_path)
    _upgrade_to(engine, "0019")
    upgrade_to_head(engine)
    assert inspect(engine).has_table("tickets")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM tickets")).scalar() == 0
        settings = dict(conn.execute(text("SELECT key, value FROM app_settings WHERE key LIKE 'tickets_%'")).all())
    assert settings == {"tickets_number_column": "Ticket #", "tickets_summary_column": "Summary Description"}
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0019")
    assert not inspect(engine).has_table("tickets")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM app_settings WHERE key LIKE 'tickets_%'")).scalar() == 0
