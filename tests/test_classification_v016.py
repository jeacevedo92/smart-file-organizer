from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.metadata.extractor import file_type_for


def classify(filename: str):
    path = Path("/fictional/DOCUMENTOS") / filename
    return Classifier().classify(path, file_type_for(path.suffix.lower()), None)


@pytest.mark.parametrize("filename", ["tarjeta_profesional.pdf", "tarjeta profesional.pdf"])
def test_professional_card_routes_to_copnia(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "04_PROFESIONALES/COPNIA"
    assert result.confidence >= 0.98


@pytest.mark.parametrize("filename", ["tarjeta.pdf", "profesional.pdf", "tarjetahabiente.pdf"])
def test_professional_card_generic_or_partial_words_do_not_match(filename: str) -> None:
    assert classify(filename).category == "00_PARA_REVISAR"


@pytest.mark.parametrize(
    "filename",
    [
        "CertificadoCesantias.pdf",
        "cesantías.pdf",
        "certificado de cesantias.pdf",
    ],
)
def test_severance_fund_documents_route_to_pensions(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones"
    assert result.confidence >= 0.98


@pytest.mark.parametrize(
    "filename",
    ["CertificadoLaboralSqa.pdf", "CertificadoLaboralDevco.pdf", "CERTIFICADOLABORAL.pdf"],
)
def test_compact_laboral_certificate_prefix(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "03_LABORALES/Certificados_Laborales"
    assert result.confidence >= 0.98


@pytest.mark.parametrize(
    "filename",
    [
        "NoEsCertificadoLaboralSqa.pdf",
        "precertificadolaboral.pdf",
        "certificadolaboralmente.pdf",
    ],
)
def test_compact_laboral_signal_does_not_match_inside_other_words(filename: str) -> None:
    assert classify(filename).category == "00_PARA_REVISAR"


@pytest.mark.parametrize(
    "filename", ["Arquitectura_Software.pdf", "arquitectura de software.pdf"]
)
def test_software_architecture_routes_to_specific_study_category(filename: str) -> None:
    result = classify(filename)

    assert result.category == "02_ESTUDIO_Y_FORMACION"
    assert result.subcategory == "Arquitectura_Software"


@pytest.mark.parametrize("filename", ["software.pdf", "arquitectura.pdf"])
def test_software_architecture_requires_the_complete_phrase(filename: str) -> None:
    assert classify(filename).category == "00_PARA_REVISAR"


def test_laboral_certificates_zip_remains_in_review() -> None:
    result = classify("certificados_laborales.zip")

    assert result.category == "00_PARA_REVISAR"


@pytest.mark.parametrize(
    ("filename", "category", "subcategory"),
    [
        (
            "Certificado_EPS.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud",
        ),
        (
            "Certificado_colfondos.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
        ),
        (
            "AWS Certified Cloud Practitioner certificate.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "04_PROFESIONALES/Certificaciones/AWS",
        ),
        (
            "cédula_jhon.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "01_IDENTIFICACION/Cedula",
        ),
        (
            "diploma pregrado.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "02_ESTUDIOS_Y_TITULOS/Pregrado",
        ),
        (
            "diploma tecnología.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "02_ESTUDIOS_Y_TITULOS/Tecnologia",
        ),
        (
            "acta de grado colegio.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "02_ESTUDIOS_Y_TITULOS/Colegio",
        ),
        (
            "certificado laboral estándar.pdf",
            "01_DOCUMENTOS_PERSONALES",
            "03_LABORALES/Certificados_Laborales",
        ),
    ],
)
def test_v016_preserves_required_classification_regressions(
    filename: str, category: str, subcategory: str
) -> None:
    result = classify(filename)

    assert result.category == category
    assert result.subcategory == subcategory
