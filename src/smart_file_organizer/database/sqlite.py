from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from ..models import FileRecord, PlanItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    source_path TEXT NOT NULL UNIQUE,
    destination_path TEXT,
    filename TEXT NOT NULL,
    extension TEXT NOT NULL,
    mime_type TEXT,
    size INTEGER NOT NULL,
    sha256 TEXT,
    created_at TEXT,
    modified_at TEXT,
    mtime_ns INTEGER,
    media_date TEXT,
    file_type TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    category TEXT NOT NULL,
    subcategory TEXT NOT NULL DEFAULT '',
    classification_confidence REAL NOT NULL DEFAULT 0,
    classification_reason TEXT NOT NULL DEFAULT '[]',
    classification_fingerprint TEXT,
    status TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS ignored (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, reason TEXT NOT NULL,
    processed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    sources TEXT NOT NULL,
    files_discovered INTEGER NOT NULL DEFAULT 0,
    files_processed INTEGER NOT NULL DEFAULT 0,
    unchanged INTEGER NOT NULL DEFAULT 0,
    reclassified INTEGER NOT NULL DEFAULT 0,
    new INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    interrupted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scan_run_files (
    run_id INTEGER NOT NULL REFERENCES scan_runs(id),
    file_id INTEGER NOT NULL REFERENCES files(id),
    seen_status TEXT NOT NULL,
    PRIMARY KEY (run_id, file_id)
);
CREATE TABLE IF NOT EXISTS organization_plans (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    scan_run_id INTEGER REFERENCES scan_runs(id),
    source_scope TEXT,
    destination TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'STANDARD',
    status TEXT NOT NULL,
    operation_count INTEGER NOT NULL DEFAULT 0,
    copy_count INTEGER NOT NULL DEFAULT 0,
    exact_duplicate_count INTEGER NOT NULL DEFAULT 0,
    review_count INTEGER NOT NULL DEFAULT 0,
    duplicate_bytes_avoided INTEGER NOT NULL DEFAULT 0,
    move_count INTEGER NOT NULL DEFAULT 0,
    already_organized_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY, plan_id INTEGER REFERENCES organization_plans(id),
    source TEXT NOT NULL, destination TEXT NOT NULL,
    operation TEXT NOT NULL, category TEXT NOT NULL, subcategory TEXT NOT NULL,
    confidence REAL NOT NULL, reason TEXT NOT NULL, size INTEGER NOT NULL,
    sha256 TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL,
    canonical_source TEXT, canonical_destination TEXT
);
CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY, plan_id INTEGER REFERENCES organization_plans(id),
    source_path TEXT NOT NULL, destination_path TEXT,
    operation TEXT NOT NULL, status TEXT NOT NULL, dry_run INTEGER NOT NULL,
    processed_at TEXT NOT NULL, error TEXT
);
CREATE TABLE IF NOT EXISTS duplicate_cleanup_plans (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    scan_run_id INTEGER NOT NULL REFERENCES scan_runs(id),
    destination TEXT NOT NULL,
    status TEXT NOT NULL,
    group_count INTEGER NOT NULL DEFAULT 0,
    canonical_count INTEGER NOT NULL DEFAULT 0,
    eligible_count INTEGER NOT NULL DEFAULT 0,
    manual_review_count INTEGER NOT NULL DEFAULT 0,
    bundle_protected_count INTEGER NOT NULL DEFAULT 0,
    potential_savings INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS duplicate_cleanup_items (
    id INTEGER PRIMARY KEY,
    cleanup_plan_id INTEGER NOT NULL REFERENCES duplicate_cleanup_plans(id),
    group_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    canonical_source TEXT NOT NULL,
    duplicate_source TEXT,
    action TEXT NOT NULL,
    reason TEXT NOT NULL,
    classification TEXT NOT NULL,
    subcategory TEXT NOT NULL,
    confidence REAL NOT NULL,
    verified INTEGER NOT NULL,
    initial_status TEXT NOT NULL DEFAULT 'PLANNED',
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS consolidation_plans (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    scan_run_id INTEGER NOT NULL REFERENCES scan_runs(id),
    destination TEXT NOT NULL,
    status TEXT NOT NULL,
    legacy_files_inspected INTEGER NOT NULL DEFAULT 0,
    safe_delete_count INTEGER NOT NULL DEFAULT 0,
    move_count INTEGER NOT NULL DEFAULT 0,
    manual_review_count INTEGER NOT NULL DEFAULT 0,
    bundle_protected_count INTEGER NOT NULL DEFAULT 0,
    removable_directory_count INTEGER NOT NULL DEFAULT 0,
    potential_savings INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS consolidation_items (
    id INTEGER PRIMARY KEY,
    consolidation_plan_id INTEGER NOT NULL REFERENCES consolidation_plans(id),
    source TEXT NOT NULL,
    action TEXT NOT NULL,
    destination TEXT,
    canonical_source TEXT,
    size INTEGER NOT NULL,
    sha256 TEXT,
    classification TEXT NOT NULL,
    subcategory TEXT NOT NULL,
    confidence REAL NOT NULL,
    reason TEXT NOT NULL,
    verified INTEGER NOT NULL,
    initial_status TEXT NOT NULL DEFAULT 'PLANNED',
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_source_path ON files(source_path);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE INDEX IF NOT EXISTS idx_files_sha256 ON files(sha256);
CREATE INDEX IF NOT EXISTS idx_files_status ON files(status);
CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
CREATE INDEX IF NOT EXISTS idx_scan_run_files_file ON scan_run_files(file_id);
CREATE INDEX IF NOT EXISTS idx_cleanup_items_plan ON duplicate_cleanup_items(cleanup_plan_id);
CREATE INDEX IF NOT EXISTS idx_consolidation_items_plan
ON consolidation_items(consolidation_plan_id);
"""


def now() -> str:
    return datetime.now(UTC).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = self._open_connection()
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    @contextmanager
    def scan_session(self) -> Iterator[sqlite3.Connection]:
        """Keep scan I/O cheap while committing the active batch on Ctrl+C."""
        connection = self._open_connection()
        try:
            yield connection
            connection.commit()
        except (KeyboardInterrupt, SystemExit):
            connection.commit()
            raise
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _open_connection(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self) -> None:
        with self.connect() as con:
            con.executescript(SCHEMA)
            columns = {row["name"] for row in con.execute("PRAGMA table_info(files)")}
            if "mtime_ns" not in columns:
                con.execute("ALTER TABLE files ADD COLUMN mtime_ns INTEGER")
            if "classification_fingerprint" not in columns:
                con.execute("ALTER TABLE files ADD COLUMN classification_fingerprint TEXT")
            scan_run_columns = {
                row["name"] for row in con.execute("PRAGMA table_info(scan_runs)")
            }
            if "reclassified" not in scan_run_columns:
                con.execute(
                    "ALTER TABLE scan_runs ADD COLUMN reclassified INTEGER NOT NULL DEFAULT 0"
                )
            plan_columns = {row["name"] for row in con.execute("PRAGMA table_info(plans)")}
            if "plan_id" not in plan_columns:
                con.execute(
                    "ALTER TABLE plans ADD COLUMN plan_id INTEGER REFERENCES organization_plans(id)"
                )
            if "canonical_source" not in plan_columns:
                con.execute("ALTER TABLE plans ADD COLUMN canonical_source TEXT")
            if "canonical_destination" not in plan_columns:
                con.execute("ALTER TABLE plans ADD COLUMN canonical_destination TEXT")
            organization_plan_columns = {
                row["name"] for row in con.execute("PRAGMA table_info(organization_plans)")
            }
            for column in (
                "copy_count",
                "exact_duplicate_count",
                "review_count",
                "duplicate_bytes_avoided",
                "move_count",
                "already_organized_count",
            ):
                if column not in organization_plan_columns:
                    con.execute(
                        f"ALTER TABLE organization_plans ADD COLUMN {column} "
                        "INTEGER NOT NULL DEFAULT 0"
                    )
            if "mode" not in organization_plan_columns:
                con.execute(
                    "ALTER TABLE organization_plans ADD COLUMN mode TEXT NOT NULL "
                    "DEFAULT 'STANDARD'"
                )
            operation_columns = {
                row["name"] for row in con.execute("PRAGMA table_info(operations)")
            }
            if "plan_id" not in operation_columns:
                con.execute(
                    "ALTER TABLE operations ADD COLUMN plan_id INTEGER REFERENCES organization_plans(id)"
                )
            cleanup_columns = {
                row["name"]
                for row in con.execute("PRAGMA table_info(duplicate_cleanup_items)")
            }
            if "initial_status" not in cleanup_columns:
                con.execute(
                    "ALTER TABLE duplicate_cleanup_items ADD COLUMN initial_status "
                    "TEXT NOT NULL DEFAULT 'PLANNED'"
                )
            con.execute("CREATE INDEX IF NOT EXISTS idx_plans_plan_id ON plans(plan_id)")
            con.execute("PRAGMA user_version=8")

    def create_scan_run(self, sources: list[Path]) -> int:
        with self.connect() as con:
            cursor = con.execute(
                "INSERT INTO scan_runs(started_at, status, sources) VALUES (?, 'RUNNING', ?)",
                (now(), json.dumps([str(source) for source in sources], ensure_ascii=False)),
            )
            return int(cursor.lastrowid)

    def finish_scan_run(self, run_id: int, summary, status: str) -> None:
        with self.connect() as con:
            con.execute(
                """UPDATE scan_runs SET finished_at=?, status=?, files_discovered=?,
                files_processed=?, unchanged=?, reclassified=?, new=?, changed=?, errors=?,
                interrupted=?
                WHERE id=?""",
                (
                    now(),
                    status,
                    summary.discovered,
                    summary.processed,
                    summary.unchanged,
                    summary.reclassified,
                    summary.new,
                    summary.changed,
                    summary.errors,
                    int(summary.interrupted),
                    run_id,
                ),
            )

    @staticmethod
    def link_run_file(
        connection: sqlite3.Connection, run_id: int, file_id: int, seen_status: str
    ) -> None:
        connection.execute(
            """INSERT INTO scan_run_files(run_id, file_id, seen_status) VALUES (?, ?, ?)
            ON CONFLICT(run_id, file_id) DO UPDATE SET seen_status=excluded.seen_status""",
            (run_id, file_id, seen_status),
        )

    def scan_run(self, run_id: int) -> sqlite3.Row | None:
        with self.connect() as con:
            return con.execute("SELECT * FROM scan_runs WHERE id=?", (run_id,)).fetchone()

    def scan_run_sources(self, run_id: int) -> list[Path]:
        row = self.scan_run(run_id)
        if row is None:
            raise ValueError(f"Scan run does not exist: {run_id}")
        return [Path(value) for value in json.loads(row["sources"])]

    def upsert_file(self, record: FileRecord, connection: sqlite3.Connection | None = None) -> int:
        values = (
            str(record.source_path),
            record.filename,
            record.extension,
            record.mime_type,
            record.size,
            record.sha256,
            record.created_at,
            record.modified_at,
            record.mtime_ns,
            record.media_date,
            record.file_type,
            record.metadata_json,
            record.category,
            record.subcategory,
            record.classification_confidence,
            record.classification_reason,
            record.classification_fingerprint,
            record.status,
            now(),
            record.error,
        )
        if connection is not None:
            self._upsert_file(connection, values)
            return self.file_id(connection, record.source_path)
        else:
            with self.connect() as con:
                self._upsert_file(con, values)
                return self.file_id(con, record.source_path)

    @staticmethod
    def _upsert_file(con: sqlite3.Connection, values: tuple) -> None:
        con.execute(
            """INSERT INTO files (
                    source_path, filename, extension, mime_type, size, sha256,
                    created_at, modified_at, mtime_ns, media_date, file_type, metadata_json,
                    category, subcategory, classification_confidence,
                    classification_reason, classification_fingerprint, status, processed_at, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_path) DO UPDATE SET
                    filename=excluded.filename, extension=excluded.extension,
                    mime_type=excluded.mime_type, size=excluded.size,
                    sha256=CASE WHEN files.size=excluded.size
                        AND files.mtime_ns=excluded.mtime_ns THEN files.sha256 ELSE NULL END,
                    created_at=excluded.created_at, modified_at=excluded.modified_at,
                    mtime_ns=excluded.mtime_ns,
                    media_date=excluded.media_date, file_type=excluded.file_type,
                    metadata_json=excluded.metadata_json, category=excluded.category,
                    subcategory=excluded.subcategory,
                    classification_confidence=excluded.classification_confidence,
                    classification_reason=excluded.classification_reason,
                    classification_fingerprint=excluded.classification_fingerprint,
                    status=excluded.status, processed_at=excluded.processed_at,
                    error=excluded.error""",
            values,
        )

    def add_ignored(
        self, path: Path, reason: str, connection: sqlite3.Connection | None = None
    ) -> None:
        if connection is not None:
            connection.execute(
                "INSERT INTO ignored(path, reason, processed_at) VALUES (?, ?, ?)",
                (str(path), reason, now()),
            )
        else:
            with self.connect() as con:
                con.execute(
                    "INSERT INTO ignored(path, reason, processed_at) VALUES (?, ?, ?)",
                    (str(path), reason, now()),
                )

    @staticmethod
    def known_file(connection: sqlite3.Connection, source_path: Path) -> sqlite3.Row | None:
        return connection.execute(
            """SELECT id, size, mtime_ns, modified_at, file_type, media_date,
            metadata_json, category, subcategory, classification_confidence, classification_reason,
            classification_fingerprint
            FROM files WHERE source_path=?""",
            (str(source_path),),
        ).fetchone()

    @staticmethod
    def file_id(connection: sqlite3.Connection, source_path: Path) -> int:
        row = connection.execute(
            "SELECT id FROM files WHERE source_path=?", (str(source_path),)
        ).fetchone()
        if row is None:
            raise ValueError(f"File record was not stored: {source_path}")
        return int(row["id"])

    @staticmethod
    def mark_mtime_ns(connection: sqlite3.Connection, source_path: Path, mtime_ns: int) -> None:
        connection.execute(
            "UPDATE files SET mtime_ns=? WHERE source_path=?", (mtime_ns, str(source_path))
        )

    @staticmethod
    def update_classification(
        connection: sqlite3.Connection,
        source_path: Path,
        classification,
        fingerprint: str,
        file_type: str,
    ) -> None:
        connection.execute(
            """UPDATE files SET category=?, subcategory=?, classification_confidence=?,
            classification_reason=?, classification_fingerprint=?, file_type=?, processed_at=?
            WHERE source_path=?""",
            (
                classification.category,
                classification.subcategory,
                classification.confidence,
                json.dumps(classification.reasons, ensure_ascii=False),
                fingerprint,
                file_type,
                now(),
                str(source_path),
            ),
        )

    @staticmethod
    def update_metadata_classification(
        connection: sqlite3.Connection,
        source_path: Path,
        metadata: dict,
        media_date: str | None,
        classification,
        fingerprint: str,
        file_type: str,
    ) -> None:
        connection.execute(
            """UPDATE files SET metadata_json=?, media_date=?, category=?, subcategory=?,
            classification_confidence=?, classification_reason=?, classification_fingerprint=?,
            file_type=?, processed_at=? WHERE source_path=?""",
            (
                json.dumps(metadata, ensure_ascii=False, default=str),
                media_date,
                classification.category,
                classification.subcategory,
                classification.confidence,
                json.dumps(classification.reasons, ensure_ascii=False),
                fingerprint,
                file_type,
                now(),
                str(source_path),
            ),
        )

    def update_hash(self, source_path: str, digest: str | None, error: str | None = None) -> None:
        with self.connect() as con:
            con.execute(
                "UPDATE files SET sha256=?, error=COALESCE(?, error), status=? WHERE source_path=?",
                (digest, error, "HASH_ERROR" if error else "HASHED", source_path),
            )

    def rows(self, query: str, parameters: tuple = ()) -> Iterator[sqlite3.Row]:
        with self.connect() as con:
            cursor = con.execute(query, parameters)
            while rows := cursor.fetchmany(1000):
                yield from rows

    def scalar(self, query: str, parameters: tuple = ()) -> int | float | str | None:
        with self.connect() as con:
            row = con.execute(query, parameters).fetchone()
            return row[0] if row else 0

    def create_organization_plan(
        self,
        destination: Path,
        scan_run_id: int | None = None,
        source_scope: Path | None = None,
        mode: str = "STANDARD",
    ) -> int:
        with self.connect() as con:
            cursor = con.execute(
                """INSERT INTO organization_plans(
                created_at, scan_run_id, source_scope, destination, mode, status)
                VALUES (?, ?, ?, ?, ?, 'BUILDING')""",
                (
                    now(),
                    scan_run_id,
                    str(source_scope) if source_scope else None,
                    str(destination),
                    mode,
                ),
            )
            return int(cursor.lastrowid)

    def insert_plan_items(self, plan_id: int, items: Iterator[PlanItem]) -> int:
        count = 0
        with self.connect() as con:
            for item in items:
                con.execute(
                    """INSERT INTO plans(plan_id, source, destination, operation, category,
                    subcategory, confidence, reason, size, sha256, status, created_at,
                    canonical_source, canonical_destination)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        plan_id,
                        str(item.source),
                        str(item.destination),
                        item.operation,
                        item.category,
                        item.subcategory,
                        item.confidence,
                        item.reason,
                        item.size,
                        item.sha256,
                        item.status,
                        now(),
                        str(item.canonical_source) if item.canonical_source else None,
                        str(item.canonical_destination) if item.canonical_destination else None,
                    ),
                )
                con.execute(
                    "UPDATE files SET destination_path=? WHERE source_path=?",
                    (str(item.destination), str(item.source)),
                )
                count += 1
            counts = con.execute(
                """SELECT
                SUM(CASE WHEN operation='COPY' THEN 1 ELSE 0 END),
                SUM(CASE WHEN operation='MOVE' THEN 1 ELSE 0 END),
                SUM(CASE WHEN operation='EXACT_DUPLICATE' THEN 1 ELSE 0 END),
                SUM(CASE WHEN operation='ALREADY_ORGANIZED' THEN 1 ELSE 0 END),
                SUM(CASE WHEN operation IN ('COPY', 'MOVE') AND
                    (category='00_PARA_REVISAR' OR subcategory LIKE '99_PARA_REVISAR%')
                    THEN 1 ELSE 0 END),
                SUM(CASE WHEN operation='EXACT_DUPLICATE' THEN size ELSE 0 END)
                FROM plans WHERE plan_id=?""",
                (plan_id,),
            ).fetchone()
            con.execute(
                """UPDATE organization_plans SET status='PLANNED', operation_count=?,
                copy_count=?, move_count=?, exact_duplicate_count=?, already_organized_count=?,
                review_count=?,
                duplicate_bytes_avoided=? WHERE id=?""",
                (count, *(value or 0 for value in counts), plan_id),
            )
        return count

    def organization_plan(self, plan_id: int) -> sqlite3.Row | None:
        with self.connect() as con:
            return con.execute("SELECT * FROM organization_plans WHERE id=?", (plan_id,)).fetchone()

    def update_plan_status(self, plan_id: int, status: str) -> None:
        with self.connect() as con:
            con.execute("UPDATE organization_plans SET status=? WHERE id=?", (status, plan_id))

    def update_plan_item_status(self, plan_item_id: int, status: str) -> None:
        with self.connect() as con:
            con.execute("UPDATE plans SET status=? WHERE id=?", (status, plan_item_id))

    def log_operation(
        self,
        source: Path,
        destination: Path | None,
        operation: str,
        status: str,
        dry_run: bool,
        error: str | None = None,
        plan_id: int | None = None,
    ) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO operations(plan_id, source_path, destination_path, operation,
                status, dry_run, processed_at, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    plan_id,
                    str(source),
                    str(destination) if destination else None,
                    operation,
                    status,
                    int(dry_run),
                    now(),
                    error,
                ),
            )

    def create_duplicate_cleanup_plan(self, run_id: int, destination: Path) -> int:
        with self.connect() as con:
            cursor = con.execute(
                """INSERT INTO duplicate_cleanup_plans(
                created_at, scan_run_id, destination, status)
                VALUES (?, ?, ?, 'BUILDING')""",
                (now(), run_id, str(destination)),
            )
            return int(cursor.lastrowid)

    def insert_duplicate_cleanup_items(self, plan_id: int, items: list) -> None:
        with self.connect() as con:
            for item in items:
                con.execute(
                    """INSERT INTO duplicate_cleanup_items(
                    cleanup_plan_id, group_id, sha256, size, canonical_source,
                    duplicate_source, action, reason, classification, subcategory,
                    confidence, verified, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLANNED', ?)""",
                    (
                        plan_id,
                        item.group_id,
                        item.sha256,
                        item.size,
                        str(item.canonical_source),
                        str(item.duplicate_source) if item.duplicate_source else None,
                        item.action,
                        item.reason,
                        item.classification,
                        item.subcategory,
                        item.confidence,
                        int(item.verified),
                        now(),
                    ),
                )
            counts = con.execute(
                """SELECT COUNT(DISTINCT group_id),
                SUM(CASE WHEN action='KEEP_CANONICAL' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='DELETE_EXACT_DUPLICATE' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='MANUAL_REVIEW' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='SKIP_BUNDLE_ASSET' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='DELETE_EXACT_DUPLICATE' THEN size ELSE 0 END)
                FROM duplicate_cleanup_items WHERE cleanup_plan_id=?""",
                (plan_id,),
            ).fetchone()
            con.execute(
                """UPDATE duplicate_cleanup_plans SET status='PLANNED', group_count=?,
                canonical_count=?, eligible_count=?, manual_review_count=?,
                bundle_protected_count=?, potential_savings=? WHERE id=?""",
                (*(value or 0 for value in counts), plan_id),
            )

    def duplicate_cleanup_plan(self, plan_id: int) -> sqlite3.Row | None:
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM duplicate_cleanup_plans WHERE id=?", (plan_id,)
            ).fetchone()

    def update_duplicate_cleanup_plan_status(self, plan_id: int, status: str) -> None:
        with self.connect() as con:
            con.execute(
                "UPDATE duplicate_cleanup_plans SET status=? WHERE id=?", (status, plan_id)
            )

    def update_duplicate_cleanup_item(
        self, item_id: int, status: str, error: str | None = None
    ) -> None:
        with self.connect() as con:
            con.execute(
                """UPDATE duplicate_cleanup_items SET status=?, processed_at=?, error=?
                WHERE id=?""",
                (status, now(), error, item_id),
            )

    def create_consolidation_plan(self, run_id: int, destination: Path) -> int:
        with self.connect() as con:
            cursor = con.execute(
                """INSERT INTO consolidation_plans(
                created_at, scan_run_id, destination, status)
                VALUES (?, ?, ?, 'BUILDING')""",
                (now(), run_id, str(destination)),
            )
            return int(cursor.lastrowid)

    def insert_consolidation_items(self, plan_id: int, items: list) -> None:
        with self.connect() as con:
            for item in items:
                con.execute(
                    """INSERT INTO consolidation_items(
                    consolidation_plan_id, source, action, destination, canonical_source,
                    size, sha256, classification, subcategory, confidence, reason,
                    verified, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLANNED', ?)""",
                    (
                        plan_id,
                        str(item.source),
                        item.action,
                        str(item.destination) if item.destination else None,
                        str(item.canonical_source) if item.canonical_source else None,
                        item.size,
                        item.sha256,
                        item.classification,
                        item.subcategory,
                        item.confidence,
                        item.reason,
                        int(item.verified),
                        now(),
                    ),
                )
            counts = con.execute(
                """SELECT
                SUM(CASE WHEN action NOT IN ('KEEP', 'REMOVE_EMPTY_DIRECTORY') THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='SAFE_DELETE_DUPLICATE' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='MOVE_TO_CANONICAL' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='MANUAL_REVIEW' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='SKIP_BUNDLE' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='REMOVE_EMPTY_DIRECTORY' THEN 1 ELSE 0 END),
                SUM(CASE WHEN action='SAFE_DELETE_DUPLICATE' THEN size ELSE 0 END)
                FROM consolidation_items WHERE consolidation_plan_id=?""",
                (plan_id,),
            ).fetchone()
            con.execute(
                """UPDATE consolidation_plans SET status='PLANNED',
                legacy_files_inspected=?, safe_delete_count=?, move_count=?,
                manual_review_count=?, bundle_protected_count=?,
                removable_directory_count=?, potential_savings=? WHERE id=?""",
                (*(value or 0 for value in counts), plan_id),
            )

    def consolidation_plan(self, plan_id: int) -> sqlite3.Row | None:
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM consolidation_plans WHERE id=?", (plan_id,)
            ).fetchone()

    def update_consolidation_plan_status(self, plan_id: int, status: str) -> None:
        with self.connect() as con:
            con.execute("UPDATE consolidation_plans SET status=? WHERE id=?", (status, plan_id))

    def update_consolidation_item(
        self, item_id: int, status: str, error: str | None = None
    ) -> None:
        with self.connect() as con:
            con.execute(
                """UPDATE consolidation_items SET status=?, processed_at=?, error=?
                WHERE id=?""",
                (status, now(), error, item_id),
            )
