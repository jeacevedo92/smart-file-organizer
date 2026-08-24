from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.metadata.extractor import file_type_for
from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer import Planner


@pytest.mark.parametrize(
    ("filename", "expected_subcategory"),
    [
        ("cedula.png", "01_IDENTIFICACION/Cedula"),
        ("cedula_trasera.png", "01_IDENTIFICACION/Cedula"),
        ("cedula persona.pdf", "01_IDENTIFICACION/Cedula"),
        ("licencia_conduccion.png", "01_IDENTIFICACION/Licencia_Conduccion"),
        ("libreta_militar.png", "01_IDENTIFICACION/Libreta_Militar"),
        ("acta_de_grado_colegio.jpg", "02_ESTUDIOS_Y_TITULOS/Colegio"),
        ("acta_grado_colegio.png", "02_ESTUDIOS_Y_TITULOS/Colegio"),
        ("diploma_tecnologia.png", "02_ESTUDIOS_Y_TITULOS/Tecnologia"),
        ("DIPLOMA_TOCNOLOGIA_PERSONA.pdf", "02_ESTUDIOS_Y_TITULOS/Tecnologia"),
        ("diploma_pregrado.png", "02_ESTUDIOS_Y_TITULOS/Pregrado"),
        ("cert_laboral.png", "03_LABORALES/Certificados_Laborales"),
        ("certificado_laboral_empresa.png", "03_LABORALES/Certificados_Laborales"),
        ("CERTIFICADO LABORAL PERSONA.pdf", "03_LABORALES/Certificados_Laborales"),
        (
            "AWS Certified Cloud Practitioner certificate.pdf",
            "04_PROFESIONALES/Certificaciones/AWS",
        ),
        ("certificado_aws.png", "04_PROFESIONALES/Certificaciones/AWS"),
        ("hoja_de_vida.pdf", "05_HOJA_DE_VIDA"),
    ],
)
def test_personal_document_semantics_override_extension(
    filename: str, expected_subcategory: str
) -> None:
    path = Path("/fictional/docs_sqa") / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == expected_subcategory
    assert result.confidence >= 0.97


