from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class Classification:
    category: str
    subcategory: str = ""
    confidence: float = 0.0
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class FileRecord:
    source_path: Path
    filename: str
    extension: str
    mime_type: str | None
    size: int
    created_at: str | None
    modified_at: str | None
    media_date: str | None
    file_type: str
    metadata_json: str = "{}"
    sha256: str | None = None
    category: str = "00_PARA_REVISAR"
    subcategory: str = ""
    classification_confidence: float = 0.0
    classification_reason: str = "[]"
    status: str = "SCANNED"
    error: str | None = None
    mtime_ns: int | None = None
    classification_fingerprint: str | None = None


@dataclass(slots=True)
class PlanItem:
    source: Path
    destination: Path
    operation: str
    category: str
    subcategory: str
    confidence: float
    reason: str
    size: int
    sha256: str | None
    status: str = "PLANNED"
    canonical_source: Path | None = None
    canonical_destination: Path | None = None


@dataclass(slots=True)
class PlanSummary:
    id: int
    operations: int
    scan_run_id: int | None = None
    source_scope: Path | None = None
    copies: int = 0
    exact_duplicates: int = 0
    review: int = 0
    duplicate_bytes_avoided: int = 0
    moves: int = 0
    already_organized: int = 0
    mode: str = "STANDARD"
    classification_conflicts: int = 0
