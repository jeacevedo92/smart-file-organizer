from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from ..cleanup.workflow import BUNDLE_FILE_TYPES, CleanupExecutor
from ..config import Settings
from ..database import Database
from ..duplicates import sha256_file
from ..organizer import Executor, Planner
from ..organizer.planner import is_within, unique_destination

PERSONAL_ROOT = "01_DOCUMENTOS_PERSONALES"
CANONICAL_PERSONAL_DIRECTORIES = {
    "01_IDENTIFICACION",
    "02_ESTUDIOS_Y_TITULOS",
    "03_LABORALES",
    "04_PROFESIONALES",
    "05_HOJA_DE_VIDA",
    "06_SERVICIOS_Y_RESIDENCIA",
    "07_SEGUROS_Y_POLIZAS",
    "08_TRAMITES",
    "09_SEGURIDAD_DIGITAL",
    "99_PARA_REVISAR",
}


@dataclass(slots=True)
class ConsolidationItem:
    source: Path
    action: str
    destination: Path | None = None
    canonical_source: Path | None = None
    size: int = 0
    sha256: str | None = None
    classification: str = ""
    subcategory: str = ""
    confidence: float = 0.0
    reason: str = ""
    verified: bool = False


@dataclass(slots=True)
class ConsolidationPlanSummary:
    id: int
    run_id: int
    legacy_files: int
    safe_deletes: int
    moves: int
    manual_review: int
    bundle_protected: int
    removable_directories: int
    potential_savings: int


@dataclass(slots=True)
class ConsolidationExecutionSummary:
    legacy_files: int = 0
    safe_deletes: int = 0
    moves: int = 0
    manual_review: int = 0
    bundle_protected: int = 0
    removable_directories: int = 0
    potential_savings: int = 0
    deleted: int = 0
    moved: int = 0
    directories_removed: int = 0
    already_done: int = 0
    skipped: int = 0
    errors: int = 0


