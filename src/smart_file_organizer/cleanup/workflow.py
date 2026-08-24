from __future__ import annotations

import hashlib
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..config import Settings
from ..database import Database
from ..duplicates import DuplicateFinder, sha256_file
from ..organizer import Planner

BUNDLE_FILE_TYPES = {
    "PRESERVED_BUNDLE_ASSET",
    "WEB_ARCHIVE_ASSET",
    "PROTECTED_BUNDLE_ASSET",
}


@dataclass(slots=True)
class CleanupItem:
    group_id: str
    sha256: str
    size: int
    canonical_source: Path
    duplicate_source: Path | None
    action: str
    reason: str
    classification: str
    subcategory: str
    confidence: float
    verified: bool


@dataclass(slots=True)
class CleanupPlanSummary:
    id: int
    run_id: int
    groups: int
    canonicals: int
    eligible: int
    manual_review: int
    bundle_protected: int
    potential_savings: int


@dataclass(slots=True)
class CleanupExecutionSummary:
    groups: int = 0
    canonicals: int = 0
    eligible: int = 0
    manual_review: int = 0
    bundle_protected: int = 0
    potential_savings: int = 0
    deleted: int = 0
    skipped: int = 0
    already_deleted: int = 0
    errors: int = 0


class CleanupPlanner:
    def __init__(self, settings: Settings, database: Database, run_id: int):
        if settings.destination is None:
            raise ValueError("Duplicate cleanup requires a configured destination")
        run = database.scan_run(run_id)
        if run is None:
            raise ValueError(f"Scan run does not exist: {run_id}")
        if run["status"] != "COMPLETED":
            raise ValueError(f"Scan run {run_id} is {run['status']}; expected COMPLETED")
        self.settings = settings
        self.database = database
        self.run_id = run_id
        self.destination = settings.destination.resolve(strict=False)
        self.ranking = Planner(
            database,
            self.destination,
            run_id=run_id,
            internal_reorganize=True,
        )

    def build(self) -> CleanupPlanSummary:
        plan_id = self.database.create_duplicate_cleanup_plan(
            self.run_id, self.destination
        )
        try:
            items = self._items()
            self.database.insert_duplicate_cleanup_items(plan_id, items)
        except BaseException:
            self.database.update_duplicate_cleanup_plan_status(plan_id, "FAILED")
            raise
        row = self.database.duplicate_cleanup_plan(plan_id)
        assert row is not None
        return CleanupPlanSummary(
            plan_id,
            self.run_id,
            row["group_count"],
            row["canonical_count"],
            row["eligible_count"],
            row["manual_review_count"],
            row["bundle_protected_count"],
            row["potential_savings"],
        )

    def _items(self) -> list[CleanupItem]:
        items: list[CleanupItem] = []
        finder = DuplicateFinder(self.settings, self.database, run_id=self.run_id)
        for group in finder.groups():
            verified = []
            invalid = []
            for row in group:
                path = Path(row["source_path"])
                check = self._verify_current(path, row["size"], row["sha256"])
                if check == "verified":
                    verified.append(row)
                elif check != "missing":
                    invalid.append((row, check))
            if not verified or (len(verified) == 1 and not invalid):
                continue
            canonical = min(verified, key=self.ranking._canonical_row_key)
            group_id = f"{canonical['size']}:{canonical['sha256']}"
            canonical_path = Path(canonical["source_path"])
            items.append(
                self._item(
                    group_id,
                    canonical,
                    canonical_path,
                    None,
                    "KEEP_CANONICAL",
                    "deterministic canonical; physically verified",
                    True,
                )
            )
            has_bundle = any(self._is_bundle(row) for row in verified) or any(
                self._is_bundle(row) for row, _ in invalid
            )
            classification_conflict = self.ranking._classification_conflict(verified)
            canonical_is_review = self._is_review(canonical)
            for row in verified:
                if row["id"] == canonical["id"]:
                    continue
                if has_bundle:
                    action = "SKIP_BUNDLE_ASSET"
                    reason = "exact duplicate group intersects a preserved bundle"
                elif classification_conflict is not None:
                    action = "MANUAL_REVIEW"
                    reason = "incompatible strong classifications"
                elif canonical_is_review:
                    action = "MANUAL_REVIEW"
                    reason = "selected canonical remains in a review destination"
                else:
                    action = "DELETE_EXACT_DUPLICATE"
                    reason = "current regular files verified by size and full SHA256"
                items.append(
                    self._item(
                        group_id,
                        row,
                        canonical_path,
                        Path(row["source_path"]),
                        action,
                        reason,
                        True,
                    )
                )
            for row, reason in invalid:
                items.append(
                    self._item(
                        group_id,
                        row,
                        canonical_path,
                        Path(row["source_path"]),
                        "MANUAL_REVIEW",
                        reason,
                        False,
                    )
                )
        return items

    @staticmethod
    def _verify_current(path: Path, expected_size: int, expected_hash: str) -> str:
        try:
            if path.is_symlink():
                return "symlink is never eligible"
            metadata = path.stat(follow_symlinks=False)
            if not stat.S_ISREG(metadata.st_mode):
                return "path is not a regular file"
            if metadata.st_size != expected_size:
                return "current size differs from inventory"
            if sha256_file(path) != expected_hash:
                return "current SHA256 differs from inventory"
        except FileNotFoundError:
            return "missing"
        except OSError as exc:
            return f"verification error: {exc}"
        return "verified"

    @staticmethod
    def _is_bundle(row) -> bool:
        path = Path(row["source_path"])
        if row["file_type"] in BUNDLE_FILE_TYPES:
            return True
        if path.suffix.casefold() in {".html", ".htm"}:
            return path.with_name(f"{path.stem}_files").is_dir()
        return False

    @staticmethod
    def _is_review(row) -> bool:
        return row["category"] == "00_PARA_REVISAR" or str(row["subcategory"]).startswith(
            "99_PARA_REVISAR"
        )

    @staticmethod
    def _item(
        group_id: str,
        row,
        canonical: Path,
        duplicate: Path | None,
        action: str,
        reason: str,
        verified: bool,
    ) -> CleanupItem:
        return CleanupItem(
            group_id,
            row["sha256"],
            row["size"],
            canonical,
            duplicate,
            action,
            reason,
            row["category"],
            row["subcategory"],
            row["classification_confidence"],
            verified,
        )


