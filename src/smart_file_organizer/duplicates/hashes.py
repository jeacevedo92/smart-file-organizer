from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..config import Settings
from ..database import Database


def sha256_file(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        _update_digest(handle, digest, chunk_size)
    return digest.hexdigest()


def _update_digest(handle: BinaryIO, digest: hashlib._Hash, chunk_size: int) -> None:
    while chunk := handle.read(chunk_size):
        digest.update(chunk)


@dataclass(slots=True)
class DuplicateSummary:
    groups: int = 0
    files: int = 0
    total_size: int = 0
    potential_savings: int = 0
    hash_errors: int = 0


class DuplicateFinder:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        run_id: int | None = None,
        source: Path | None = None,
        against_inventory: bool = False,
    ):
        if run_id is not None and source is not None:
            raise ValueError("Duplicate scope must use either run_id or source, not both")
        self.settings = settings
        self.database = database
        self.run_id = run_id
        self.source = source.expanduser().resolve(strict=False) if source else None
        self.against_inventory = against_inventory
        if run_id is not None and database.scan_run(run_id) is None:
            raise ValueError(f"Scan run does not exist: {run_id}")

    def _scope(self, alias: str = "f") -> tuple[str, tuple]:
        bundle_guard = f"{alias}.file_type != 'PROTECTED_BUNDLE_ASSET'"
        if self.run_id is not None:
            run_scope = f"{bundle_guard} AND "
            run_scope += f"{alias}.id IN (SELECT file_id FROM scan_run_files WHERE run_id=?)"
            return run_scope, (self.run_id,)
        if self.source is not None:
            value = str(self.source)
            escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            separator = os.sep.replace("\\", "\\\\")
            source_scope = f"{bundle_guard} AND ({alias}.source_path=? OR "
            source_scope += f"{alias}.source_path LIKE ? ESCAPE '\\')"
            return source_scope, (value, f"{escaped}{separator}%")
        return (bundle_guard, ())

    def calculate_candidate_hashes(self) -> int:
        errors = 0
        scope, parameters = self._scope("f")
        scoped = f"SELECT f.* FROM files f WHERE f.status != 'SCAN_ERROR' AND {scope}"
        if self.against_inventory:
            query = f"""WITH scoped AS ({scoped})
            SELECT f.source_path, f.size FROM files f WHERE f.status != 'SCAN_ERROR'
            AND f.file_type != 'PROTECTED_BUNDLE_ASSET'
            AND f.size IN (SELECT size FROM scoped) AND f.sha256 IS NULL"""
        else:
            query = f"""WITH scoped AS ({scoped})
            SELECT source_path, size FROM scoped
            WHERE size IN (SELECT size FROM scoped GROUP BY size HAVING COUNT(*) > 1)
            AND sha256 IS NULL"""
        candidates = self.database.rows(query, parameters)
        limit = self.settings.exclude.max_hash_size_mb * 1024 * 1024
        chunk_size = self.settings.hash_chunk_size_mb * 1024 * 1024
        for row in candidates:
            if row["size"] > limit and not self.settings.exclude.calculate_hash_larger_than_mb:
                continue
            try:
                digest = sha256_file(Path(row["source_path"]), chunk_size)
            except OSError as exc:
                errors += 1
                self.database.update_hash(row["source_path"], None, str(exc))
            else:
                self.database.update_hash(row["source_path"], digest)
        return errors

    def groups(self) -> Iterator[list]:
        scope, parameters = self._scope("f")
        if self.against_inventory:
            scoped = f"SELECT f.* FROM files f WHERE {scope}"
            group_keys = self.database.rows(
                f"""WITH scoped AS ({scoped}), scoped_hashes AS (
                SELECT DISTINCT size, sha256 FROM scoped WHERE sha256 IS NOT NULL)
                SELECT f.size, f.sha256 FROM files f JOIN scoped_hashes sh
                ON sh.size=f.size AND sh.sha256=f.sha256
                WHERE f.file_type != 'PROTECTED_BUNDLE_ASSET'
                GROUP BY f.size, f.sha256 HAVING COUNT(*) > 1 ORDER BY f.size DESC""",
                parameters,
            )
        else:
            group_keys = self.database.rows(
                f"""SELECT f.size, f.sha256 FROM files f
                WHERE f.sha256 IS NOT NULL AND {scope}
                GROUP BY f.size, f.sha256 HAVING COUNT(*) > 1 ORDER BY f.size DESC""",
                parameters,
            )
        for key in group_keys:
            if self.against_inventory:
                rows = self.database.rows(
                    """SELECT * FROM files WHERE size=? AND sha256=?
                    AND file_type != 'PROTECTED_BUNDLE_ASSET' ORDER BY source_path""",
                    (key["size"], key["sha256"]),
                )
            else:
                rows = self.database.rows(
                    f"""SELECT f.* FROM files f WHERE {scope}
                    AND f.size=? AND f.sha256=? ORDER BY f.source_path""",
                    (*parameters, key["size"], key["sha256"]),
                )
            yield list(rows)

    def rows(self) -> Iterator:
        for group in self.groups():
            yield from group

    def summarize(self) -> DuplicateSummary:
        summary = DuplicateSummary()
        for group in self.groups():
            size = group[0]["size"]
            summary.groups += 1
            summary.files += len(group)
            summary.total_size += size * len(group)
            summary.potential_savings += size * (len(group) - 1)
        return summary
