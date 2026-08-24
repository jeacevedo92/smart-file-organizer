from __future__ import annotations

import sqlite3
from pathlib import Path

from smart_file_organizer.database import Database
from smart_file_organizer.database.sqlite import SCHEMA


def test_v010_database_is_migrated_without_losing_rows(tmp_path: Path) -> None:
    path = tmp_path / "v010.db"
    connection = sqlite3.connect(path)
    connection.execute(
        """CREATE TABLE files (
        id INTEGER PRIMARY KEY, source_path TEXT NOT NULL UNIQUE,
        destination_path TEXT, filename TEXT NOT NULL, extension TEXT NOT NULL,
        mime_type TEXT, size INTEGER NOT NULL, sha256 TEXT, created_at TEXT,
        modified_at TEXT, media_date TEXT, file_type TEXT NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}', category TEXT NOT NULL,
        subcategory TEXT NOT NULL DEFAULT '', classification_confidence REAL NOT NULL DEFAULT 0,
        classification_reason TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL,
        processed_at TEXT NOT NULL, error TEXT)"""
    )
    connection.execute(
        """INSERT INTO files(source_path, filename, extension, size, file_type,
        category, status, processed_at) VALUES ('/fictional/a.txt', 'a.txt', '.txt', 3,
        'DOCUMENT', '00_PARA_REVISAR', 'SCANNED', '2026-01-01')"""
    )
    connection.execute(
        """CREATE TABLE plans (
        id INTEGER PRIMARY KEY, source TEXT NOT NULL, destination TEXT NOT NULL,
        operation TEXT NOT NULL, category TEXT NOT NULL, subcategory TEXT NOT NULL,
        confidence REAL NOT NULL, reason TEXT NOT NULL, size INTEGER NOT NULL,
        sha256 TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL)"""
    )
    connection.execute(
        """INSERT INTO plans(source, destination, operation, category, subcategory,
        confidence, reason, size, status, created_at) VALUES (
        '/fictional/a.txt', '/fictional/out/a.txt', 'COPY', '00_PARA_REVISAR', '',
        0, 'legacy', 3, 'PLANNED', '2026-01-01')"""
    )
    connection.execute(
        """CREATE TABLE operations (
        id INTEGER PRIMARY KEY, source_path TEXT NOT NULL, destination_path TEXT,
        operation TEXT NOT NULL, status TEXT NOT NULL, dry_run INTEGER NOT NULL,
        processed_at TEXT NOT NULL, error TEXT)"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()
    columns = {row["name"] for row in database.rows("PRAGMA table_info(files)")}
    assert "mtime_ns" in columns
    assert "classification_fingerprint" in columns
    assert database.scalar("SELECT COUNT(*) FROM files") == 1
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT COUNT(*) FROM scan_runs") == 0
    assert database.scalar("SELECT COUNT(*) FROM organization_plans") == 0
    assert database.scalar("SELECT COUNT(*) FROM plans") == 1
    plan_columns = {row["name"] for row in database.rows("PRAGMA table_info(plans)")}
    operation_columns = {row["name"] for row in database.rows("PRAGMA table_info(operations)")}
    assert "plan_id" in plan_columns
    assert "plan_id" in operation_columns
    assert database.scalar("SELECT plan_id FROM plans") is None


def test_v3_database_adds_classification_fields_and_preserves_history(tmp_path: Path) -> None:
    path = tmp_path / "v3.db"
    v3_schema = SCHEMA.replace("    classification_fingerprint TEXT,\n", "").replace(
        "    reclassified INTEGER NOT NULL DEFAULT 0,\n", ""
    )
    connection = sqlite3.connect(path)
    connection.executescript(v3_schema)
    connection.execute("PRAGMA user_version=3")
    connection.execute(
        """INSERT INTO files(source_path, filename, extension, size, file_type, category,
        status, processed_at) VALUES ('/fictional/books/title.pdf', 'title.pdf', '.pdf', 10,
        'DOCUMENT', '00_PARA_REVISAR', 'SCANNED', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO scan_runs(started_at, finished_at, status, sources, files_discovered,
        files_processed) VALUES ('2026-01-01', '2026-01-01', 'COMPLETED', '[]', 1, 1)"""
    )
    connection.execute(
        """INSERT INTO organization_plans(created_at, destination, status, operation_count)
        VALUES ('2026-01-01', '/fictional/out', 'COMPLETED', 1)"""
    )
    connection.execute(
        """INSERT INTO plans(plan_id, source, destination, operation, category, subcategory,
        confidence, reason, size, status, created_at) VALUES
        (1, '/fictional/books/title.pdf', '/fictional/out/title.pdf', 'COPY',
        '00_PARA_REVISAR', '', 0, 'legacy', 10, 'COPY_OK', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO operations(plan_id, source_path, destination_path, operation, status,
        dry_run, processed_at) VALUES (1, '/fictional/books/title.pdf',
        '/fictional/out/title.pdf', 'COPY', 'COPY_OK', 0, '2026-01-01')"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()

    file_columns = {row["name"] for row in database.rows("PRAGMA table_info(files)")}
    run_columns = {row["name"] for row in database.rows("PRAGMA table_info(scan_runs)")}
    assert "classification_fingerprint" in file_columns
    assert "reclassified" in run_columns
    assert database.scalar("SELECT classification_fingerprint FROM files") is None
    assert database.scalar("SELECT reclassified FROM scan_runs") == 0
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT COUNT(*) FROM files") == 1
    assert database.scalar("SELECT COUNT(*) FROM scan_runs") == 1
    assert database.scalar("SELECT COUNT(*) FROM organization_plans") == 1
    assert database.scalar("SELECT COUNT(*) FROM plans") == 1
    assert database.scalar("SELECT COUNT(*) FROM operations") == 1


def test_v4_database_adds_plan_deduplication_fields_without_losing_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v4.db"
    v4_schema = SCHEMA.replace(
        """    operation_count INTEGER NOT NULL DEFAULT 0,
    copy_count INTEGER NOT NULL DEFAULT 0,
    exact_duplicate_count INTEGER NOT NULL DEFAULT 0,
    review_count INTEGER NOT NULL DEFAULT 0,
    duplicate_bytes_avoided INTEGER NOT NULL DEFAULT 0
""",
        "    operation_count INTEGER NOT NULL DEFAULT 0\n",
    ).replace(
        """    sha256 TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL,
    canonical_source TEXT, canonical_destination TEXT
""",
        "    sha256 TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL\n",
    )
    connection = sqlite3.connect(path)
    connection.executescript(v4_schema)
    connection.execute("PRAGMA user_version=4")
    connection.execute(
        """INSERT INTO files(source_path, filename, extension, size, file_type, category,
        status, processed_at) VALUES ('/fictional/a.pdf', 'a.pdf', '.pdf', 4, 'DOCUMENT',
        '00_PARA_REVISAR', 'SCANNED', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO scan_runs(started_at, finished_at, status, sources)
        VALUES ('2026-01-01', '2026-01-01', 'COMPLETED', '[]')"""
    )
    connection.execute(
        """INSERT INTO organization_plans(created_at, destination, status, operation_count)
        VALUES ('2026-01-01', '/fictional/out', 'COMPLETED', 1)"""
    )
    connection.execute(
        """INSERT INTO plans(plan_id, source, destination, operation, category, subcategory,
        confidence, reason, size, status, created_at) VALUES
        (1, '/fictional/a.pdf', '/fictional/out/a.pdf', 'COPY', '00_PARA_REVISAR', '',
        0, 'legacy', 4, 'COPY_OK', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO operations(plan_id, source_path, destination_path, operation, status,
        dry_run, processed_at) VALUES
        (1, '/fictional/a.pdf', '/fictional/out/a.pdf', 'COPY', 'COPY_OK', 0, '2026-01-01')"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()

    plan_columns = {row["name"] for row in database.rows("PRAGMA table_info(plans)")}
    index_columns = {
        row["name"] for row in database.rows("PRAGMA table_info(organization_plans)")
    }
    assert {"canonical_source", "canonical_destination"} <= plan_columns
    assert {
        "copy_count",
        "exact_duplicate_count",
        "review_count",
        "duplicate_bytes_avoided",
    } <= index_columns
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT canonical_source FROM plans") is None
    assert database.scalar("SELECT exact_duplicate_count FROM organization_plans") == 0
    assert database.scalar("SELECT COUNT(*) FROM files") == 1
    assert database.scalar("SELECT COUNT(*) FROM scan_runs") == 1
    assert database.scalar("SELECT COUNT(*) FROM plans") == 1
    assert database.scalar("SELECT COUNT(*) FROM operations") == 1


def test_v5_database_adds_internal_plan_fields_without_losing_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v5.db"
    v5_schema = SCHEMA.replace("    mode TEXT NOT NULL DEFAULT 'STANDARD',\n", "").replace(
        """    duplicate_bytes_avoided INTEGER NOT NULL DEFAULT 0,
    move_count INTEGER NOT NULL DEFAULT 0,
    already_organized_count INTEGER NOT NULL DEFAULT 0
""",
        "    duplicate_bytes_avoided INTEGER NOT NULL DEFAULT 0\n",
    )
    connection = sqlite3.connect(path)
    connection.executescript(v5_schema)
    connection.execute("PRAGMA user_version=5")
    connection.execute(
        """INSERT INTO organization_plans(created_at, destination, status, operation_count,
        copy_count) VALUES ('2026-01-01', '/fictional/out', 'COMPLETED', 1, 1)"""
    )
    connection.execute(
        """INSERT INTO plans(plan_id, source, destination, operation, category, subcategory,
        confidence, reason, size, status, created_at) VALUES
        (1, '/fictional/a.pdf', '/fictional/out/a.pdf', 'COPY', '00_PARA_REVISAR', '',
        0, 'legacy', 4, 'COPY_OK', '2026-01-01')"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()

    columns = {
        row["name"] for row in database.rows("PRAGMA table_info(organization_plans)")
    }
    assert {"mode", "move_count", "already_organized_count"} <= columns
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT mode FROM organization_plans") == "STANDARD"
    assert database.scalar("SELECT move_count FROM organization_plans") == 0
    assert database.scalar("SELECT already_organized_count FROM organization_plans") == 0
    assert database.scalar("SELECT COUNT(*) FROM plans") == 1


def test_v6_database_adds_cleanup_audit_tables_without_losing_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v6.db"
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.execute("DROP TABLE duplicate_cleanup_items")
    connection.execute("DROP TABLE duplicate_cleanup_plans")
    connection.execute("PRAGMA user_version=6")
    connection.execute(
        """INSERT INTO files(source_path, filename, extension, size, file_type, category,
        status, processed_at) VALUES ('/fictional/a.pdf', 'a.pdf', '.pdf', 4, 'DOCUMENT',
        '00_PARA_REVISAR', 'SCANNED', '2026-01-01')"""
    )
    connection.execute(
        """INSERT INTO scan_runs(started_at, finished_at, status, sources)
        VALUES ('2026-01-01', '2026-01-01', 'COMPLETED', '[]')"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()

    tables = {
        row["name"]
        for row in database.rows("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"duplicate_cleanup_plans", "duplicate_cleanup_items"} <= tables
    cleanup_columns = {
        row["name"]
        for row in database.rows("PRAGMA table_info(duplicate_cleanup_items)")
    }
    assert {"initial_status", "status", "processed_at", "error"} <= cleanup_columns
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT COUNT(*) FROM files") == 1
    assert database.scalar("SELECT COUNT(*) FROM scan_runs") == 1


def test_v7_database_adds_consolidation_tables_without_losing_cleanup_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v7.db"
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.execute("DROP TABLE consolidation_items")
    connection.execute("DROP TABLE consolidation_plans")
    connection.execute("PRAGMA user_version=7")
    connection.execute(
        """INSERT INTO scan_runs(started_at, finished_at, status, sources)
        VALUES ('2026-01-01', '2026-01-01', 'COMPLETED', '[]')"""
    )
    connection.execute(
        """INSERT INTO duplicate_cleanup_plans(
        created_at, scan_run_id, destination, status)
        VALUES ('2026-01-01', 1, '/fictional/out', 'COMPLETED')"""
    )
    connection.commit()
    connection.close()

    database = Database(path)
    database.initialize()

    tables = {
        row["name"]
        for row in database.rows("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"consolidation_plans", "consolidation_items"} <= tables
    assert database.scalar("PRAGMA user_version") == 8
    assert database.scalar("SELECT COUNT(*) FROM duplicate_cleanup_plans") == 1
