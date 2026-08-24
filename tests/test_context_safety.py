from __future__ import annotations

from pathlib import Path

from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner


def test_removable_drive_system_entries_are_excluded(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "drive"
    recycle = source / "$RECYCLE.BIN"
    recycle.mkdir(parents=True)
    (recycle / "desktop.ini").write_text("system")
    (source / "desktop.ini").write_text("system")
    (source / "Thumbs.db").write_text("system")
    (source / "personal.txt").write_text("personal")

    summary = Scanner(settings, database).scan([source])
    assert summary.excluded_directories == 1
    assert summary.ignored_files == 2
    assert database.scalar("SELECT COUNT(*) FROM files") == 1


def test_saved_html_assets_are_not_photos_and_bundle_structure_is_preserved(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    source = tmp_path / "source"
    assets = source / "Casillero Digital Posgrado_files"
    assets.mkdir(parents=True)
    html = source / "Casillero Digital Posgrado.html"
    image = assets / "logo.jpg"
    html.write_text("<html></html>")
    image.write_bytes(b"fictional image")

    scan = Scanner(settings, database).scan([source])
    row = next(database.rows("SELECT file_type, category FROM files WHERE filename='logo.jpg'"))
    assert row["file_type"] == "WEB_ARCHIVE_ASSET"
    assert row["category"] == "00_PARA_REVISAR"

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    destinations = {
        row["source"]: Path(row["destination"])
        for row in database.rows(
            "SELECT source, destination FROM plans WHERE plan_id=?", (plan.id,)
        )
    }
    assert destinations[str(html.resolve())].relative_to(settings.destination) == Path(
        "00_PARA_REVISAR/Casillero Digital Posgrado.html"
    )
    assert destinations[str(image.resolve())].relative_to(settings.destination) == Path(
        "00_PARA_REVISAR/Casillero Digital Posgrado_files/logo.jpg"
    )


def test_review_files_preserve_source_relative_hierarchy(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    nested = source / "DocumentosPersonales" / "Univalle" / "docs"
    nested.mkdir(parents=True)
    document = nested / "uncertain.pdf"
    document.write_bytes(b"fictional")

    scan = Scanner(settings, database).scan([source])
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    destination = Path(database.scalar("SELECT destination FROM plans WHERE plan_id=?", (plan.id,)))
    assert destination.relative_to(settings.destination) == Path(
        "01_DOCUMENTOS_PERSONALES/99_PARA_REVISAR/uncertain.pdf"
    )
