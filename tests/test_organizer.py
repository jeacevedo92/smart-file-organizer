from pathlib import Path

import pytest

from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer.executor import Executor
from smart_file_organizer.organizer.planner import Planner, unique_destination


def add_record(database, path: Path, category: str = "00_PARA_REVISAR") -> None:
    database.upsert_file(
        FileRecord(
            path,
            path.name,
            path.suffix.lower(),
            None,
            path.stat().st_size,
            None,
            "2024-08-01T00:00:00+00:00",
            "2024-08-01T00:00:00+00:00",
            "PHOTO" if path.suffix.lower() == ".jpg" else "OTHER",
            category=category,
            classification_confidence=1.0,
        )
    )


def test_collision_uses_numbered_name(tmp_path: Path) -> None:
    candidate = tmp_path / "file.txt"
    candidate.write_text("existing")
    selected, operation = unique_destination(candidate, set(), None)
    assert selected.name == "file__001.txt"
    assert operation == "COPY"


def test_existing_identical_target_is_duplicate(tmp_path: Path) -> None:
    from smart_file_organizer.duplicates import sha256_file

    candidate = tmp_path / "file.txt"
    candidate.write_text("same")
    selected, operation = unique_destination(candidate, set(), sha256_file(candidate))
    assert selected == candidate
    assert operation == "DUPLICATE"


def test_dry_run_creates_nothing(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source.txt"
    source.write_text("content")
    add_record(database, source)
    plan = Planner(database, settings.destination, source=tmp_path).build()
    result = Executor(database, plan.id).execute(dry_run=True)
    assert result.planned == 1
    assert not settings.destination.exists()
    assert database.scalar("SELECT COUNT(*) FROM operations WHERE status='DRY_RUN'") == 1


def test_verified_copy_and_no_overwrite(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "photo.JPG"
    source.write_bytes(b"image")
    add_record(database, source, "04_FOTOS_Y_VIDEOS")
    plan = Planner(database, settings.destination, source=tmp_path).build()
    result = Executor(database, plan.id).execute(dry_run=False)
    target = settings.destination / "04_FOTOS_Y_VIDEOS" / "2024" / "2024-08" / "photo.JPG"
    assert result.copied == 1
    assert target.read_bytes() == b"image"
    with pytest.raises(FileExistsError):
        Executor._safe_copy(source, target, None)


def test_live_photo_and_sidecar_stay_together(setup, tmp_path: Path) -> None:
    settings, database = setup
    source_dir = tmp_path / "camera"
    source_dir.mkdir()
    photo = source_dir / "IMG_0001.HEIC"
    video = source_dir / "IMG_0001.MOV"
    sidecar = source_dir / "IMG_0001.AAE"
    for path in (photo, video, sidecar):
        path.write_bytes(b"fictional")
    for path, file_type in ((photo, "PHOTO"), (video, "VIDEO"), (sidecar, "SIDECAR")):
        database.upsert_file(
            FileRecord(
                path,
                path.name,
                path.suffix.lower(),
                None,
                path.stat().st_size,
                None,
                None,
                "2024-08-12T10:00:00+00:00",
                file_type,
                category="04_FOTOS_Y_VIDEOS" if file_type != "SIDECAR" else "00_PARA_REVISAR",
                classification_confidence=1.0,
            )
        )
    Planner(database, settings.destination, source=source_dir).build()
    destinations = [
        Path(row["destination"]) for row in database.rows("SELECT destination FROM plans")
    ]
    assert len({path.parent for path in destinations}) == 1
    assert destinations[0].parent.parts[-2:] == ("2024", "2024-08")


def test_executor_resolves_collision_created_after_plan(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "notes.txt"
    source.write_text("source content")
    add_record(database, source)
    plan = Planner(database, settings.destination, source=tmp_path).build()
    intended = settings.destination / "00_PARA_REVISAR" / "notes.txt"
    intended.parent.mkdir(parents=True)
    intended.write_text("different late content")
    result = Executor(database, plan.id).execute(dry_run=False)
    assert result.copied == 1
    assert intended.read_text() == "different late content"
    assert intended.with_name("notes__001.txt").read_text() == "source content"
