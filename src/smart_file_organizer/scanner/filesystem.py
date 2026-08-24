from __future__ import annotations

import json
import mimetypes
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..classification import Classifier
from ..config import Settings
from ..database import Database
from ..metadata import MetadataExtractor
from ..metadata.extractor import PERSONAL_VIDEO_EXTENSIONS, PHOTO_EXTENSIONS, file_type_for
from ..metadata.filesystem import filesystem_dates, iso_timestamp
from ..models import Classification, FileRecord


@dataclass(slots=True)
class ScanSummary:
    run_id: int | None = None
    discovered: int = 0
    processed: int = 0
    analyzed: int = 0
    unchanged: int = 0
    reclassified: int = 0
    new: int = 0
    changed: int = 0
    excluded_directories: int = 0
    ignored_files: int = 0
    errors: int = 0
    processed_size: int = 0
    photos: int = 0
    videos: int = 0
    documents: int = 0
    other: int = 0
    metadata_failures: int = 0
    exiftool_calls: int = 0
    exiftool_processes: int = 0
    ffprobe_calls: int = 0
    database_writes: int = 0
    interrupted: bool = False
    started_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None

    @property
    def elapsed(self) -> float:
        return (self.finished_at or time.monotonic()) - self.started_at

    @property
    def files_per_second(self) -> float:
        return self.processed / self.elapsed if self.elapsed > 0 else 0.0

    @property
    def bytes_per_second(self) -> float:
        return self.processed_size / self.elapsed if self.elapsed > 0 else 0.0

    def count_type(self, file_type: str) -> None:
        if file_type == "PHOTO":
            self.photos += 1
        elif file_type == "VIDEO":
            self.videos += 1
        elif file_type == "DOCUMENT":
            self.documents += 1
        else:
            self.other += 1


@dataclass(slots=True)
class ProgressEvent:
    phase: str
    source: Path | None
    source_index: int
    source_count: int
    current: Path | None
    summary: ScanSummary


ProgressCallback = Callable[[ProgressEvent], None]


