from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.duplicates import sha256_file
from smart_file_organizer.metadata.extractor import file_type_for
from smart_file_organizer.organizer import Planner
from smart_file_organizer.scanner import Scanner


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("Afiliacion_Salud_Sanitas.pdf", "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud"),
        ("certificado afiliación eps.pdf", "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud"),
        (
            "CertificadoAfiliacion_Colfondos.pdf",
            "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
        ),
        (
            "certificado de afiliacion Porvenir.pdf",
            "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
        ),
        (
            "Offer Letter Jhon Edinson Acevedo Rojas.pdf",
            "03_LABORALES/Ofertas_Y_Contratos",
        ),
        ("contrato de trabajo.pdf", "03_LABORALES/Ofertas_Y_Contratos"),
        (
            "FOR-SST 010_FORMATO DE AUTOINSPECCIÓN DE PUESTO DE TRABAJO.xlsx",
            "03_LABORALES/SST",
        ),
        ("CV_JHON_EDINSON_ACEVEDO_ROJAS.pdf", "05_HOJA_DE_VIDA"),
        ("CV Jhon Edinson.pdf", "05_HOJA_DE_VIDA"),
        (
            "AWS Certified Cloud Practitioner.pdf",
            "04_PROFESIONALES/Certificaciones/AWS",
        ),
        (
            "ActaDeGrado_Pregrado_Jhon_edinson_acevedo.pdf",
            "02_ESTUDIOS_Y_TITULOS/Pregrado",
        ),
    ],
)
def test_klym_strong_personal_document_signals(filename: str, subcategory: str) -> None:
    path = Path("/fictional/klym") / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory
    assert result.confidence >= 0.97


@pytest.mark.parametrize(
    "filename",
    [
        "formato general.xlsx",
        "trabajo final.xlsx",
        "formato de trabajo.xlsx",
        "archivoCV.pdf",
        "pepsico.pdf",
        "proteccion de datos.pdf",
        "contrato.pdf",
    ],
)
def test_new_rules_do_not_promote_generic_or_substring_matches(filename: str) -> None:
    path = Path("/fictional/klym") / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "00_PARA_REVISAR"


def test_aws_exam_material_still_uses_study_taxonomy() -> None:
    path = Path("/fictional/klym/AWS Certified Cloud Practitioner Exam Guide.pdf")
    result = Classifier().classify(path, "DOCUMENT", None)

    assert result.category == "02_ESTUDIO_Y_FORMACION"
    assert result.subcategory == "AWS"


def test_exact_duplicate_keeps_strong_source_classification_with_inferior_survivor(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    survivor = (
        settings.destination
        / "01_DOCUMENTOS_PERSONALES"
        / "04_PROFESIONALES"
        / "COPNIA"
        / "diploma_1143949253.pdf"
    )
    survivor.parent.mkdir(parents=True)
    survivor.write_bytes(b"same diploma")
    Scanner(settings, database).scan([settings.destination])
    database.update_hash(str(survivor.resolve()), sha256_file(survivor))

    source_root = tmp_path / "klym"
    source_root.mkdir()
    source = source_root / "diploma_pregrado_JHON_EDINSON_ACEVEDO.pdf"
    source.write_bytes(b"same diploma")
    scan = Scanner(settings, database).scan([source_root])
    database.update_hash(str(source.resolve()), sha256_file(source))

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    row = next(database.rows("SELECT * FROM plans WHERE plan_id=?", (plan.id,)))

    assert row["operation"] == "EXACT_DUPLICATE"
    assert row["canonical_destination"] == str(survivor)
    assert row["category"] == "01_DOCUMENTOS_PERSONALES"
    assert row["subcategory"] == "02_ESTUDIOS_Y_TITULOS/Pregrado"
