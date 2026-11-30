import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config


def _config(db_path: Path) -> Config:
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_upgrade_from_old_records_table_keeps_legacy_row(tmp_path, monkeypatch):
    db_path = tmp_path / "old.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE records (
            id VARCHAR(24) PRIMARY KEY, kind VARCHAR(48) NOT NULL, status VARCHAR(16) NOT NULL,
            fields JSON NOT NULL, result JSON NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
        )""")
        conn.execute("INSERT INTO records VALUES ('legacy-1','drop-route','ok','{}','{}','2026-11-28 00:00:00','2026-11-28 00:00:00')")
    monkeypatch.setenv("DROP_ROUTE_DB", str(db_path))
    cfg = _config(db_path)
    command.stamp(cfg, "0001")
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id FROM records").fetchone()[0] == "legacy-1"
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"batches", "teams", "stops", "route_revisions", "delivery_receipts"} <= tables
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version == "0002"
        columns = {row[1]: row[2] for row in conn.execute("PRAGMA table_info(records)")}
        assert "VARCHAR" in columns["created_at"].upper() or "TEXT" in columns["created_at"].upper()
