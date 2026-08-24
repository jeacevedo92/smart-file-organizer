from __future__ import annotations

from pathlib import Path

from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner


def fail_metadata_extraction(*args, **kwargs):
    raise AssertionError("metadata extraction must not run for a physically unchanged file")


def scan_single_pdf(settings, database, tmp_path: Path, directory: str, filename: str):
    source = tmp_path / directory
    source.mkdir()
    path = source / filename
    path.write_bytes(b"fictional PDF content")
    summary = Scanner(settings, database).scan([source])
    return source, path, summary


def scanner_without_metadata(settings, database, monkeypatch) -> Scanner:
    scanner = Scanner(settings, database)
    monkeypatch.setattr(scanner.metadata, "extract", fail_metadata_extraction)
    return scanner


def test_unchanged_file_with_same_fingerprint_is_not_reclassified(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "documents", "plain.pdf")
    stored_fingerprint = database.scalar("SELECT classification_fingerprint FROM files")

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert summary.unchanged == 1
    assert summary.reclassified == 0
    assert summary.analyzed == 0
    assert database.scalar("SELECT classification_fingerprint FROM files") == stored_fingerprint


def test_unchanged_file_with_old_classifier_fingerprint_is_reclassified(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "books", "title.pdf")
    with database.connect() as connection:
        connection.execute("UPDATE files SET classification_fingerprint='old-classifier'")

    scanner = scanner_without_metadata(settings, database, monkeypatch)
    summary = scanner.scan([source])
    row = next(
        database.rows(
            "SELECT category, classification_confidence, classification_reason, "
            "classification_fingerprint FROM files"
        )
    )

    assert (summary.unchanged, summary.reclassified, summary.analyzed) == (1, 1, 0)
    assert row["category"] == "11_LIBROS_Y_BIBLIOTECA"
    assert row["classification_confidence"] == 0.97
    assert "source_directory=books" in row["classification_reason"]
    assert row["classification_fingerprint"] == scanner.classifier.fingerprint
    assert database.scalar(
        "SELECT seen_status FROM scan_run_files WHERE run_id=?", (summary.run_id,)
    ) == "RECLASSIFIED"
    assert database.scan_run(summary.run_id)["reclassified"] == 1


def test_added_source_context_rule_reclassifies_unchanged_file(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "reading", "title.pdf")
    assert database.scalar("SELECT category FROM files") == "00_PARA_REVISAR"
    settings.source_context_rules = {"11_LIBROS_Y_BIBLIOTECA": ["reading"]}

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert (summary.unchanged, summary.reclassified, summary.analyzed) == (1, 1, 0)
    assert database.scalar("SELECT category FROM files") == "11_LIBROS_Y_BIBLIOTECA"
    assert database.scalar("SELECT classification_confidence FROM files") == 0.97
    assert "source_directory=reading" in database.scalar(
        "SELECT classification_reason FROM files"
    )


def test_confidence_threshold_change_invalidates_classification(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "documents", "invoice.pdf")
    assert database.scalar("SELECT category FROM files") == "06_FINANZAS"
    settings.confidence_threshold = 0.95

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert summary.reclassified == 1
    assert summary.analyzed == 0
    assert database.scalar("SELECT category FROM files") == "00_PARA_REVISAR"
    assert database.scalar("SELECT classification_confidence FROM files") == 0.90
    assert "below_threshold=0.95" in database.scalar("SELECT classification_reason FROM files")


def test_unrelated_configuration_change_keeps_classification_fresh(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "documents", "plain.pdf")
    settings.database_commit_interval = 7

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert summary.unchanged == 1
    assert summary.reclassified == 0


def test_new_plan_uses_refreshed_classification(setup, tmp_path: Path, monkeypatch) -> None:
    settings, database = setup
    source, path, _ = scan_single_pdf(settings, database, tmp_path, "reading", "title.pdf")
    settings.source_context_rules = {"11_LIBROS_Y_BIBLIOTECA": ["reading"]}
    refreshed = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    plan = Planner(database, settings.destination, run_id=refreshed.run_id).build()
    row = next(database.rows("SELECT * FROM plans WHERE plan_id=?", (plan.id,)))

    assert row["source"] == str(path.resolve())
    assert Path(row["destination"]) == settings.destination / "11_LIBROS_Y_BIBLIOTECA" / path.name
    assert row["category"] == "11_LIBROS_Y_BIBLIOTECA"
    assert row["confidence"] == 0.97
    assert "source_directory=reading" in row["reason"]


def test_added_personal_document_rule_reclassifies_unchanged_file(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source, _, _ = scan_single_pdf(settings, database, tmp_path, "docs_sqa", "apostilla.pdf")
    assert database.scalar("SELECT subcategory FROM files") == "99_PARA_REVISAR"
    settings.personal_document_rules = {"08_TRAMITES": ["apostilla"]}

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert (summary.unchanged, summary.reclassified, summary.analyzed) == (1, 1, 0)
    assert database.scalar("SELECT category FROM files") == "01_DOCUMENTOS_PERSONALES"
    assert database.scalar("SELECT subcategory FROM files") == "08_TRAMITES"


def test_classifier_v6_reclassifies_stale_document_image(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    document_image = source / "cedula.png"
    document_image.write_bytes(b"fictional image")
    Scanner(settings, database).scan([source])
    with database.connect() as connection:
        connection.execute(
            """UPDATE files SET category='04_FOTOS_Y_VIDEOS', subcategory='',
            classification_confidence=1.0, classification_reason='[\"file_type=PHOTO\"]',
            classification_fingerprint='v5-fingerprint'"""
        )

    summary = scanner_without_metadata(settings, database, monkeypatch).scan([source])

    assert (summary.unchanged, summary.reclassified, summary.analyzed) == (1, 1, 0)
    assert database.scalar("SELECT category FROM files") == "01_DOCUMENTOS_PERSONALES"
    assert database.scalar("SELECT subcategory FROM files") == "01_IDENTIFICACION/Cedula"
