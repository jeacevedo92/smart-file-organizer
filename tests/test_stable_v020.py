from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.duplicates import DuplicateFinder
from smart_file_organizer.metadata.extractor import MetadataExtractor, file_type_for
from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner


def classify(filename: str, parent: str = "/fictional/downloads", metadata=None):
    path = Path(parent) / filename
    return Classifier().classify(
        path, file_type_for(path.suffix.lower()), None, metadata or {}
    )


@pytest.mark.parametrize(
    "filename",
    [
        "IMG_1234.HEIC",
        "IMG_1234.JPG",
        "WhatsApp Image 2023-07-28 at 10.26.32 AM.jpeg",
        "PhotoRoom_20230728_103550.JPG",
    ],
)
def test_explicit_camera_filenames_are_personal_photos(filename: str) -> None:
    result = classify(filename)

    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.subcategory == ""
    assert result.confidence >= 0.95


def test_camera_metadata_is_strong_photo_evidence() -> None:
    result = classify("opaque-name.jpg", metadata={"Make": "Synthetic Camera"})

    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.reasons == ["media_metadata=Make"]


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("data.drawio.png", "Diagramas/Otros"),
        ("Front.drawio.png", "Diagramas/Otros"),
        ("Networking.drawio.png", "Diagramas/Networking"),
        ("MIcroservices.drawio.png", "Diagramas/Arquitectura"),
        ("arquitectura_petclinic.drawio.png", "Diagramas/Arquitectura"),
        ("Diagrama sin título-MIcroservices.drawio.png", "Diagramas/Arquitectura"),
        ("Versionamiento_FTC - Copia.png", "Diagramas/DevOps"),
        ("Daigrama proceso versionamiento FTC1.png", "Diagramas/DevOps"),
        ("PoliceSystem-C4Model.drawio", "Diagramas/Arquitectura"),
        ("OpenShiftMINTIC.drawio", "Diagramas/DevOps"),
    ],
)
def test_technical_diagrams_never_become_photos(filename: str, subcategory: str) -> None:
    result = classify(filename)

    assert result.category == "03_TECNOLOGIA"
    assert result.subcategory == subcategory


@pytest.mark.parametrize(
    "filename", ["Captura de pantalla 2024-01-19.png", "Screenshot 2024-01-19.png"]
)
def test_screenshots_have_a_non_dated_destination(filename: str) -> None:
    result = classify(filename)

    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.subcategory == "Capturas_Pantalla"


def test_screenshot_plan_does_not_mix_with_dated_camera_photos(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    screenshot = source / "Captura de pantalla 2024-01-19.png"
    screenshot.write_bytes(b"synthetic screenshot")

    scan = Scanner(settings, database).scan([source])
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    destination = Path(
        database.scalar("SELECT destination FROM plans WHERE plan_id=?", (plan.id,))
    )

    assert destination == (
        settings.destination
        / "04_FOTOS_Y_VIDEOS"
        / "Capturas_Pantalla"
        / screenshot.name
    )


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [("Docker.dmg", "macOS/DMG"), ("Teams_osx.pkg", "macOS/PKG"), ("Lens-arm64.dmg", "macOS/DMG")],
)
def test_macos_installers_override_study_keywords(filename: str, subcategory: str) -> None:
    result = classify(filename)

    assert result.category == "10_SOFTWARE_E_INSTALADORES"
    assert result.subcategory == subcategory


@pytest.mark.parametrize("filename", ["docker-architecture.pdf", "docker-training.pdf"])
def test_docker_documents_are_not_installers(filename: str) -> None:
    assert classify(filename).category != "10_SOFTWARE_E_INSTALADORES"


def test_docker_word_in_generic_image_is_not_technical_evidence() -> None:
    result = classify("photo-docker-container.jpg")

    assert result.category == "00_PARA_REVISAR"


@pytest.mark.parametrize("filename", ["pngegg.png", "thumbnail_item.png", "logo.jpg", "icon.png"])
def test_generic_images_are_intentionally_reviewed(filename: str) -> None:
    assert classify(filename).category == "00_PARA_REVISAR"


@pytest.mark.parametrize("filename", ["foo.zip", "foo.7z", "course.rar"])
def test_archives_are_never_inferred_from_their_names(filename: str) -> None:
    result = classify(filename)

    assert result.category == "00_PARA_REVISAR"
    assert result.reasons == ["archive_requires_manual_review"]


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("cedula.png", "01_IDENTIFICACION/Cedula"),
        ("firma.png", "08_TRAMITES/Firmas"),
        ("acta_grado_colegio.jpg", "02_ESTUDIOS_Y_TITULOS/Colegio"),
        ("antecedentes_judiciales.png", "08_TRAMITES/Antecedentes"),
    ],
)
def test_document_image_semantics_precede_photo_handling(
    filename: str, subcategory: str
) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("SQA_brechas_proceso_CI-CD_Nutresa.pdf", "DevOps/CI_CD"),
        ("Estándares_Automatizacion_Nutresa.pdf", "DevOps/Automatizacion"),
        ("LINEA BASE OPENSHIFT.docx", "DevOps/Plataforma"),
        ("QUIPUX - Marco Herramental.pdf", "DevOps"),
    ],
)
def test_strong_technology_documents_use_stable_groups(filename: str, subcategory: str) -> None:
    result = classify(filename)

    assert result.category == "03_TECNOLOGIA"
    assert result.subcategory == subcategory


