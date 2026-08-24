from pathlib import Path

from smart_file_organizer.metadata.extractor import MetadataExtractor


class FakeExifTool:
    def __init__(self, values=None, warning=None):
        self.values = values or {}
        self.warning = warning
        self.calls = 0
        self.process_starts = 0
        self.failures = 0

    def extract(self, path):
        self.calls += 1
        return self.values, self.warning

    def close(self):
        pass


def test_exif_date_priority() -> None:
    metadata = MetadataExtractor(
        exiftool=FakeExifTool(
            {"DateTimeOriginal": "2020:02:03 04:05:06", "CreateDate": "2021:01:01"}
        )
    )
    result = metadata.extract(Path("photo.jpg"), ".jpg", "2022-01-01", "2023-01-01")
    assert result.media_date == "2020:02:03 04:05:06"


def test_filesystem_date_fallback() -> None:
    result = MetadataExtractor(exiftool=FakeExifTool()).extract(
        Path("photo.jpg"), ".jpg", "2022-01-01", "2023-01-01"
    )
    assert result.media_date == "2023-01-01"


def test_persisted_media_date_precedes_copy_and_modified_dates() -> None:
    result = MetadataExtractor(exiftool=FakeExifTool()).extract(
        Path("photo.jpg"),
        ".jpg",
        "2026-08-20",
        "2024-03-04",
        previous_media_date="2018-05-06",
    )

    assert result.media_date == "2018-05-06"
