from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.metadata.extractor import file_type_for


def classify(filename: str, parent: str = "/fictional/sqa"):
    path = Path(parent) / filename
    return Classifier().classify(path, file_type_for(path.suffix.lower()), None)


@pytest.mark.parametrize(
    "parent",
    [
        "/fictional/sqa/documentos_ingreso",
        "/fictional/sqa/documentos ingreso",
        "/fictional/sqa/documentosingreso/nested",
    ],
)
@pytest.mark.parametrize(
    "filename",
    [
        "Carta de intension.pdf",
        "Carta de intención firmada.pdf",
        "Lista de chequeo.pdf",
        "Formato creación empleados nuevos.xlsx",
        "Autorizacion laboral.pdf",
    ],
)
def test_recognized_entry_documents_use_ingreso_context(parent: str, filename: str) -> None:
    result = classify(filename, parent)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "03_LABORALES/Ingreso"
    assert result.confidence >= 0.95


@pytest.mark.parametrize(
    "parent",
    [
        "/fictional/sqa/documentosretiro",
        "/fictional/sqa/documentos_retiro",
        "/fictional/sqa/documentos retiro/nested",
    ],
)
@pytest.mark.parametrize(
    "filename",
    [
        "Formato Entrega del Cargo.pdf",
        "entrega del cargo.docx",
        "Autorización Uso Datos Personales.pdf",
        "Autorización para tratamiento de datos personales Retirados.pdf",
    ],
)
def test_recognized_exit_documents_use_retiro_context(parent: str, filename: str) -> None:
    result = classify(filename, parent)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "03_LABORALES/Retiro"


@pytest.mark.parametrize(
    "filename",
    [
        "antecedentes policia.pdf",
        "Antecedentes Policía.pdf",
        "antecedentes judiciales.pdf",
        "certificado procuraduría.pdf",
    ],
)
def test_specific_antecedents_use_procedure_category(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "08_TRAMITES/Antecedentes"
    assert result.confidence >= 0.98


@pytest.mark.parametrize(
    "filename", ["Orden Medico Asso.pdf", "Orden Médico Asso - Bogotá SQA.pdf"]
)
def test_asso_medical_orders_are_occupational_health_documents(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "03_LABORALES/Salud_Ocupacional"


@pytest.mark.parametrize(
    "filename",
    [
        "Pensionesycesantia_CertificadoAfiliacion.pdf",
        "pensiones y cesantias certificado.pdf",
        "pension certificado cesantia.pdf",
    ],
)
def test_pension_and_severance_combinations_use_affiliation_category(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones"


def test_bank_reference_uses_financial_certificate_category() -> None:
    result = classify("T26_Referencia_Bancaria_Empleado.pdf")

    assert result.category == "06_FINANZAS"
    assert result.subcategory == "Certificados_Bancarios"


@pytest.mark.parametrize(
    "filename",
    [
        "1143949253.pdf",
        "1143949253 (1).pdf",
        "certificado_sanbuenaventura.pdf",
        "certificados_estudios.zip",
        "certificados_laborales.zip",
        "antecedentes.pdf",
        "orden medico.pdf",
        "asso.pdf",
        "referencia.pdf",
    ],
)
def test_ambiguous_names_remain_in_review(filename: str) -> None:
    assert classify(filename).category == "00_PARA_REVISAR"


def test_employment_context_does_not_classify_unrecognized_files_blindly() -> None:
    result = classify("documento desconocido.pdf", "/fictional/sqa/documentos_ingreso")

    assert result.category == "00_PARA_REVISAR"


def test_zip_keyword_is_never_automatically_classified() -> None:
    result = classify("referencia bancaria.zip", "/fictional/sqa/documentos_ingreso")

    assert result.category == "00_PARA_REVISAR"
    assert result.reasons == ["archive_requires_manual_review"]


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("CV_JHON.pdf", "05_HOJA_DE_VIDA"),
        ("cedula.pdf", "01_IDENTIFICACION/Cedula"),
        ("tarjeta_profesional.pdf", "04_PROFESIONALES/COPNIA"),
        ("diploma pregrado.pdf", "02_ESTUDIOS_Y_TITULOS/Pregrado"),
        ("certificado laboral SQA.pdf", "03_LABORALES/Certificados_Laborales"),
        ("Certificado_EPS.pdf", "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud"),
        ("firma digital.png", "08_TRAMITES/Firmas"),
        ("CertificadoCesantias.pdf", "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones"),
    ],
)
def test_specific_semantics_override_ingreso_context(filename: str, subcategory: str) -> None:
    result = classify(filename, "/fictional/sqa/documentos_ingreso")

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory


def test_aws_certificate_overrides_ingreso_context() -> None:
    result = classify(
        "AWS Certified Cloud Practitioner certificate.pdf",
        "/fictional/sqa/documentos_ingreso",
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "04_PROFESIONALES/Certificaciones/AWS"