class CleanupExecutor:
    def __init__(self, database: Database, plan_id: int):
        self.database = database
        self.plan_id = plan_id
        self.plan = database.duplicate_cleanup_plan(plan_id)
        if self.plan is None:
            raise ValueError(f"Duplicate cleanup plan does not exist: {plan_id}")
        if self.plan["status"] not in {
            "PLANNED",
            "COMPLETED",
            "COMPLETED_WITH_SKIPS",
            "COMPLETED_WITH_ERRORS",
        }:
            raise ValueError(
                f"Duplicate cleanup plan {plan_id} is {self.plan['status']}; not executable"
            )

    def execute(self, dry_run: bool = True) -> CleanupExecutionSummary:
        summary = CleanupExecutionSummary(
            groups=self.plan["group_count"],
            canonicals=self.plan["canonical_count"],
            eligible=self.plan["eligible_count"],
            manual_review=self.plan["manual_review_count"],
            bundle_protected=self.plan["bundle_protected_count"],
            potential_savings=self.plan["potential_savings"],
        )
        if dry_run:
            return summary
        for row in self.database.rows(
            "SELECT * FROM duplicate_cleanup_items WHERE cleanup_plan_id=? ORDER BY id",
            (self.plan_id,),
        ):
            if row["action"] != "DELETE_EXACT_DUPLICATE":
                self.database.update_duplicate_cleanup_item(row["id"], row["action"])
                continue
            if row["status"] == "DELETE_SUCCESS":
                summary.already_deleted += 1
                continue
            status, error = self._delete_verified(row)
            self.database.update_duplicate_cleanup_item(row["id"], status, error)
            if status == "DELETE_SUCCESS":
                summary.deleted += 1
            elif status == "DELETE_ERROR":
                summary.errors += 1
            else:
                summary.skipped += 1
        plan_status = (
            "COMPLETED_WITH_ERRORS"
            if summary.errors
            else "COMPLETED_WITH_SKIPS"
            if summary.skipped
            else "COMPLETED"
        )
        self.database.update_duplicate_cleanup_plan_status(self.plan_id, plan_status)
        return summary

    @staticmethod
    def _delete_verified(row) -> tuple[str, str | None]:
        canonical = Path(row["canonical_source"])
        duplicate = Path(row["duplicate_source"])
        if canonical == duplicate:
            return "DELETE_SKIPPED_CHANGED", "canonical and duplicate paths are equal"
        try:
            canonical_handle = CleanupExecutor._open_regular(canonical)
        except FileNotFoundError as exc:
            return "DELETE_SKIPPED_CANONICAL_MISSING", str(exc)
        except OSError as exc:
            return "DELETE_SKIPPED_HASH_MISMATCH", str(exc)
        with canonical_handle:
            try:
                duplicate_handle = CleanupExecutor._open_regular(duplicate)
            except FileNotFoundError as exc:
                return "DELETE_SKIPPED_CHANGED", str(exc)
            except OSError as exc:
                return "DELETE_SKIPPED_CHANGED", str(exc)
            with duplicate_handle:
                expected_size = row["size"]
                expected_hash = row["sha256"]
                canonical_stat = os.fstat(canonical_handle.fileno())
                duplicate_stat = os.fstat(duplicate_handle.fileno())
                if canonical_stat.st_size != expected_size:
                    return "DELETE_SKIPPED_HASH_MISMATCH", "canonical size changed"
                if duplicate_stat.st_size != expected_size:
                    return "DELETE_SKIPPED_CHANGED", "duplicate size changed"
                canonical_hash = CleanupExecutor._sha256_handle(canonical_handle)
                duplicate_hash = CleanupExecutor._sha256_handle(duplicate_handle)
                if canonical_hash != expected_hash or duplicate_hash != expected_hash:
                    return "DELETE_SKIPPED_HASH_MISMATCH", "full SHA256 verification failed"
                if not CleanupExecutor._same_open_file(canonical, canonical_stat):
                    return "DELETE_SKIPPED_HASH_MISMATCH", "canonical path changed during check"
                if not CleanupExecutor._same_open_file(duplicate, duplicate_stat):
                    return "DELETE_SKIPPED_CHANGED", "duplicate path changed during check"
                try:
                    duplicate.unlink()
                except OSError as exc:
                    return "DELETE_ERROR", str(exc)
                if CleanupExecutor._same_open_file(canonical, canonical_stat):
                    return "DELETE_SUCCESS", None
                try:
                    CleanupExecutor._restore_duplicate(duplicate, duplicate_handle, expected_hash)
                except OSError as exc:
                    return "DELETE_ERROR", f"canonical disappeared; restore failed: {exc}"
                return "DELETE_ERROR", "canonical disappeared; duplicate restored"

    @staticmethod
    def _open_regular(path: Path) -> BinaryIO:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        handle = os.fdopen(descriptor, "rb")
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            handle.close()
            raise OSError(f"Not a regular file: {path}")
        return handle

    @staticmethod
    def _sha256_handle(handle: BinaryIO) -> str:
        handle.seek(0)
        digest = hashlib.sha256()
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _same_open_file(path: Path, opened: os.stat_result) -> bool:
        try:
            current = path.stat(follow_symlinks=False)
        except OSError:
            return False
        return stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == (
            opened.st_dev,
            opened.st_ino,
        )

    @staticmethod
    def _restore_duplicate(path: Path, source: BinaryIO, expected_hash: str) -> None:
        source.seek(0)
        with path.open("xb") as restored:
            shutil.copyfileobj(source, restored, length=8 * 1024 * 1024)
            restored.flush()
            os.fsync(restored.fileno())
        if sha256_file(path) != expected_hash:
            raise OSError("restored duplicate SHA256 mismatch")