class ConsolidationPlanner:
    def __init__(self, settings: Settings, database: Database, run_id: int):
        if settings.destination is None:
            raise ValueError("Consolidation requires a configured destination")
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
        self.personal_roots = self._personal_roots()
        self.protected_bundle_roots, self.protected_bundle_files = (
            self._discover_protected_bundles()
        )

    def build(self) -> ConsolidationPlanSummary:
        plan_id = self.database.create_consolidation_plan(self.run_id, self.destination)
        try:
            items = self._items()
            self.database.insert_consolidation_items(plan_id, items)
        except BaseException:
            self.database.update_consolidation_plan_status(plan_id, "FAILED")
            raise
        row = self.database.consolidation_plan(plan_id)
        assert row is not None
        return ConsolidationPlanSummary(
            plan_id,
            self.run_id,
            row["legacy_files_inspected"],
            row["safe_delete_count"],
            row["move_count"],
            row["manual_review_count"],
            row["bundle_protected_count"],
            row["removable_directory_count"],
            row["potential_savings"],
        )

    def _personal_roots(self) -> list[Path]:
        roots: set[Path] = set()
        for source in self.database.scan_run_sources(self.run_id):
            candidates = (source, *source.parents)
            root = next((path for path in candidates if path.name == PERSONAL_ROOT), None)
            if root is not None and is_within(root, self.destination):
                roots.add(root)
        if not roots:
            raise ValueError(
                "Consolidation requires a scan rooted inside 01_DOCUMENTOS_PERSONALES"
            )
        return sorted(roots)

    def _items(self) -> list[ConsolidationItem]:
        rows = list(
            self.database.rows(
                """SELECT f.* FROM files f JOIN scan_run_files srf ON srf.file_id=f.id
                WHERE srf.run_id=? AND f.status != 'SCAN_ERROR' ORDER BY f.source_path""",
                (self.run_id,),
            )
        )
        canonical_rows = [row for row in rows if self._is_canonical_file(Path(row["source_path"]))]
        legacy_rows = [row for row in rows if self._is_legacy_file(Path(row["source_path"]))]
        canonical_index = self._verified_index(canonical_rows)
        items: list[ConsolidationItem] = []
        kept: set[Path] = set()
        scheduled_removal: set[Path] = set()
        reserved: set[Path] = set()
        for row in legacy_rows:
            source = Path(row["source_path"])
            verification = self._verify_source(source)
            if verification[0] is None:
                if verification[1] == "historical source path is missing":
                    continue
                items.append(self._row_item(row, source, "MANUAL_REVIEW", reason=verification[1]))
                continue
            size, digest = verification[0]
            if self._is_bundle(row, source):
                items.append(
                    self._row_item(
                        row,
                        source,
                        "SKIP_BUNDLE",
                        size=size,
                        digest=digest,
                        reason="legacy bundle asset protected as a logical unit",
                        verified=True,
                    )
                )
                continue
            survivors = canonical_index.get((size, digest), [])
            if survivors:
                survivor = min(survivors, key=self.ranking._canonical_row_key)
                canonical = Path(survivor["source_path"])
                if canonical not in kept:
                    items.append(
                        self._row_item(
                            survivor,
                            canonical,
                            "KEEP",
                            canonical=canonical,
                            size=size,
                            digest=digest,
                            reason="verified survivor inside canonical structure",
                            verified=True,
                        )
                    )
                    kept.add(canonical)
                items.append(
                    self._row_item(
                        row,
                        source,
                        "SAFE_DELETE_DUPLICATE",
                        canonical=canonical,
                        size=size,
                        digest=digest,
                        reason="verified exact duplicate of canonical survivor",
                        verified=True,
                    )
                )
                scheduled_removal.add(source)
                continue
            expected = self.ranking._expected_destination(row)
            destination, operation = unique_destination(expected, reserved, digest)
            if operation == "DUPLICATE":
                items.append(
                    self._row_item(
                        row,
                        source,
                        "SAFE_DELETE_DUPLICATE",
                        canonical=destination,
                        size=size,
                        digest=digest,
                        reason="verified exact duplicate already exists at canonical destination",
                        verified=True,
                    )
                )
                scheduled_removal.add(source)
            elif row["category"] == "00_PARA_REVISAR":
                items.append(
                    self._row_item(
                        row,
                        source,
                        "MANUAL_REVIEW",
                        destination=destination,
                        size=size,
                        digest=digest,
                        reason="unique legacy file has global review classification",
                        verified=True,
                    )
                )
            else:
                items.append(
                    self._row_item(
                        row,
                        source,
                        "MOVE_TO_CANONICAL",
                        destination=destination,
                        size=size,
                        digest=digest,
                        reason="unique legacy file; move to classified canonical destination",
                        verified=True,
                    )
                )
                scheduled_removal.add(source)
        items.extend(self._directory_items(items, scheduled_removal))
        return items

    def _verified_index(self, rows: list) -> dict[tuple[int, str], list]:
        index: dict[tuple[int, str], list] = {}
        for row in rows:
            path = Path(row["source_path"])
            verification = self._verify_source(path)
            if verification[0] is None:
                continue
            index.setdefault(verification[0], []).append(row)
        return index

    def _verify_source(self, path: Path) -> tuple[tuple[int, str] | None, str]:
        try:
            if path.is_symlink():
                return None, "symlink protected"
            metadata = path.stat(follow_symlinks=False)
            if not stat.S_ISREG(metadata.st_mode):
                return None, "source is not a regular file"
            return (metadata.st_size, sha256_file(path)), "verified"
        except FileNotFoundError:
            return None, "historical source path is missing"
        except OSError as exc:
            return None, f"verification error: {exc}"

    def _directory_items(
        self, file_items: list[ConsolidationItem], scheduled_removal: set[Path]
    ) -> list[ConsolidationItem]:
        actions = {item.source: item.action for item in file_items}
        removable: set[Path] = set()
        for root in self.personal_roots:
            legacy_directories = self._legacy_directories(root)
            for directory in sorted(legacy_directories, key=lambda path: len(path.parts), reverse=True):
                if self._inside_protected_bundle(directory):
                    continue
                try:
                    entries = list(directory.iterdir())
                except OSError:
                    continue
                can_remove = True
                for entry in entries:
                    if entry.is_symlink():
                        can_remove = False
                        break
                    if entry.is_dir():
                        if entry not in removable:
                            can_remove = False
                            break
                        continue
                    action = actions.get(entry)
                    if entry not in scheduled_removal or action not in {
                        "MOVE_TO_CANONICAL",
                        "SAFE_DELETE_DUPLICATE",
                    }:
                        can_remove = False
                        break
                if can_remove:
                    removable.add(directory)
        return [
            ConsolidationItem(
                source=directory,
                action="REMOVE_EMPTY_DIRECTORY",
                reason="empty now or after planned file actions",
                verified=True,
            )
            for directory in sorted(removable, key=lambda path: len(path.parts), reverse=True)
        ]

    @staticmethod
    def _legacy_directories(root: Path) -> set[Path]:
        directories: set[Path] = set()
        try:
            children = list(root.iterdir())
        except OSError:
            return directories
        for child in children:
            if (
                not child.is_dir()
                or child.is_symlink()
                or child.name in CANONICAL_PERSONAL_DIRECTORIES
            ):
                continue
            for current, nested, _ in os.walk(child, topdown=True, followlinks=False):
                current_path = Path(current)
                directories.add(current_path)
                nested[:] = [
                    name for name in nested if not (current_path / name).is_symlink()
                ]
        return directories

    def _is_canonical_file(self, path: Path) -> bool:
        root = next((root for root in self.personal_roots if is_within(path, root)), None)
        if root is None:
            return False
        try:
            relative = path.relative_to(root)
        except ValueError:
            return False
        return len(relative.parts) > 1 and relative.parts[0] in CANONICAL_PERSONAL_DIRECTORIES

    def _is_legacy_file(self, path: Path) -> bool:
        root = next((root for root in self.personal_roots if is_within(path, root)), None)
        if root is None:
            return False
        try:
            relative = path.relative_to(root)
        except ValueError:
            return False
        return bool(relative.parts) and relative.parts[0] not in CANONICAL_PERSONAL_DIRECTORIES

    def _is_bundle(self, row, path: Path) -> bool:
        if path in self.protected_bundle_files or self._inside_protected_bundle(path):
            return True
        return row["file_type"] in BUNDLE_FILE_TYPES

    def _inside_protected_bundle(self, path: Path) -> bool:
        return any(path == root or is_within(path, root) for root in self.protected_bundle_roots)

    def _discover_protected_bundles(self) -> tuple[set[Path], set[Path]]:
        directory_candidates: set[Path] = set()
        protected_files: set[Path] = set()
        for personal_root in self.personal_roots:
            for current, directories, filenames in os.walk(
                personal_root, topdown=True, followlinks=False
            ):
                current_path = Path(current)
                directories[:] = [
                    name for name in directories if not (current_path / name).is_symlink()
                ]
                if current_path.name.casefold() == "hdv":
                    try:
                        descendants = [
                            candidate
                            for candidate in current_path.rglob("*")
                            if candidate.is_file() and not candidate.is_symlink()
                        ]
                    except OSError:
                        descendants = []
                    has_tex = any(path.suffix.casefold() == ".tex" for path in descendants)
                    has_support = any(
                        path.suffix.casefold() in {".cls", ".sty"} for path in descendants
                    )
                    if has_tex and has_support:
                        directory_candidates.add(current_path)
                for filename in filenames:
                    html = current_path / filename
                    if html.is_symlink() or html.suffix.casefold() not in {".html", ".htm"}:
                        continue
                    assets = html.with_name(f"{html.stem}_files")
                    if assets.is_dir() and not assets.is_symlink():
                        protected_files.add(html)
                        directory_candidates.add(assets)
        bundle_roots: set[Path] = set()
        for candidate in sorted(directory_candidates, key=lambda path: len(path.parts)):
            if not any(is_within(candidate, existing) for existing in bundle_roots):
                bundle_roots.add(candidate)
        return bundle_roots, protected_files

    @staticmethod
    def _row_item(
        row,
        source: Path,
        action: str,
        *,
        destination: Path | None = None,
        canonical: Path | None = None,
        size: int = 0,
        digest: str | None = None,
        reason: str,
        verified: bool = False,
    ) -> ConsolidationItem:
        return ConsolidationItem(
            source,
            action,
            destination,
            canonical,
            size,
            digest,
            row["category"],
            row["subcategory"],
            row["classification_confidence"],
            reason,
            verified,
        )


