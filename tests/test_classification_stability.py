from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.duplicates import DuplicateFinder
from smart_file_organizer.metadata.extractor import MetadataExtractor, file_type_for
from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner

PERSONAL = Path("/fictional/01_DOCUMENTOS_PERSONALES")


class NoExif:
    calls = 0
    process_starts = 0
    failures = 0

    def extract(self, path):
        self.calls += 1
        return {}, "ExifTool is unavailable"

    def close(self):
        pass


@pytest.mark.parametrize(
    ("relative", "subcategory"),
    [
        (
            "03_LABORALES/Certificados_Laborales/devco.png",
            "03_LABORALES/Certificados_Laborales",
        ),
        ("99_PARA_REVISAR/foto.jpeg", "99_PARA_REVISAR"),
        ("99_PARA_REVISAR/casa/cocina.jpeg", "99_PARA_REVISAR/casa"),
    ],
)
def test_canonical_personal_folder_context_is_sticky(
    relative: str, subcategory: str
) -> None:
    path = PERSONAL / relative
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory
    assert result.confidence == 0.99


@pytest.mark.parametrize("filename", ["agua.jpg", "energía.jpg"])
def test_numbered_personal_context_routes_utilities(filename: str) -> None:
    result = Classifier().classify(PERSONAL / filename, "PHOTO", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "06_SERVICIOS_Y_RESIDENCIA"


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("acta grado.jpg", "02_ESTUDIOS_Y_TITULOS/Otros"),
        ("acta de grado (2).jpg", "02_ESTUDIOS_Y_TITULOS/Otros"),
        ("ActaDeGrado_123.pdf", "02_ESTUDIOS_Y_TITULOS/Otros"),
        ("acta grado bachiller.jpg", "02_ESTUDIOS_Y_TITULOS/Colegio"),
        ("acta grado tecnologo.jpg", "02_ESTUDIOS_Y_TITULOS/Tecnologia"),
        ("acta grado profesional.jpg", "02_ESTUDIOS_Y_TITULOS/Pregrado"),
        ("acta grado maestria.jpg", "02_ESTUDIOS_Y_TITULOS/Posgrado"),
    ],
)
def test_personal_degree_records_override_photo(filename: str, subcategory: str) -> None:
    path = PERSONAL / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory


def test_personal_letter_image_routes_to_conservative_letters_folder() -> None:
    result = Classifier().classify(PERSONAL / "carta jhon edinson acevedo.jpg", "PHOTO", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "08_TRAMITES/Cartas"


@pytest.mark.parametrize("filename", ["HistoriaLaboral.pdf", "Historia Laboral.pdf"])
def test_work_history_is_a_strong_personal_document(filename: str) -> None:
    result = Classifier().classify(Path("/fictional") / filename, "DOCUMENT", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "03_LABORALES/Otros"
    assert result.confidence >= 0.97


@pytest.mark.parametrize(
    "filename",
    ["CertificadoAfiliacionPensionesObligatorias.pdf", "Certificado Protección.pdf"],
)
def test_pension_affiliation_certificates_require_personal_context(filename: str) -> None:
    result = Classifier().classify(PERSONAL / filename, "DOCUMENT", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones"


@pytest.mark.parametrize("filename", ["acta exclucion vacunas.jpg", "actaExclusion.pdf"])
def test_exclusion_records_do_not_become_photos(filename: str) -> None:
    path = PERSONAL / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "08_TRAMITES"


@pytest.mark.parametrize(
    "filename",
    [
        "Certificado informatica basica.pdf",
        "certificado MEI.pdf",
        "CERTIFICADO SISTEMAS AUTOMATIZADOS.pdf",
        "CERTIFICADO SOPORTE VITAL PRIMEROS AUXILIOS.pdf",
        "DIPLOMA FUNDAMENTOS DE SISTEMAS AUTOMATIZADOS.pdf",
    ],
)
def test_academic_certificate_folder_uses_name_plus_context(filename: str) -> None:
    path = Path("/fictional/doc/CERTIFICADOS") / filename
    result = Classifier().classify(path, "DOCUMENT", None)

    assert result.category == "02_ESTUDIO_Y_FORMACION"
    assert result.subcategory == "Certificaciones"
    assert result.confidence >= 0.95


def test_formal_technology_diploma_remains_a_personal_degree_document() -> None:
    result = Classifier().classify(
        Path("/fictional/doc/CERTIFICADOS/DIPLOMA TECNOLOGO ELECTRICO.pdf"),
        "DOCUMENT",
        None,
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "02_ESTUDIOS_Y_TITULOS/Tecnologia"


def test_newly_copied_photo_prefers_old_modified_date_over_creation_date(setup) -> None:
    settings, database = setup
    source = settings.destination / "camera"
    source.mkdir(parents=True)
    photo = source / "old-photo.jpg"
    photo.write_bytes(b"image")
    old_timestamp = datetime(2018, 5, 6, 12, 0, tzinfo=UTC).timestamp()
    os.utime(photo, (old_timestamp, old_timestamp))
    metadata = MetadataExtractor(exiftool=NoExif(), ffprobe_available=False)

    scan = Scanner(settings, database, metadata=metadata).scan([source])
    media_date = database.scalar(
        """SELECT f.media_date FROM files f JOIN scan_run_files srf ON srf.file_id=f.id
        WHERE srf.run_id=?""",
        (scan.run_id,),
    )

    assert str(media_date).startswith("2018-05-06")


def test_review_metric_excludes_duplicates_and_already_organized(setup) -> None:
    settings, database = setup
    personal = settings.destination / "01_DOCUMENTOS_PERSONALES"
    review = personal / "99_PARA_REVISAR"
    review.mkdir(parents=True)
    (review / "foto.jpeg").write_bytes(b"same")
    (review / "sala.jpeg").write_bytes(b"same")
    (personal / "unknown.pdf").write_bytes(b"different")
    scan = Scanner(settings, database).scan([personal])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0

    plan = Planner(
        database,
        settings.destination,
        run_id=scan.run_id,
        internal_reorganize=True,
    ).build()
    operations = [
        row["operation"]
        for row in database.rows("SELECT operation FROM plans WHERE plan_id=?", (plan.id,))
    ]

    assert sorted(operations) == ["ALREADY_ORGANIZED", "EXACT_DUPLICATE", "MOVE"]
    assert plan.review == 1
    assert database.scalar(
        "SELECT review_count FROM organization_plans WHERE id=?", (plan.id,)
    ) == 1
