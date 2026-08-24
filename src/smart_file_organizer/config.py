from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_DIRECTORY_NAMES = {
    "$RECYCLE.BIN",
    ".smart-file-organizer",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".Spotlight-V100",
    ".Trashes",
    ".fseventsd",
    "System Volume Information",
}


@dataclass(slots=True)
class ExclusionConfig:
    directories: list[Path] = field(default_factory=list)
    directory_names: set[str] = field(default_factory=lambda: set(DEFAULT_DIRECTORY_NAMES))
    extensions: set[str] = field(default_factory=set)
    calculate_hash_larger_than_mb: bool = False
    max_hash_size_mb: int = 10240


@dataclass(slots=True)
class Settings:
    sources: list[Path] = field(default_factory=list)
    destination: Path | None = None
    database: Path = Path(".smart-file-organizer/organizer.db")
    reports_directory: Path = Path(".smart-file-organizer/reports")
    confidence_threshold: float = 0.90
    hash_chunk_size_mb: int = 8
    database_commit_interval: int = 100
    exclude: ExclusionConfig = field(default_factory=ExclusionConfig)
    rules: dict[str, Any] = field(default_factory=dict)
    source_context_rules: dict[str, list[str]] = field(default_factory=dict)
    personal_document_rules: dict[str, list[str]] = field(default_factory=dict)


def _path(value: str | Path) -> Path:
    return Path(value).expanduser().resolve(strict=False)


def load_config(path: Path | None = None) -> Settings:
    data: dict[str, Any] = {}
    if path:
        if not path.is_file():
            raise FileNotFoundError(f"Configuration file does not exist: {path}")
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML in {path}: {exc}") from exc
        data = loaded or {}

    excluded = data.get("exclude", {})
    exclude = ExclusionConfig(
        directories=[_path(p) for p in excluded.get("directories", [])],
        directory_names=set(DEFAULT_DIRECTORY_NAMES) | set(excluded.get("directory_names", [])),
        extensions={_normalize_extension(e) for e in excluded.get("extensions", [])},
        calculate_hash_larger_than_mb=bool(excluded.get("calculate_hash_larger_than_mb", False)),
        max_hash_size_mb=int(excluded.get("max_hash_size_mb", 10240)),
    )
    settings = Settings(
        sources=[_path(p) for p in data.get("sources", [])],
        destination=_path(data["destination"]) if data.get("destination") else None,
        database=_path(data.get("database", ".smart-file-organizer/organizer.db")),
        reports_directory=_path(data.get("reports_directory", ".smart-file-organizer/reports")),
        confidence_threshold=float(data.get("confidence_threshold", 0.90)),
        hash_chunk_size_mb=int(data.get("hash_chunk_size_mb", 8)),
        database_commit_interval=int(data.get("database_commit_interval", 100)),
        exclude=exclude,
        rules=data.get("rules", {}),
        source_context_rules=data.get("source_context_rules", {}),
        personal_document_rules=data.get("personal_document_rules", {}),
    )
    if not 0 <= settings.confidence_threshold <= 1:
        raise ValueError("confidence_threshold must be between 0 and 1")
    if settings.hash_chunk_size_mb <= 0:
        raise ValueError("hash_chunk_size_mb must be greater than zero")
    if settings.database_commit_interval <= 0:
        raise ValueError("database_commit_interval must be greater than zero")
    if settings.exclude.max_hash_size_mb < 0:
        raise ValueError("max_hash_size_mb cannot be negative")
    if not isinstance(settings.source_context_rules, dict) or any(
        not isinstance(category, str)
        or not isinstance(directory_names, list)
        or not all(isinstance(name, str) for name in directory_names)
        for category, directory_names in settings.source_context_rules.items()
    ):
        raise ValueError("source_context_rules must map categories to lists of directory names")
    if not isinstance(settings.personal_document_rules, dict) or any(
        not isinstance(subcategory, str)
        or not isinstance(phrases, list)
        or not all(isinstance(phrase, str) for phrase in phrases)
        for subcategory, phrases in settings.personal_document_rules.items()
    ):
        raise ValueError("personal_document_rules must map subcategories to lists of phrases")
    return settings


def _normalize_extension(value: str) -> str:
    value = value.lower()
    return value if value.startswith(".") else f".{value}"