class ConsolidationExecutor:
    def __init__(self, database: Database, plan_id: int):
        self.database = database
        self.plan_id = plan_id
        self.plan = database.consolidation_plan(plan_id)
        if self.plan is None:
            raise ValueError(f"Consolidation plan does not exist: {plan_id}")
        if self.plan["status"] not in {
            "PLANNED",
            "COMPLETED",
            "COMPLETED_WITH_SKIPS",
            "COMPLETED_WITH_ERRORS",
        }:
            raise ValueError(f"Consolidation plan {plan_id} is not executable")

    def execute(self, dry_run: bool = True) -> ConsolidationExecutionSummary:
        summary = ConsolidationExecutionSummary(
            legacy_files=self.plan["legacy_files_inspected"],
            safe_deletes=self.plan["safe_delete_count"],
            moves=self.plan["move_count"],
            manual_review=self.plan["manual_review_count"],
            bundle_protected=self.plan["bundle_protected_count"],
            removable_directories=self.plan["removable_directory_count"],
            potential_savings=self.plan["potential_savings"],
        )
        if dry_run:
            return summary
        rows = list(
            self.database.rows(
                """SELECT * FROM consolidation_items WHERE consolidation_plan_id=?
                ORDER BY CASE WHEN action='REMOVE_EMPTY_DIRECTORY' THEN 1 ELSE 0 END,
                LENGTH(source) DESC, id""",
                (self.plan_id,),
            )
        )
        for row in rows:
            status, error = self._execute_item(row)
            self.database.update_consolidation_item(row["id"], status, error)
            if status == "DELETE_SUCCESS":
                summary.deleted += 1
            elif status == "MOVE_SUCCESS":
                summary.moved += 1
            elif status == "DIRECTORY_REMOVED":
                summary.directories_removed += 1
            elif status in {"ALREADY_DELETED", "ALREADY_MOVED", "DIRECTORY_ALREADY_MISSING"}:
                summary.already_done += 1
            elif status == "SKIPPED_CHANGED":
                summary.skipped += 1
            elif status == "ERROR":
                summary.errors += 1
        plan_status = (
            "COMPLETED_WITH_ERRORS"
            if summary.errors
            else "COMPLETED_WITH_SKIPS"
            if summary.skipped
            else "COMPLETED"
        )
        self.database.update_consolidation_plan_status(self.plan_id, plan_status)
        return summary

    def _execute_item(self, row) -> tuple[str, str | None]:
        action = row["action"]
        if action in {"KEEP", "MANUAL_REVIEW", "SKIP_BUNDLE"}:
            return action, None
        if action == "SAFE_DELETE_DUPLICATE":
            return self._delete(row)
        if action == "MOVE_TO_CANONICAL":
            return self._move(row)
        if action == "REMOVE_EMPTY_DIRECTORY":
            return self._remove_directory(Path(row["source"]))
        return "ERROR", f"Unsupported consolidation action: {action}"

    @staticmethod
    def _delete(row) -> tuple[str, str | None]:
        source = Path(row["source"])
        canonical = Path(row["canonical_source"])
        if not source.exists() and not source.is_symlink():
            if ConsolidationExecutor._matches(canonical, row["size"], row["sha256"]):
                return "ALREADY_DELETED", None
            return "SKIPPED_CHANGED", "source missing and canonical is not verified"
        cleanup_row = {
            "canonical_source": str(canonical),
            "duplicate_source": str(source),
            "size": row["size"],
            "sha256": row["sha256"],
        }
        status, error = CleanupExecutor._delete_verified(cleanup_row)
        if status in {"DELETE_SUCCESS", "DELETE_ERROR"}:
            return status if status == "DELETE_SUCCESS" else "ERROR", error
        return "SKIPPED_CHANGED", error

    @staticmethod
    def _move(row) -> tuple[str, str | None]:
        source = Path(row["source"])
        destination = Path(row["destination"])
        expected_size = row["size"]
        expected_hash = row["sha256"]
        if not source.exists() and not source.is_symlink():
            if ConsolidationExecutor._matches(destination, expected_size, expected_hash):
                return "ALREADY_MOVED", None
            return "SKIPPED_CHANGED", "source missing and destination is not verified"
        if not ConsolidationExecutor._matches(source, expected_size, expected_hash):
            return "SKIPPED_CHANGED", "source changed after consolidation plan"
        if destination.exists() or destination.is_symlink():
            if not ConsolidationExecutor._matches(destination, expected_size, expected_hash):
                return "SKIPPED_CHANGED", "destination collision changed after plan"
            cleanup_row = {
                "canonical_source": str(destination),
                "duplicate_source": str(source),
                "size": expected_size,
                "sha256": expected_hash,
            }
            status, error = CleanupExecutor._delete_verified(cleanup_row)
            return ("MOVE_SUCCESS", None) if status == "DELETE_SUCCESS" else (
                "ERROR" if status == "DELETE_ERROR" else "SKIPPED_CHANGED",
                error,
            )
        try:
            if not Executor._same_filesystem(source, destination):
                return "SKIPPED_CHANGED", "source and destination filesystems differ"
            Executor._safe_move(source, destination, expected_hash)
        except OSError as exc:
            return "ERROR", str(exc)
        return "MOVE_SUCCESS", None

    @staticmethod
    def _remove_directory(directory: Path) -> tuple[str, str | None]:
        try:
            if directory.is_symlink():
                return "SKIPPED_CHANGED", "directory became a symlink"
            with os.scandir(directory) as entries:
                if next(entries, None) is not None:
                    return "SKIPPED_CHANGED", "directory is not empty"
            directory.rmdir()
        except FileNotFoundError:
            return "DIRECTORY_ALREADY_MISSING", None
        except OSError as exc:
            return "ERROR", str(exc)
        return "DIRECTORY_REMOVED", None

    @staticmethod
    def _matches(path: Path, expected_size: int, expected_hash: str) -> bool:
        try:
            if path.is_symlink():
                return False
            metadata = path.stat(follow_symlinks=False)
            return (
                stat.S_ISREG(metadata.st_mode)
                and metadata.st_size == expected_size
                and sha256_file(path) == expected_hash
            )
        except OSError:
            return False
