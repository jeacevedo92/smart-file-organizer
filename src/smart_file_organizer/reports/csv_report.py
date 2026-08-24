from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

from ..database import Database


class ReportWriter:
    def __init__(self, database: Database, directory: Path):
        self.database = database
        self.directory = directory

    def all(self) -> None:
        self.inventory()
        self.plan_index()
        self.errors()
        self.ignored()

    def inventory(self) -> Path:
        return self._query("inventory.csv", "SELECT * FROM files ORDER BY source_path")

    def duplicates(self, rows: Iterable | None = None, suffix: str = "scoped") -> Path:
        if rows is not None:
            return self._write(f"duplicates_{suffix}.csv", rows)
        return self._query(
            "duplicates.csv",
            """SELECT * FROM files WHERE sha256 IN (
            SELECT sha256 FROM files WHERE sha256 IS NOT NULL
            GROUP BY size, sha256 HAVING COUNT(*) > 1) ORDER BY sha256, source_path""",
        )

    def plan(self, plan_id: int) -> Path:
        return self._query(
            f"organization_plan_{plan_id}.csv",
            """SELECT source, destination, operation, category, subcategory,
            confidence, reason, size, sha256, canonical_source, canonical_destination FROM plans
            WHERE plan_id=? ORDER BY id""",
            (plan_id,),
        )

    def plan_index(self) -> Path:
        return self._query("organization_plans.csv", "SELECT * FROM organization_plans ORDER BY id")

    def duplicate_cleanup_candidates(self, plan_id: int) -> Path:
        return self._query(
            f"duplicate_cleanup_candidates_{plan_id}.csv",
            """SELECT source, canonical_source, canonical_destination, size, sha256,
            'exact size and SHA256; no deletion performed' AS reason,
            'YES' AS safe_to_review FROM plans
            WHERE plan_id=? AND operation='EXACT_DUPLICATE' ORDER BY source""",
            (plan_id,),
        )

    def duplicate_classification_conflicts(self, plan_id: int) -> Path:
        return self._query(
            f"duplicate_classification_conflicts_{plan_id}.csv",
            """SELECT sha256, size, source, category, subcategory, confidence, reason,
            destination AS proposed_destination, canonical_source AS selected_canonical,
            'UNRESOLVED_NO_MOVE' AS resolution FROM plans
            WHERE plan_id=? AND operation='CANONICAL_CLASSIFICATION_CONFLICT'
            ORDER BY sha256, size, source""",
            (plan_id,),
        )

    def duplicate_cleanup_plan(self, plan_id: int) -> Path:
        return self._query(
            f"duplicate_cleanup_plan_{plan_id}.csv",
            """SELECT group_id, sha256, size, canonical_source, duplicate_source,
            action, reason, classification, subcategory, confidence, verified,
            CASE WHEN action='DELETE_EXACT_DUPLICATE' THEN size ELSE 0 END
                AS potential_savings,
            initial_status, status AS final_status, processed_at, error
            FROM duplicate_cleanup_items WHERE cleanup_plan_id=?
            ORDER BY group_id, CASE WHEN action='KEEP_CANONICAL' THEN 0 ELSE 1 END,
            duplicate_source""",
            (plan_id,),
        )

    def consolidation_plan(self, plan_id: int) -> Path:
        return self._query(
            f"consolidation_plan_{plan_id}.csv",
            """SELECT source, action, destination, canonical_source, size, sha256,
            classification, subcategory, confidence, reason, verified,
            initial_status, status AS final_status, processed_at, error
            FROM consolidation_items WHERE consolidation_plan_id=?
            ORDER BY CASE WHEN action='REMOVE_EMPTY_DIRECTORY' THEN 1 ELSE 0 END,
            source""",
            (plan_id,),
        )

    def errors(self) -> Path:
        return self._query(
            "errors.csv",
            """SELECT 'SCAN' AS error_type, source_path, destination_path, status,
            processed_at, error FROM files WHERE error IS NOT NULL
            UNION ALL
            SELECT 'EXECUTION' AS error_type, source_path, destination_path, status,
            processed_at, error FROM operations WHERE error IS NOT NULL
            ORDER BY processed_at, source_path""",
        )

    def ignored(self) -> Path:
        return self._query("ignored.csv", "SELECT * FROM ignored ORDER BY path")

    def _query(self, filename: str, query: str, parameters: tuple = ()) -> Path:
        return self._write(filename, self.database.rows(query, parameters))

    def _write(self, filename: str, rows: Iterable) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self.directory / filename
        iterator = iter(rows)
        first = next(iterator, None)
        with destination.open("w", encoding="utf-8", newline="") as handle:
            if first is None:
                return destination
            writer = csv.DictWriter(handle, fieldnames=first.keys())
            writer.writeheader()
            writer.writerow(dict(first))
            writer.writerows(dict(row) for row in iterator)
        return destination
