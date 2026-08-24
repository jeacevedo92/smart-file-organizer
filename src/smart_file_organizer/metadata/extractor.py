from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .images import ExifToolSession
from .videos import ffprobe_metadata

PHOTO_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".heic",
    ".heif",
    ".webp",
    ".tiff",
    ".tif",
    ".cr2",
    ".cr3",
    ".nef",
    ".arw",
    ".dng",
}
PERSONAL_VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v", ".avi", ".3gp", ".mts", ".m2ts"}
VIDEO_EXTENSIONS = PERSONAL_VIDEO_EXTENSIONS | {".mkv"}
SAFE_EXIF_FIELDS = {
    "DateTimeOriginal",
    "CreateDate",
    "ModifyDate",
    "MediaCreateDate",
    "Make",
    "Model",
    "GPSDateTime",
}


@dataclass(slots=True)
class ExtractedMetadata:
    values: dict[str, Any]
    media_date: str | None
    warning: str | None


def filename_media_date(path: Path) -> str | None:
    name = path.stem
    patterns = (
        r"(?i)^whatsapp (?:image|video) (\d{4})-(\d{2})-(\d{2})(?:\D|$)",
        r"(?i)^photoroom[_ -]?(\d{4})(\d{2})(\d{2})(?:\D|$)",
        r"(?i)^(?:img|vid)[_-](\d{4})(\d{2})(\d{2})(?:[_-]|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, name)
        if not match:
            continue
        year, month, day = (int(value) for value in match.groups())
        try:
            parsed = date(year, month, day)
        except ValueError:
            return None
        return parsed.isoformat()
    return None


class MetadataExtractor:
    def __init__(
        self,
        exiftool: ExifToolSession | None = None,
        ffprobe_available: bool | None = None,
    ):
        self.exiftool = exiftool or ExifToolSession()
        self.ffprobe_available = (
            shutil.which("ffprobe") is not None if ffprobe_available is None else ffprobe_available
        )
        self.ffprobe_calls = 0
        self.ffprobe_failures = 0

    def extract(
        self,
        path: Path,
        extension: str,
        created_at: str | None,
        modified_at: str | None,
        previous_media_date: str | None = None,
    ) -> ExtractedMetadata:
        values: dict[str, Any] = {}
        warning = None
        candidates: list[str | None] = []
        if extension in PHOTO_EXTENSIONS:
            try:
                values, warning = self.exiftool.extract(path)
                values = {
                    key: value for key, value in values.items() if key in SAFE_EXIF_FIELDS
                }
            except Exception as exc:  # noqa: BLE001 - metadata adapters must not abort scans
                self.exiftool.failures += 1
                warning = f"ExifTool failed: {exc}"
            candidates = [
                values.get("DateTimeOriginal"),
                values.get("CreateDate"),
                filename_media_date(path),
                previous_media_date,
                modified_at,
                created_at,
            ]
        elif extension in PERSONAL_VIDEO_EXTENSIONS:
            if self.ffprobe_available:
                self.ffprobe_calls += 1
                try:
                    values, warning = ffprobe_metadata(path)
                except Exception as exc:  # noqa: BLE001 - metadata adapters are optional
                    warning = f"ffprobe failed: {exc}"
                if warning is not None:
                    self.ffprobe_failures += 1
            else:
                warning = "ffprobe is not installed; video metadata is limited"
            format_data = values.get("format") or {}
            tags = format_data.get("tags") or {}
            candidates = [
                tags.get("creation_time"),
                filename_media_date(path),
                previous_media_date,
                modified_at,
                created_at,
            ]
        else:
            candidates = [created_at, modified_at]
        return ExtractedMetadata(values, next((x for x in candidates if x), None), warning)

    @property
    def failures(self) -> int:
        return self.exiftool.failures + self.ffprobe_failures

    def close(self) -> None:
        self.exiftool.close()


def file_type_for(extension: str) -> str:
    if extension in PHOTO_EXTENSIONS:
        return "PHOTO"
    if extension in PERSONAL_VIDEO_EXTENSIONS:
        return "VIDEO"
    if extension == ".mkv":
        return "VIDEO_UNCERTAIN"
    if extension in {".aae", ".xmp"}:
        return "SIDECAR"
    if extension in {
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".txt",
        ".md",
        ".rtf",
        ".csv",
    }:
        return "DOCUMENT"
    if extension in {".epub", ".mobi", ".azw", ".azw3"}:
        return "BOOK"
    return "OTHER"