@pytest.mark.parametrize(
    "filename",
    ["cedula.png", "diploma_pregrado.png", "certificado_laboral.png", "certificado_aws.png"],
)
def test_semantic_document_has_precedence_over_photo(filename: str) -> None:
    result = Classifier().classify(Path("/fictional") / filename, "PHOTO", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.category != "04_FOTOS_Y_VIDEOS"


@pytest.mark.parametrize("filename", ["random_photo.jpg", "IMG_1234.JPG", "vacaciones.png"])
def test_non_document_images_remain_photos(filename: str) -> None:
    result = Classifier().classify(Path("/fictional/photos") / filename, "PHOTO", None)

    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.confidence == 1.0


@pytest.mark.parametrize(
    ("filename", "expected_subcategory"),
    [
        ("cédula-frontal.jpeg", "01_IDENTIFICACION/Cedula"),
        ("diploma_maestría.tiff", "02_ESTUDIOS_Y_TITULOS/Posgrado"),
        ("carta_laboral_empresa.pdf", "03_LABORALES/Cartas"),
        ("registro_COPNIA.pdf", "04_PROFESIONALES/COPNIA"),
        ("currículum vitae.docx", "05_HOJA_DE_VIDA"),
        ("servicios_públicos.jpg", "06_SERVICIOS_Y_RESIDENCIA"),
        ("factura_energía.png", "06_SERVICIOS_Y_RESIDENCIA"),
        ("póliza_vehiculo.pdf", "07_SEGUROS_Y_POLIZAS"),
        ("solicitud_tramite_administrativo.pdf", "08_TRAMITES"),
    ],
)
def test_additional_personal_document_categories_and_normalization(
    filename: str, expected_subcategory: str
) -> None:
    path = Path("/fictional") / filename
    result = Classifier().classify(path, file_type_for(path.suffix.lower()), None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == expected_subcategory
    assert result.confidence >= 0.97


def test_matching_is_conservative_without_fuzzy_substrings() -> None:
    near_match = Classifier().classify(Path("/fictional/cedulario.png"), "PHOTO", None)
    weak_utility = Classifier().classify(Path("/fictional/energia.png"), "PHOTO", None)
    weak_insurance = Classifier().classify(Path("/fictional/seguro.png"), "PHOTO", None)

    assert near_match.category == "00_PARA_REVISAR"
    assert weak_utility.category == "00_PARA_REVISAR"
    assert weak_insurance.category == "00_PARA_REVISAR"


def test_aws_exam_guide_remains_study_material() -> None:
    result = Classifier().classify(
        Path("/fictional/docs_sqa/AWS-Certified-Cloud-Practitioner_Exam-Guide.pdf"),
        "DOCUMENT",
        None,
    )

    assert result.category == "02_ESTUDIO_Y_FORMACION"
    assert result.subcategory == "AWS"


def test_ambiguous_diploma_is_not_assumed_to_be_pregrado() -> None:
    outside = Classifier().classify(Path("/fictional/diploma_123456.pdf"), "DOCUMENT", None)
    contextual = Classifier().classify(
        Path("/fictional/docs_sqa/diploma_123456.pdf"), "DOCUMENT", None
    )

    assert outside.category == "00_PARA_REVISAR"
    assert contextual.category == "01_DOCUMENTOS_PERSONALES"
    assert contextual.subcategory == "99_PARA_REVISAR"


def test_personal_source_context_does_not_invent_a_specific_subcategory() -> None:
    result = Classifier().classify(
        Path("/fictional/Documentos Personales/archivo123.pdf"), "DOCUMENT", None
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "99_PARA_REVISAR"
    assert result.reasons == ["source_directory=Documentos Personales"]


def test_custom_personal_rules_extend_builtins() -> None:
    classifier = Classifier(personal_document_rules={"08_TRAMITES": ["apostilla"]})

    custom = classifier.classify(Path("/fictional/apostilla.pdf"), "DOCUMENT", None)
    built_in = classifier.classify(Path("/fictional/cedula.png"), "PHOTO", None)
    aws_study = classifier.classify(Path("/fictional/aws-exam-guide.pdf"), "DOCUMENT", None)

    assert (custom.category, custom.subcategory) == (
        "01_DOCUMENTOS_PERSONALES",
        "08_TRAMITES",
    )
    assert built_in.subcategory == "01_IDENTIFICACION/Cedula"
    assert aws_study.category == "02_ESTUDIO_Y_FORMACION"


def test_planner_preserves_semantic_subcategory_paths(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "fictional_docs"
    source.mkdir()
    expected = {
        "cedula.png": "01_IDENTIFICACION/Cedula",
        "acta_grado_colegio.jpg": "02_ESTUDIOS_Y_TITULOS/Colegio",
        "certificado_laboral.png": "03_LABORALES/Certificados_Laborales",
        "certificado_aws.png": "04_PROFESIONALES/Certificaciones/AWS",
    }
    classifier = Classifier()
    for filename, subcategory in expected.items():
        path = source / filename
        path.write_bytes(b"fictional")
        classification = classifier.classify(path, file_type_for(path.suffix.lower()), None)
        assert classification.subcategory == subcategory
        stat = path.stat()
        database.upsert_file(
            FileRecord(
                path,
                path.name,
                path.suffix.lower(),
                None,
                stat.st_size,
                None,
                None,
                None,
                file_type_for(path.suffix.lower()),
                category=classification.category,
                subcategory=classification.subcategory,
                classification_confidence=classification.confidence,
                mtime_ns=stat.st_mtime_ns,
                classification_fingerprint=classifier.fingerprint,
            )
        )

    plan = Planner(database, settings.destination, source=source).build()
    destinations = {
        Path(row["source"]).name: Path(row["destination"]).relative_to(settings.destination)
        for row in database.rows("SELECT source, destination FROM plans WHERE plan_id=?", (plan.id,))
    }

    for filename, subcategory in expected.items():
        assert destinations[filename] == Path(
            "01_DOCUMENTOS_PERSONALES", *subcategory.split("/"), filename
        )
