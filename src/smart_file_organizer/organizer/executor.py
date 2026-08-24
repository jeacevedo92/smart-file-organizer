from __future__ import annotations

import ctypes
import errno
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..database import Database
from ..duplicates import sha256_file
from .planner import unique_destination

ATOMIC_UNSUPPORTED_ERRNOS = {
    errno.ENOTSUP,
    getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
}
FSYNC_UNSUPPORTED_ERRNOS = ATOMIC_UNSUPPORTED_ERRNOS | {errno.EINVAL}
COPYSTAT_UNSUPPORTED_ERRNOS = FSYNC_UNSUPPORTED_ERRNOS | {errno.EPERM}
FALLBACK_MESSAGE = "Atomic publish unsupported; using verified safe-copy fallback."
MOVE_FALLBACK_MESSAGE = "Atomic move unsupported; using verified copy-delete fallback."
logger = logging.getLogger(__name__)


def atomic_move_noreplace(source: Path, destination: Path) -> str:
    """Atomically move without replacement, using a native rename where available."""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        renamex_np = getattr(libc, "renamex_np", None)
        if renamex_np is not None:
            renamex_np.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            renamex_np.restype = ctypes.c_int
            # RENAME_EXCL is macOS's atomic no-replace rename flag.
            if renamex_np(os.fsencode(source), os.fsencode(destination), 0x00000004) == 0:
                return "rename"
            error = ctypes.get_errno()
            if error != errno.ENOSYS:
                raise OSError(error, os.strerror(error), destination)
    # A hard link is also atomic and exclusive, and leaves source available until
    # destination verification completes.
    os.link(source, destination)
    return "link"


@dataclass(slots=True)
class ExecutionError:
    source: Path
    destination: Path
    reason: str


@dataclass(slots=True)
class ExecutionSummary:
    planned: int = 0
    would_copy: int = 0
    would_move: int = 0
    copied: int = 0
    moved: int = 0
    duplicates: int = 0
    already_organized: int = 0
    classification_conflicts: int = 0
    errors: int = 0
    error_details: list[ExecutionError] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


