from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smart_file_organizer import cli
from smart_file_organizer.classification import Classifier
from smart_file_organizer.metadata import extractor
from smart_file_organizer.metadata.extractor import MetadataExtractor, filename_media_date
from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner


class FakeExifTool:
    def __init__(self, values=None, warning=None, error=None):
        self.values = values or {}
        self.warning = warning
        self.error = error
        self.calls = 0
        self.process_starts = 0
        self.failures = 0

    def extract(self, path):
        self.calls += 1
        if self.error:
            raise self.error
        return self.values, self.warning

    def close(self):
        pass


@pytest.mark.parametrize(
    "parent",
    [
        "/fictional/DocumentosPersonales/imagenes/Amigos",
        "/fictional/DocumentosPersonales/imagenes/Family",
        "/fictional/DocumentosPersonales/imagenes/CanonT7",
        "/fictional/DocumentosPersonales/imagenes/WhatsApp Images",
        "/fictional/Photos",
        "/fictional/Pictures",
        "/fictional/Fotos",
        "/fictional/Camera",
        "/fictional/DCIM",
    ],
)
def test_strong_photo_ancestor_overrides_generic_personal_source_context(parent: str) -> None:
    result = Classifier().classify(Path(parent) / "vacaciones.jpg", "PHOTO", None)

    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.subcategory == ""


def test_documentos_personales_outside_photo_collection_keeps_existing_review() -> None:
    result = Classifier().classify(
        Path("/fictional/DocumentosPersonales/archivo.jpg"), "PHOTO", None
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "99_PARA_REVISAR"


def test_img_inside_nested_photo_collection_is_photo() -> None:
    result = Classifier().classify(
        Path("/fictional/DocumentosPersonales/imagenes/Amigos/IMG_0035.JPG"),
        "PHOTO",
        None,
    )

    assert result.category == "04_FOTOS_Y_VIDEOS"


def test_generic_jpg_outside_photo_collection_remains_global_review() -> None:
    result = Classifier().classify(Path("/fictional/downloads/item.jpg"), "PHOTO", None)

    assert result.category == "00_PARA_REVISAR"


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("IMG_20160806_175454069.jpg", "2016-08-06"),
        ("IMG-20160424-WA0005.jpg", "2016-04-24"),
        ("VID_20171020_225844809.mp4", "2017-10-20"),
        ("WhatsApp Image 2023-07-28 at 10.26.32 AM.jpeg", "2023-07-28"),
    ],
)
def test_conservative_filename_date_fallback(filename: str, expected: str) -> None:
    assert filename_media_date(Path(filename)) == expected


@pytest.mark.parametrize(
    "filename",
    ["IMG_20161340_120000.jpg", "IMG_20160230_120000.jpg", "IMG_1234.jpg"],
)
def test_invalid_or_ambiguous_filename_date_is_rejected(filename: str) -> None:
    assert filename_media_date(Path(filename)) is None


def test_datetime_original_wins_over_other_dates() -> None:
    extractor = MetadataExtractor(
        exiftool=FakeExifTool(
            {
                "DateTimeOriginal": "2020:09:18 10:11:12",
                "CreateDate": "2021:01:01 00:00:00",
            }
        )
    )

    result = extractor.extract(
        Path("IMG_20160806_175454069.jpg"),
        ".jpg",
        "2024-01-01",
        "2024-01-02",
        "2019-01-01",
    )

    assert result.media_date == "2020:09:18 10:11:12"