class Scanner:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        progress: ProgressCallback | None = None,
        metadata: MetadataExtractor | None = None,
        refresh_metadata: bool = False,
    ):
        self.settings = settings
        self.database = database
        self.metadata = metadata or MetadataExtractor()
        self.classifier = Classifier(
            settings.confidence_threshold,
            settings.rules,
            settings.source_context_rules,
            settings.personal_document_rules,
        )
        self.progress = progress
        self.refresh_metadata = refresh_metadata
        self.warnings: set[str] = set()
        self.excluded_directory_names = {
            name.casefold() for name in settings.exclude.directory_names
        }
        self.web_archive_cache: dict[Path, bool] = {}
        self.preserved_bundle_cache: dict[Path, bool] = {}

    def scan(self, sources: list[Path]) -> ScanSummary:
        canonical_sources = [source.expanduser().resolve(strict=False) for source in sources]
        run_id = self.database.create_scan_run(canonical_sources)
        summary = ScanSummary(run_id=run_id)
        current_source: Path | None = None
        source_index = 0
        run_status = "COMPLETED"
        try:
            with self.database.scan_session() as connection:
                for source_index, current_source in enumerate(canonical_sources, start=1):
                    if not current_source.is_dir():
                        raise NotADirectoryError(
                            f"Source directory does not exist: {current_source}"
                        )
                    self._emit(
                        "SCANNING",
                        current_source,
                        source_index,
                        len(canonical_sources),
                        current_source,
                        summary,
                    )
                    self._scan_source(
                        current_source, source_index, len(canonical_sources), summary, connection
                    )
        except KeyboardInterrupt:
            summary.interrupted = True
            run_status = "INTERRUPTED"
        except BaseException:
            run_status = "FAILED"
            raise
        finally:
            self.metadata.close()
            summary.metadata_failures = self.metadata.failures
            summary.exiftool_calls = self.metadata.exiftool.calls
            summary.exiftool_processes = self.metadata.exiftool.process_starts
            summary.ffprobe_calls = self.metadata.ffprobe_calls
            summary.finished_at = time.monotonic()
            self._emit(
                "FINALIZING",
                current_source,
                source_index,
                len(canonical_sources),
                None,
                summary,
            )
            self.database.finish_scan_run(run_id, summary, run_status)
        return summary

    def _scan_source(
        self,
        source: Path,
        source_index: int,
        source_count: int,
        summary: ScanSummary,
        connection: sqlite3.Connection,
    ) -> None:
        for path in self._walk(source, summary, connection):
            summary.discovered += 1
            canonical = Path(os.path.abspath(path))
            self._emit("SCANNING", source, source_index, source_count, canonical, summary)
            known = self.database.known_file(connection, canonical)
            seen_status = "ERROR"
            try:
                stat = path.stat()
                if self._is_unchanged(known, stat.st_size, stat.st_mtime_ns, stat.st_mtime):
                    summary.unchanged += 1
                    seen_status = "UNCHANGED"
                    refreshed_file_type = str(known["file_type"])
                    if self.refresh_metadata and self._supports_metadata_refresh(canonical, known):
                        self._emit("METADATA", source, source_index, source_count, canonical, summary)
                        _, refreshed_file_type = self._refresh_known(
                            canonical, stat, known, connection
                        )
                        summary.reclassified += 1
                        summary.database_writes += 1
                        seen_status = "RECLASSIFIED"
                    elif known["classification_fingerprint"] != self.classifier.fingerprint:
                        classification = self._classify_known(canonical, known)
                        refreshed_file_type = self._reclassified_file_type(canonical, known)
                        self.database.update_classification(
                            connection,
                            canonical,
                            classification,
                            self.classifier.fingerprint,
                            refreshed_file_type,
                        )
                        summary.reclassified += 1
                        summary.database_writes += 1
                        seen_status = "RECLASSIFIED"
                    summary.processed += 1
                    summary.processed_size += stat.st_size
                    summary.count_type(refreshed_file_type)
                    if known["mtime_ns"] is None:
                        self.database.mark_mtime_ns(connection, canonical, stat.st_mtime_ns)
                        summary.database_writes += 1
                    self.database.link_run_file(
                        connection, summary.run_id, known["id"], seen_status
                    )
                    summary.database_writes += 1
                    self._emit("DATABASE", source, source_index, source_count, canonical, summary)
                    self._periodic_commit(connection, summary)
                    continue
                if known is None:
                    summary.new += 1
                    seen_status = "NEW"
                else:
                    summary.changed += 1
                    seen_status = "CHANGED"
                self._emit("METADATA", source, source_index, source_count, canonical, summary)
                record = (
                    self._record(canonical, stat, known["media_date"])
                    if known is not None
                    else self._record(canonical, stat)
                )
            except (OSError, ValueError) as exc:
                summary.errors += 1
                record = FileRecord(
                    canonical,
                    path.name,
                    path.suffix.lower(),
                    None,
                    0,
                    None,
                    None,
                    None,
                    file_type_for(path.suffix.lower()),
                    status="SCAN_ERROR",
                    error=str(exc),
                )
            else:
                summary.analyzed += 1
                summary.processed_size += record.size
                summary.count_type(record.file_type)
            self._emit("DATABASE", source, source_index, source_count, canonical, summary)
            if known is not None and record.status == "SCAN_ERROR":
                file_id = int(known["id"])
            else:
                file_id = self.database.upsert_file(record, connection)
                summary.database_writes += 1
            self.database.link_run_file(connection, summary.run_id, file_id, seen_status)
            summary.database_writes += 1
            summary.processed += 1
            self._periodic_commit(connection, summary)

    @staticmethod
    def _is_unchanged(known: sqlite3.Row | None, size: int, mtime_ns: int, mtime: float) -> bool:
        if known is None or known["size"] != size:
            return False
        if known["mtime_ns"] is not None:
            return known["mtime_ns"] == mtime_ns
        # v0.1.0 compatibility: its ISO timestamp came from the same st_mtime value.
        return known["modified_at"] == iso_timestamp(mtime)

    def _periodic_commit(self, connection: sqlite3.Connection, summary: ScanSummary) -> None:
        if summary.processed % self.settings.database_commit_interval == 0:
            connection.commit()

    def _walk(
        self, root: Path, summary: ScanSummary, connection: sqlite3.Connection
    ) -> Iterator[Path]:
        excluded_paths = {p.resolve(strict=False) for p in self.settings.exclude.directories}

        def audit_walk_error(error: OSError) -> None:
            summary.errors += 1
            failed_path = Path(error.filename) if error.filename else root
            self.database.add_ignored(failed_path, f"filesystem_error: {error}", connection)
            summary.database_writes += 1

        for current, directories, files in os.walk(
            root, topdown=True, onerror=audit_walk_error, followlinks=False
        ):
            current_path = Path(current)
            kept: list[str] = []
            for name in directories:
                candidate = current_path / name
                reason = self._excluded_directory_reason(candidate, name, excluded_paths)
                if reason:
                    summary.excluded_directories += 1
                    self.database.add_ignored(candidate, reason, connection)
                    summary.database_writes += 1
                elif candidate.is_symlink():
                    summary.excluded_directories += 1
                    self.database.add_ignored(candidate, "symlink_directory", connection)
                    summary.database_writes += 1
                else:
                    kept.append(name)
            directories[:] = kept
            for name in files:
                path = current_path / name
                reason = self._ignored_file_reason(path)
                if reason:
                    summary.ignored_files += 1
                    self.database.add_ignored(path, reason, connection)
                    summary.database_writes += 1
                else:
                    yield path

    def _excluded_directory_reason(
        self, path: Path, name: str, excluded_paths: set[Path]
    ) -> str | None:
        resolved = path.resolve(strict=False)
        if resolved in excluded_paths:
            return "excluded_path"
        if name.casefold() in self.excluded_directory_names:
            return "excluded_directory_name"
        return None

    def _ignored_file_reason(self, path: Path) -> str | None:
        if path.is_symlink():
            return "symlink_file"
        if path.name.casefold() in {".ds_store", "desktop.ini", "thumbs.db"}:
            return "system_metadata_file"
        if path.name.startswith("._"):
            return "macos_resource_fork"
        if path.name.endswith(".sfo-tmp"):
            return "interrupted_temporary_copy"
        if path.suffix.lower() in self.settings.exclude.extensions:
            return "excluded_extension"
        return None

    def _record(
        self, path: Path, stat: os.stat_result, previous_media_date: str | None = None
    ) -> FileRecord:
        extension = path.suffix.lower()
        created_at, modified_at = filesystem_dates(stat)
        logical_bundle_root = self._logical_bundle_root(path)
        preserved_bundle_root = self._preserved_bundle_root(path) if logical_bundle_root is None else None
        web_archive_root = self._web_archive_root(path) if preserved_bundle_root is None else None
        if web_archive_root is None and self._is_saved_web_document(path):
            web_archive_root = path.parent
        if logical_bundle_root is not None:
            metadata_values = {}
            media_date = created_at or modified_at
            file_type = "PROTECTED_BUNDLE_ASSET"
            classification = Classification(
                "00_PARA_REVISAR",
                confidence=1.0,
                reasons=[f"protected_bundle={logical_bundle_root.name}"],
            )
        elif preserved_bundle_root is not None:
            metadata_values = {}
            media_date = created_at or modified_at
            file_type = "PRESERVED_BUNDLE_ASSET"
            relative_parent = path.relative_to(preserved_bundle_root).parent
            subcategory = Path("05_HOJA_DE_VIDA", "HDV", relative_parent)
            classification = Classification(
                "01_DOCUMENTOS_PERSONALES",
                str(subcategory).replace(os.sep, "/"),
                confidence=0.99,
                reasons=[f"preserved_bundle={preserved_bundle_root.name}"],
            )
        elif web_archive_root is not None:
            metadata_values = {}
            media_date = created_at or modified_at
            file_type = "WEB_ARCHIVE_ASSET"
            classification = Classification(
                "00_PARA_REVISAR",
                confidence=1.0,
                reasons=[f"saved_web_archive={web_archive_root.name}"],
            )
        else:
            file_type = file_type_for(extension)
            structural = self.classifier.classify(path, file_type, None, {})
            skips_media_probe = file_type in {"PHOTO", "VIDEO"} and (
                structural.category not in {"00_PARA_REVISAR", "04_FOTOS_Y_VIDEOS"}
                or structural.subcategory == "Capturas_Pantalla"
            )
            if skips_media_probe:
                metadata_values = {}
                media_date = previous_media_date or modified_at or created_at
                classification = structural
            else:
                extracted = self.metadata.extract(
                    path, extension, created_at, modified_at, previous_media_date
                )
                if extracted.warning:
                    self.warnings.add(extracted.warning)
                metadata_values = extracted.values
                media_date = extracted.media_date
                classification = self.classifier.classify(
                    path, file_type, media_date, metadata_values
                )
        return FileRecord(
            source_path=path,
            filename=path.name,
            extension=extension,
            mime_type=mimetypes.guess_type(path.name)[0],
            size=stat.st_size,
            created_at=created_at,
            modified_at=modified_at,
            media_date=media_date,
            file_type=file_type,
            metadata_json=json.dumps(metadata_values, ensure_ascii=False, default=str),
            category=classification.category,
            subcategory=classification.subcategory,
            classification_confidence=classification.confidence,
            classification_reason=json.dumps(classification.reasons, ensure_ascii=False),
            mtime_ns=stat.st_mtime_ns,
            classification_fingerprint=self.classifier.fingerprint,
        )

    @staticmethod
    def _supports_metadata_refresh(path: Path, known: sqlite3.Row) -> bool:
        if known["file_type"] in {
            "PROTECTED_BUNDLE_ASSET",
            "PRESERVED_BUNDLE_ASSET",
            "WEB_ARCHIVE_ASSET",
        }:
            return False
        extension = path.suffix.lower()
        return extension in PHOTO_EXTENSIONS or extension in PERSONAL_VIDEO_EXTENSIONS

    def _refresh_known(
        self,
        path: Path,
        stat: os.stat_result,
        known: sqlite3.Row,
        connection: sqlite3.Connection,
    ) -> tuple[Classification, str]:
        extension = path.suffix.lower()
        created_at, modified_at = filesystem_dates(stat)
        extracted = self.metadata.extract(
            path,
            extension,
            created_at,
            modified_at,
            known["media_date"],
        )
        if extracted.warning:
            self.warnings.add(extracted.warning)
        refreshed_file_type = file_type_for(extension)
        classification = self.classifier.classify(
            path,
            refreshed_file_type,
            extracted.media_date,
            extracted.values,
        )
        self.database.update_metadata_classification(
            connection,
            path,
            extracted.values,
            extracted.media_date,
            classification,
            self.classifier.fingerprint,
            refreshed_file_type,
        )
        return classification, refreshed_file_type

    def _classify_known(self, path: Path, known: sqlite3.Row) -> Classification:
        logical_bundle_root = self._logical_bundle_root(path)
        if logical_bundle_root is not None:
            return Classification(
                "00_PARA_REVISAR",
                confidence=1.0,
                reasons=[f"protected_bundle={logical_bundle_root.name}"],
            )
        if known["file_type"] == "PROTECTED_BUNDLE_ASSET":
            try:
                reasons = json.loads(known["classification_reason"])
            except (TypeError, json.JSONDecodeError):
                reasons = ["protected_bundle"]
            return Classification("00_PARA_REVISAR", confidence=1.0, reasons=reasons)
        preserved_bundle_root = self._preserved_bundle_root(path)
        if preserved_bundle_root is not None:
            relative_parent = path.relative_to(preserved_bundle_root).parent
            subcategory = Path("05_HOJA_DE_VIDA", "HDV", relative_parent)
            return Classification(
                "01_DOCUMENTOS_PERSONALES",
                str(subcategory).replace(os.sep, "/"),
                0.99,
                [f"preserved_bundle={preserved_bundle_root.name}"],
            )
        if known["file_type"] == "WEB_ARCHIVE_ASSET":
            try:
                reasons = json.loads(known["classification_reason"])
            except (TypeError, json.JSONDecodeError):
                reasons = ["saved_web_archive"]
            return Classification(
                known["category"],
                known["subcategory"],
                known["classification_confidence"],
                reasons,
            )
        try:
            metadata_values = json.loads(known["metadata_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata_values = {}
        return self.classifier.classify(
            path, known["file_type"], known["media_date"], metadata_values
        )

    def _reclassified_file_type(self, path: Path, known: sqlite3.Row) -> str:
        if self._logical_bundle_root(path) is not None:
            return "PROTECTED_BUNDLE_ASSET"
        if self._preserved_bundle_root(path) is not None:
            return "PRESERVED_BUNDLE_ASSET"
        if self._web_archive_root(path) is not None or self._is_saved_web_document(path):
            return "WEB_ARCHIVE_ASSET"
        return str(known["file_type"])

    @staticmethod
    def _logical_bundle_root(path: Path) -> Path | None:
        for directory in path.parents:
            if directory.suffix.casefold() == ".app":
                return directory
            if directory.name.casefold() == "static-website":
                return directory
            try:
                is_project = (directory / "package.json").is_file()
            except OSError:
                is_project = False
            if is_project:
                return directory
        return None

    def _preserved_bundle_root(self, path: Path) -> Path | None:
        bundle_root: Path | None = None
        for directory in path.parents:
            if directory.name.casefold() != "hdv":
                continue
            cached = self.preserved_bundle_cache.get(directory)
            if cached is None:
                try:
                    descendants = [candidate for candidate in directory.rglob("*") if candidate.is_file()]
                except OSError:
                    cached = False
                else:
                    has_tex = any(candidate.suffix.casefold() == ".tex" for candidate in descendants)
                    has_support = any(
                        candidate.suffix.casefold() in {".cls", ".sty"}
                        for candidate in descendants
                    )
                    cached = has_tex and has_support
                self.preserved_bundle_cache[directory] = cached
            if cached:
                # Prefer the outermost coherent HDV package so nested project folders
                # retain their complete relative tree.
                bundle_root = directory
        return bundle_root

    def _web_archive_root(self, path: Path) -> Path | None:
        for directory in (path.parent, *path.parents):
            if not directory.name.casefold().endswith("_files"):
                continue
            cached = self.web_archive_cache.get(directory)
            if cached is None:
                stem = directory.name[:-6].casefold()
                try:
                    sibling_names = {
                        sibling.name.casefold()
                        for sibling in directory.parent.iterdir()
                        if sibling.is_file()
                    }
                except OSError:
                    cached = False
                else:
                    cached = f"{stem}.html" in sibling_names or f"{stem}.htm" in sibling_names
                self.web_archive_cache[directory] = cached
            if cached:
                return directory
        return None

    @staticmethod
    def _is_saved_web_document(path: Path) -> bool:
        if path.suffix.casefold() not in {".html", ".htm"}:
            return False
        try:
            return path.with_name(f"{path.stem}_files").is_dir()
        except OSError:
            return False

    def _emit(
        self,
        phase: str,
        source: Path | None,
        source_index: int,
        source_count: int,
        current: Path | None,
        summary: ScanSummary,
    ) -> None:
        if self.progress is None:
            return
        try:
            self.progress(
                ProgressEvent(phase, source, source_index, source_count, current, summary)
            )
        except Exception as exc:  # noqa: BLE001 - display failures must not alter scanning
            self.warnings.add(f"Progress display disabled: {exc}")
            self.progress = None