class Executor:
    def __init__(self, database: Database, plan_id: int):
        self.database = database
        self.plan_id = plan_id
        plan = database.organization_plan(plan_id)
        if plan is None:
            raise ValueError(f"Organization plan does not exist: {plan_id}")
        allowed_statuses = {"PLANNED", "COMPLETED_WITH_ERRORS"}
        self.plan_mode = plan["mode"]
        if plan["status"] not in allowed_statuses:
            expected = "PLANNED or COMPLETED_WITH_ERRORS"
            raise ValueError(
                f"Organization plan {plan_id} is {plan['status']}; expected {expected}"
            )

    def execute(self, dry_run: bool = True, mode: str = "copy") -> ExecutionSummary:
        if mode == "move" and self.plan_mode != "INTERNAL_REORGANIZATION":
            raise ValueError("Move mode requires an INTERNAL_REORGANIZATION plan")
        if not dry_run and self.plan_mode == "INTERNAL_REORGANIZATION" and mode != "move":
            raise ValueError("INTERNAL_REORGANIZATION plans must execute with --mode move")
        summary = ExecutionSummary()
        reserved: set[Path] = set()
        for row in self.database.rows(
            "SELECT * FROM plans WHERE plan_id=? "
            "AND status IN ('PLANNED', 'COPY_ERROR', 'MOVE_ERROR') "
            "ORDER BY id",
            (self.plan_id,),
        ):
            source = Path(row["source"])
            planned_destination = Path(row["destination"])
            destination = planned_destination
            summary.planned += 1
            if row["operation"] == "SKIP_BUNDLE":
                self.database.log_operation(
                    source,
                    destination,
                    "NONE",
                    "SKIP_BUNDLE",
                    dry_run,
                    plan_id=self.plan_id,
                )
                if not dry_run:
                    self.database.update_plan_item_status(row["id"], "SKIP_BUNDLE")
                continue
            if row["operation"] == "ALREADY_ORGANIZED":
                summary.already_organized += 1
                self.database.log_operation(
                    source,
                    destination,
                    "NONE",
                    "ALREADY_ORGANIZED",
                    dry_run,
                    plan_id=self.plan_id,
                )
                if not dry_run:
                    self.database.update_plan_item_status(row["id"], "ALREADY_ORGANIZED")
                continue
            if row["operation"] == "CANONICAL_CLASSIFICATION_CONFLICT":
                summary.classification_conflicts += 1
                self.database.log_operation(
                    source,
                    destination,
                    "NONE",
                    "CANONICAL_CLASSIFICATION_CONFLICT",
                    dry_run,
                    plan_id=self.plan_id,
                )
                if not dry_run:
                    self.database.update_plan_item_status(
                        row["id"], "CANONICAL_CLASSIFICATION_CONFLICT"
                    )
                continue
            if row["operation"] in {"DUPLICATE", "EXACT_DUPLICATE"}:
                summary.duplicates += 1
                status = "EXACT_DUPLICATE" if row["operation"] == "EXACT_DUPLICATE" else "DUPLICATE"
                self.database.log_operation(
                    source, destination, "NONE", status, dry_run, plan_id=self.plan_id
                )
                if not dry_run:
                    self.database.update_plan_item_status(row["id"], status)
                continue
            if dry_run:
                if row["operation"] == "MOVE":
                    summary.would_move += 1
                else:
                    summary.would_copy += 1
                self.database.log_operation(
                    source, destination, mode.upper(), "DRY_RUN", True, plan_id=self.plan_id
                )
                continue
            try:
                if mode == "move" and not self._same_filesystem(source, destination):
                    raise OSError("Move mode is restricted to the source filesystem")
                source_hash = row["sha256"] or sha256_file(source)
                while True:
                    destination, current_operation = unique_destination(
                        planned_destination, reserved, source_hash
                    )
                    if current_operation == "DUPLICATE":
                        summary.duplicates += 1
                        self.database.log_operation(
                            source,
                            destination,
                            "NONE",
                            "DUPLICATE",
                            False,
                            plan_id=self.plan_id,
                        )
                        self.database.update_plan_item_status(row["id"], "DUPLICATE")
                        break
                    try:
                        publication = (
                            self._safe_move(source, destination, source_hash)
                            if mode == "move"
                            else self._safe_copy(source, destination, source_hash)
                        )
                    except FileExistsError:
                        # The name was claimed after resolution. Re-resolve it against
                        # the live filesystem and compare content before choosing a suffix.
                        continue
                    if publication == "fallback":
                        summary.messages.append(
                            f"{MOVE_FALLBACK_MESSAGE if mode == 'move' else FALLBACK_MESSAGE}\n"
                            f"Source: {source}\nDestination: {destination}"
                        )
                    if mode == "move":
                        summary.moved += 1
                        status = "MOVE_OK"
                    else:
                        summary.copied += 1
                        status = "COPY_OK"
                    self.database.log_operation(
                        source, destination, mode.upper(), status, False, plan_id=self.plan_id
                    )
                    self.database.update_plan_item_status(row["id"], status)
                    break
            except OSError as exc:
                error_status = "MOVE_ERROR" if mode == "move" else "COPY_ERROR"
                summary.errors += 1
                summary.error_details.append(ExecutionError(source, destination, str(exc)))
                self.database.log_operation(
                    source,
                    destination,
                    mode.upper(),
                    error_status,
                    False,
                    str(exc),
                    self.plan_id,
                )
                self.database.update_plan_item_status(row["id"], error_status)
        if not dry_run:
            self.database.update_plan_status(
                self.plan_id, "COMPLETED" if summary.errors == 0 else "COMPLETED_WITH_ERRORS"
            )
        return summary

    @staticmethod
    def _safe_move(source: Path, destination: Path, expected_hash: str | None) -> str:
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite existing file: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        source_size = source.stat().st_size
        source_hash = expected_hash or sha256_file(source)
        try:
            atomic_method = atomic_move_noreplace(source, destination)
        except OSError as exc:
            if exc.errno not in ATOMIC_UNSUPPORTED_ERRNOS:
                raise
            Executor._safe_copy(source, destination, source_hash)
            try:
                if destination.stat().st_size != source_size:
                    raise OSError("Moved file size does not match source")
                if sha256_file(destination) != source_hash:
                    raise OSError("Moved file SHA256 does not match source")
            except BaseException:
                destination.unlink()
                raise
            source.unlink()
            return "fallback"
        try:
            if destination.stat().st_size != source_size:
                raise OSError("Moved file size does not match source")
            if sha256_file(destination) != source_hash:
                raise OSError("Moved file SHA256 does not match source")
        except BaseException:
            if atomic_method == "rename":
                atomic_move_noreplace(destination, source)
            else:
                destination.unlink()
            raise
        if atomic_method == "link":
            source.unlink()
        return "atomic"

    @staticmethod
    def _safe_copy(source: Path, destination: Path, expected_hash: str | None) -> str:
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite existing file: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".sfo-tmp", dir=destination.parent
        )
        temporary = Path(temporary_name)
        try:
            with source.open("rb") as src, os.fdopen(descriptor, "wb") as dst:
                shutil.copyfileobj(src, dst, length=8 * 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            source_size = source.stat().st_size
            if temporary.stat().st_size != source_size:
                raise OSError("Copied file size does not match source")
            source_hash = expected_hash or sha256_file(source)
            if sha256_file(temporary) != source_hash:
                raise OSError("Copied file SHA256 does not match source")
            Executor._copy_stat_where_supported(source, temporary)
            try:
                # Hard-link publication is atomic and exclusive: it cannot replace
                # a destination created after the earlier existence check.
                os.link(temporary, destination)
            except OSError as exc:
                if exc.errno not in ATOMIC_UNSUPPORTED_ERRNOS:
                    raise
                logger.warning(FALLBACK_MESSAGE)
                Executor._fallback_publish(temporary, destination, source_size, source_hash)
                temporary.unlink()
                return "fallback"
            temporary.unlink()
            return "atomic"
        finally:
            # Existing recovery policy safely removes unpublished staging files.
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _fallback_publish(
        temporary: Path, destination: Path, expected_size: int, expected_hash: str
    ) -> None:
        created_identity: tuple[int, int] | None = None
        try:
            # x+b maps to O_CREAT|O_EXCL: this execution can never overwrite a file.
            with destination.open("x+b") as final, temporary.open("rb") as staged:
                stat = os.fstat(final.fileno())
                created_identity = (stat.st_dev, stat.st_ino)
                shutil.copyfileobj(staged, final, length=8 * 1024 * 1024)
                final.flush()
                try:
                    os.fsync(final.fileno())
                except OSError as exc:
                    if exc.errno not in FSYNC_UNSUPPORTED_ERRNOS:
                        raise
                if os.fstat(final.fileno()).st_size != expected_size:
                    raise OSError("Published file size does not match verified temporary file")
            if sha256_file(destination) != expected_hash:
                raise OSError("Published file SHA256 does not match verified temporary file")
            Executor._copy_stat_where_supported(temporary, destination)
        except BaseException:
            Executor._remove_incomplete_destination(destination, created_identity)
            raise

    @staticmethod
    def _remove_incomplete_destination(
        destination: Path, created_identity: tuple[int, int] | None
    ) -> None:
        if created_identity is None:
            return
        try:
            current = destination.stat(follow_symlinks=False)
        except FileNotFoundError:
            return
        if (current.st_dev, current.st_ino) == created_identity:
            destination.unlink()

    @staticmethod
    def _copy_stat_where_supported(source: Path, destination: Path) -> None:
        try:
            shutil.copystat(source, destination, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in COPYSTAT_UNSUPPORTED_ERRNOS:
                raise
            logger.warning("File metadata copy unsupported; content verification retained.")

    @staticmethod
    def _same_filesystem(source: Path, destination: Path) -> bool:
        existing_parent = destination.parent
        while not existing_parent.exists() and existing_parent != existing_parent.parent:
            existing_parent = existing_parent.parent
        return source.stat().st_dev == existing_parent.stat().st_dev