def test_refresh_metadata_updates_unchanged_file_without_clearing_hash(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    source = tmp_path / "DocumentosPersonales" / "imagenes" / "CanonT7"
    source.mkdir(parents=True)
    photo = source / "IMG_0074.CR2"
    photo.write_bytes(b"synthetic raw photo")
    initial_metadata = MetadataExtractor(exiftool=FakeExifTool())
    Scanner(settings, database, metadata=initial_metadata).scan([source])
    database.update_hash(str(photo.resolve()), "persisted-sha256")

    refreshed_exif = FakeExifTool(
        {
            "DateTimeOriginal": "2020:09:18 12:30:00",
            "Make": "Canon",
            "Model": "Canon T7",
        }
    )
    summary = Scanner(
        settings,
        database,
        metadata=MetadataExtractor(exiftool=refreshed_exif),
        refresh_metadata=True,
    ).scan([source])
    row = next(
        database.rows(
            "SELECT sha256, media_date, metadata_json, category FROM files WHERE source_path=?",
            (str(photo.resolve()),),
        )
    )

    assert summary.new == 0
    assert summary.unchanged == 1
    assert summary.reclassified == 1
    assert row["sha256"] == "persisted-sha256"
    assert row["media_date"] == "2020:09:18 12:30:00"
    assert json.loads(row["metadata_json"])["Model"] == "Canon T7"
    assert row["category"] == "04_FOTOS_Y_VIDEOS"
    assert refreshed_exif.calls == 1


def test_refreshed_exif_date_drives_chronological_plan(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "DocumentosPersonales" / "imagenes" / "CanonT7"
    source.mkdir(parents=True)
    photo = source / "IMG_0074.CR2"
    photo.write_bytes(b"synthetic raw photo")
    metadata = MetadataExtractor(
        exiftool=FakeExifTool({"DateTimeOriginal": "2020:09:18 12:30:00"})
    )

    scan = Scanner(settings, database, metadata=metadata).scan([source])
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    destination = Path(
        database.scalar("SELECT destination FROM plans WHERE plan_id=?", (plan.id,))
    )

    assert destination == (
        settings.destination / "04_FOTOS_Y_VIDEOS" / "2020" / "2020-09" / photo.name
    )


def test_normal_unchanged_scan_does_not_repeat_metadata_extraction(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "imagenes"
    source.mkdir()
    (source / "IMG_0001.JPG").write_bytes(b"synthetic")
    Scanner(settings, database, metadata=MetadataExtractor(exiftool=FakeExifTool())).scan([source])
    should_not_run = FakeExifTool(error=AssertionError("metadata should not run"))

    summary = Scanner(
        settings, database, metadata=MetadataExtractor(exiftool=should_not_run)
    ).scan([source])

    assert summary.unchanged == 1
    assert should_not_run.calls == 0


def test_individual_exif_failure_does_not_abort_refresh(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "imagenes"
    source.mkdir()
    photo = source / "IMG_0002.JPG"
    photo.write_bytes(b"synthetic")
    Scanner(settings, database, metadata=MetadataExtractor(exiftool=FakeExifTool())).scan([source])
    failing = FakeExifTool(error=RuntimeError("synthetic ExifTool failure"))

    summary = Scanner(
        settings,
        database,
        metadata=MetadataExtractor(exiftool=failing),
        refresh_metadata=True,
    ).scan([source])

    assert summary.processed == 1
    assert summary.errors == 0
    assert summary.metadata_failures == 1


def test_refresh_metadata_runs_ffprobe_and_preserves_video_hash(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source = tmp_path / "DocumentosPersonales" / "imagenes" / "videos"
    source.mkdir(parents=True)
    video = source / "VID_20171020_225844809.mp4"
    video.write_bytes(b"synthetic video")
    initial = MetadataExtractor(exiftool=FakeExifTool(), ffprobe_available=False)
    Scanner(settings, database, metadata=initial).scan([source])
    database.update_hash(str(video.resolve()), "persisted-video-sha256")
    calls = []

    def fake_ffprobe(path):
        calls.append(path)
        return {
            "format": {
                "format_name": "mov,mp4",
                "duration": "5.0",
                "tags": {"creation_time": "2018-02-03T04:05:06Z"},
            },
            "streams": [{"codec_name": "h264"}],
        }, None

    monkeypatch.setattr(extractor, "ffprobe_metadata", fake_ffprobe)
    metadata = MetadataExtractor(exiftool=FakeExifTool(), ffprobe_available=True)
    summary = Scanner(
        settings, database, metadata=metadata, refresh_metadata=True
    ).scan([source])
    row = next(
        database.rows(
            "SELECT sha256, media_date, metadata_json FROM files WHERE source_path=?",
            (str(video.resolve()),),
        )
    )

    assert summary.reclassified == 1
    assert metadata.ffprobe_calls == 1
    assert calls == [video.resolve()]
    assert row["sha256"] == "persisted-video-sha256"
    assert row["media_date"] == "2018-02-03T04:05:06Z"
    assert json.loads(row["metadata_json"])["format"]["format_name"] == "mov,mp4"


@pytest.mark.parametrize(
    ("filename", "category", "subcategory"),
    [
        ("Captura de pantalla 2024-01-19.png", "04_FOTOS_Y_VIDEOS", "Capturas_Pantalla"),
        ("Networking.drawio.png", "03_TECNOLOGIA", "Diagramas/Networking"),
        ("cedula.png", "01_DOCUMENTOS_PERSONALES", "01_IDENTIFICACION/Cedula"),
    ],
)
def test_stronger_semantics_override_photo_collection(
    filename: str, category: str, subcategory: str
) -> None:
    result = Classifier().classify(
        Path("/fictional/DocumentosPersonales/imagenes") / filename,
        "PHOTO",
        None,
    )

    assert result.category == category
    assert result.subcategory == subcategory


def test_scan_cli_exposes_refresh_metadata_option() -> None:
    result = CliRunner().invoke(cli.app, ["scan", "--help"])

    assert result.exit_code == 0
    assert "--refresh-metadata" in result.output