def test_security_key_requires_context_and_never_reads_content() -> None:
    strong = classify("aws-production-credentials.pem")
    ambiguous = classify("server.pem")
    credentials_csv = classify("production_credentials.csv")

    assert strong.subcategory == "09_SEGURIDAD_DIGITAL/Keys_Credentials"
    assert credentials_csv.subcategory == "09_SEGURIDAD_DIGITAL/Keys_Credentials"
    assert ambiguous.category == "00_PARA_REVISAR"


def test_whatsapp_filename_date_precedes_filesystem_fallback() -> None:
    class MissingExifTool:
        calls = 0
        process_starts = 0
        failures = 0

        def extract(self, path):
            self.calls += 1
            return {}, "ExifTool unavailable"

        def close(self):
            pass

    result = MetadataExtractor(exiftool=MissingExifTool()).extract(
        Path("WhatsApp Image 2023-07-28 at 10.26.32 AM.jpeg"),
        ".jpeg",
        "2026-01-01",
        "2026-01-02",
    )

    assert result.media_date == "2023-07-28"


def test_app_bundle_children_are_skipped_even_when_hashes_match(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    first = source / "Example Installer.app" / "Contents" / "MacOS" / "binary"
    second = source / "Other Installer.app" / "Contents" / "MacOS" / "binary"
    first.parent.mkdir(parents=True)
    second.parent.mkdir(parents=True)
    first.write_bytes(b"same")
    second.write_bytes(b"same")

    scan = Scanner(settings, database).scan([source])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    assert finder.summarize().groups == 0
    for row in database.rows("SELECT source_path FROM files"):
        database.update_hash(row["source_path"], "synthetic-identical-hash")
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = list(database.rows("SELECT operation FROM plans WHERE plan_id=?", (plan.id,)))

    assert len(rows) == 2
    assert {row["operation"] for row in rows} == {"SKIP_BUNDLE"}

    with database.connect() as connection:
        connection.execute(
            """UPDATE files SET file_type='OTHER', classification_fingerprint='old',
            sha256='persisted-hash'"""
        )
    refreshed = Scanner(settings, database).scan([source])
    inventory = list(database.rows("SELECT file_type, sha256 FROM files"))

    assert refreshed.reclassified == 2
    assert {row["file_type"] for row in inventory} == {"PROTECTED_BUNDLE_ASSET"}
    assert {row["sha256"] for row in inventory} == {"persisted-hash"}


def test_static_website_and_package_project_assets_are_bundle_protected(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    source = tmp_path / "source"
    static_asset = source / "static-website" / "images" / "foo.png"
    package_asset = source / "web-app" / "public" / "assets" / "logo.png"
    static_asset.parent.mkdir(parents=True)
    package_asset.parent.mkdir(parents=True)
    static_asset.write_bytes(b"static")
    package_asset.write_bytes(b"package")
    (source / "web-app" / "package.json").write_text("{}")

    scan = Scanner(settings, database).scan([source])
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = list(
        database.rows("SELECT operation, category FROM plans WHERE plan_id=?", (plan.id,))
    )

    assert rows
    assert {row["operation"] for row in rows} == {"SKIP_BUNDLE"}
    assert {row["category"] for row in rows} == {"00_PARA_REVISAR"}


def test_default_excluded_directories_and_system_file_are_audited(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    for directory in ("node_modules", ".git", ".venv", "__pycache__"):
        target = source / directory
        target.mkdir(parents=True, exist_ok=True)
        (target / "file.txt").write_text("ignored")
    source.mkdir(exist_ok=True)
    (source / ".DS_Store").write_text("ignored")

    summary = Scanner(settings, database).scan([source])
    reasons = {row["reason"] for row in database.rows("SELECT reason FROM ignored")}

    assert summary.excluded_directories == 4
    assert summary.ignored_files == 1
    assert reasons == {"excluded_directory_name", "system_metadata_file"}


def test_classifier_and_fingerprint_are_deterministic() -> None:
    first = Classifier()
    second = Classifier()
    path = Path("/fictional/photos/IMG_1234.JPG")

    assert first.fingerprint == second.fingerprint
    assert first.classify(path, "PHOTO", None) == second.classify(path, "PHOTO", None)
