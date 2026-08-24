from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.classification import Classifier
from smart_file_organizer.metadata.extractor import file_type_for


def classify(filename: str, parent: str = "/fictional/klym"):
    path = Path(parent) / filename
    return Classifier().classify(path, file_type_for(path.suffix.lower()), None)


@pytest.mark.parametrize(
    "filename", ["firma.png", "firma.jpg", "firma digital.png", "firma_escaneada.jpg"]
)
def test_signature_images_are_personal_documents(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "08_TRAMITES/Firmas"
    assert result.confidence >= 0.95


def test_hv_token_is_classified_as_resume() -> None:
    result = classify("HV_JHON_EDISON_ACEVEDO.pdf")

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "05_HOJA_DE_VIDA"


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("Declaración de renta 2025.pdf", "Declaraciones_Renta"),
        ("Retención en la fuente.pdf", "Certificados_Tributarios"),
        ("Certificado ingresos y retenciones.pdf", "Certificados_Tributarios"),
        ("NomRptCertIngRet_2025.pdf", "Certificados_Tributarios"),
        ("Certificado bancario.pdf", "Certificados_Bancarios"),
        ("Certificación bancaria Banco de Bogotá.pdf", "Certificados_Bancarios"),
        ("Banco_Bogota.pdf", "Certificados_Bancarios"),
    ],
)
def test_specific_financial_documents(filename: str, subcategory: str) -> None:
    result = classify(filename)

    assert result.category == "06_FINANZAS"
    assert result.subcategory == subcategory
    assert result.confidence >= 0.90


@pytest.mark.parametrize(
    "filename",
    ["1Password Emergency Kit.pdf", "Emergency Kit de 1Password.pdf"],
)
def test_password_manager_emergency_kits(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "09_SEGURIDAD_DIGITAL/Password_Manager"
    assert result.reasons == ["semantic_match=1password"]


@pytest.mark.parametrize(
    "filename",
    [
        "github-recovery-codes.txt",
        "gitlab recovery codes.txt",
        "carta-backup-codes.txt",
        "backup_codes_github.txt",
    ],
)
def test_recovery_code_filenames(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "09_SEGURIDAD_DIGITAL/Recovery_Codes"
    assert all("github" not in reason and "gitlab" not in reason for reason in result.reasons)


@pytest.mark.parametrize("filename", ["Certificado Trámite de Subsidio.pdf", "certificado subsidio.pdf"])
def test_subsidy_procedure_documents(filename: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "08_TRAMITES/Subsidios"


def test_ambiguous_affiliation_certificate_is_not_assumed_to_be_pension() -> None:
    result = classify("pass_Certificado_Afiliacion_E_123.pdf")

    assert result.category == "00_PARA_REVISAR"
    assert result.subcategory == ""


def test_ambiguous_affiliation_in_personal_tree_stays_in_personal_review() -> None:
    result = classify(
        "pass_Certificado_Afiliacion_E_123.pdf",
        "/fictional/01_DOCUMENTOS_PERSONALES/incoming",
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "99_PARA_REVISAR"


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        (
            "CertificadoAfiliacion_Colfondos.pdf",
            "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
        ),
        ("Afiliacion_Salud_Sanitas.pdf", "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud"),
        ("certificado afiliacion EPS.pdf", "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud"),
    ],
)
def test_specific_affiliation_signals_remain_classified(filename: str, subcategory: str) -> None:
    result = classify(filename)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory


@pytest.mark.parametrize(
    "filename",
    [
        "firmamento.png",
        "archivoHV.pdf",
        "hvac.pdf",
        "declaracion.pdf",
        "certificado.pdf",
        "banco.pdf",
        "backup strategy.txt",
        "recovery plan.txt",
        "Emergency Kit.pdf",
        "Avianca Confirmación.pdf",
        "Untitled document.pdf",
        "Autorizacion.pdf",
        "USB_MATRICUL_123.pdf",
    ],
)
def test_generic_or_partial_signals_are_not_promoted(filename: str) -> None:
    result = classify(filename)

    assert result.category == "00_PARA_REVISAR"


def test_unrelated_file_in_rose_folder_remains_in_review() -> None:
    result = classify("archivo.pdf", "/fictional/klym/rose-jaramillomora")

    assert result.category == "00_PARA_REVISAR"


def test_signature_signal_comes_from_filename_not_parent_folder() -> None:
    result = classify("portrait.png", "/fictional/firma")

    assert result.category == "00_PARA_REVISAR"


def test_canonical_digital_security_folder_is_sticky() -> None:
    result = classify(
        "renamed.txt",
        "/fictional/01_DOCUMENTOS_PERSONALES/09_SEGURIDAD_DIGITAL/Recovery_Codes",
    )

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == "09_SEGURIDAD_DIGITAL/Recovery_Codes"
