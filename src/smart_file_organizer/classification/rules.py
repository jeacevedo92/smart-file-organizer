from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from ..models import Classification

CLASSIFIER_RULES_VERSION = "14"
ARCHIVE_EXTENSIONS = {
    ".zip",
    ".7z",
    ".rar",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".tgz",
    ".tbz2",
}
INSTALLER_EXTENSIONS = {".dmg": "DMG", ".pkg": "PKG"}
PHOTO_CONTEXT_NAMES = {
    "photos",
    "photo",
    "fotos",
    "foto",
    "camera",
    "camara",
    "dcim",
    "pictures",
    "images",
    "imagenes",
    "imagenes personales",
    "whatsapp images",
}
PERSONAL_DOCUMENT_CATEGORY = "01_DOCUMENTOS_PERSONALES"
PERSONAL_DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".jpg",
    ".jpeg",
    ".png",
    ".heic",
    ".tif",
    ".tiff",
}

CANONICAL_PERSONAL_SUBCATEGORIES = {
    "01 identificacion",
    "02 estudios y titulos",
    "03 laborales",
    "04 profesionales",
    "05 hoja de vida",
    "06 servicios y residencia",
    "07 seguros y polizas",
    "08 tramites",
    "09 seguridad digital",
    "99 para revisar",
}

DEFAULT_RULES: dict[str, dict[str, list[str]]] = {
    "02_ESTUDIO_Y_FORMACION": {
        "AWS": [
            "aws",
            "amazon web services",
            "saa-c03",
            "solutions architect",
            "cloud practitioner",
            "ec2",
            "s3",
            "vpc",
            "iam",
            "cloudformation",
        ],
        "DevOps/Kubernetes": ["kubernetes", "k8s", "helm"],
        "DevOps/Docker": ["docker"],
        "DevOps/Terraform": ["terraform"],
        "DevOps/Packer": ["packer"],
        "DevOps/GitHub_Actions": ["github actions"],
        "DevOps": ["devops", "gitlab ci", "jenkins", "ansible"],
        "Arquitectura_Software": [
            "arquitectura software",
            "arquitectura de software",
        ],
    },
    "06_FINANZAS": {
        "Declaraciones_Renta": ["declaracion de renta"],
        "Certificados_Tributarios": [
            "certificado tributario",
            "retencion en la fuente",
            "certificado ingresos y retenciones",
            "nomrptcertingret",
        ],
        "Certificados_Bancarios": [
            "certificado bancario",
            "certificacion bancaria",
            "referencia bancaria",
            "banco bogota",
            "banco de bogota",
        ],
        "Facturas": ["factura", "invoice"],
        "Extractos": ["extracto", "statement"],
        "Impuestos": ["impuesto", "tax"],
        "Otros": ["pago", "recibo", "payment", "receipt"],
    },
}

DEFAULT_SOURCE_CONTEXT_RULES: dict[str, list[str]] = {
    "11_LIBROS_Y_BIBLIOTECA": [
        "books",
        "book",
        "libros",
        "ebooks",
        "biblioteca",
        "library",
    ],
    PERSONAL_DOCUMENT_CATEGORY: [
        "01_DOCUMENTOS_PERSONALES",
        "docs_sqa",
        "documentos_personales",
        "documentospersonales",
        "documentos personales",
    ],
}

# Each configured phrase is a strong exact semantic phrase after normalization. Complex rules
# requiring combinations (for example diploma + education level) are implemented separately.
DEFAULT_PERSONAL_DOCUMENT_RULES: dict[str, list[str]] = {
    "01_IDENTIFICACION/Cedula": [
        "cedula",
        "documento identidad",
        "documento de identidad",
        "doc identidad",
    ],
    "01_IDENTIFICACION/Licencia_Conduccion": ["licencia conduccion"],
    "01_IDENTIFICACION/Libreta_Militar": ["libreta militar"],
    "03_LABORALES/Certificados_Laborales": [
        "cert laboral",
        "certificado laboral",
        "certificacion laboral",
    ],
    "04_PROFESIONALES/COPNIA": [
        "copnia",
        "tarjeta profesional",
        "tarjetaprofesional",
    ],
    "05_HOJA_DE_VIDA": [
        "hoja de vida",
        "curriculum vitae",
        "curriculum",
        "cv",
        "hv",
        "hdv",
    ],
    "02_ESTUDIOS_Y_TITULOS/Otros": ["icfes"],
}


def normalized(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_value.casefold()).strip()


def contains_phrase(text: str, phrase: str) -> bool:
    expected = normalized(phrase)
    return bool(expected) and f" {expected} " in f" {text} "


def first_phrase(text: str, phrases: list[str] | tuple[str, ...]) -> str | None:
    return next((phrase for phrase in phrases if contains_phrase(text, phrase)), None)


class Classifier:
    def __init__(
        self,
        threshold: float = 0.90,
        custom_rules: dict[str, Any] | None = None,
        source_context_rules: dict[str, list[str]] | None = None,
        personal_document_rules: dict[str, list[str]] | None = None,
    ):
        self.threshold = threshold
        self.rules = self._merged_rules(DEFAULT_RULES, custom_rules or {})
        self.source_context_rules = self._merged_phrase_rules(
            DEFAULT_SOURCE_CONTEXT_RULES, source_context_rules or {}
        )
        self.personal_document_rules = self._merged_phrase_rules(
            DEFAULT_PERSONAL_DOCUMENT_RULES, personal_document_rules or {}
        )
        fingerprint_payload = {
            "classifier_rules_version": CLASSIFIER_RULES_VERSION,
            "confidence_threshold": self.threshold,
            "rules": [
                (category, list(subcategories.items()))
                for category, subcategories in self.rules.items()
            ],
            "source_context_rules": list(self.source_context_rules.items()),
            "personal_document_rules": list(self.personal_document_rules.items()),
        }
        serialized = json.dumps(
            fingerprint_payload, ensure_ascii=True, separators=(",", ":")
        ).encode()
        self.fingerprint = hashlib.sha256(serialized).hexdigest()

    @staticmethod
    def _merged_rules(
        built_in: dict[str, dict[str, list[str]]], custom: dict[str, Any]
    ) -> dict[str, dict[str, list[str]]]:
        merged = {
            category: {subcategory: list(keywords) for subcategory, keywords in groups.items()}
            for category, groups in built_in.items()
        }
        for category, groups in custom.items():
            target_groups = merged.setdefault(category, {})
            for subcategory, keywords in groups.items():
                existing = target_groups.setdefault(subcategory, [])
                Classifier._extend_unique(existing, keywords)
        return merged

    @staticmethod
    def _merged_phrase_rules(
        built_in: dict[str, list[str]], custom: dict[str, list[str]]
    ) -> dict[str, list[str]]:
        merged = {key: list(phrases) for key, phrases in built_in.items()}
        for key, phrases in custom.items():
            Classifier._extend_unique(merged.setdefault(key, []), phrases)
        return merged

    @staticmethod
    def _extend_unique(existing: list[str], additions: list[str]) -> None:
        known = {normalized(value) for value in existing}
        for value in additions:
            normalized_value = normalized(value)
            if normalized_value not in known:
                existing.append(value)
                known.add(normalized_value)

    def classify(
        self,
        path: Path,
        file_type: str,
        media_date: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> Classification:
        extension = path.suffix.lower()
        if extension in ARCHIVE_EXTENSIONS:
            return Classification(
                "00_PARA_REVISAR",
                confidence=0.0,
                reasons=["archive_requires_manual_review"],
            )
        installer = INSTALLER_EXTENSIONS.get(extension)
        if installer:
            return Classification(
                "10_SOFTWARE_E_INSTALADORES",
                f"macOS/{installer}",
                0.99,
                [f"installer_extension={extension}"],
            )
        semantic = self._semantic_personal_document(path)
        if semantic is not None:
            return semantic
        diagram = self._technical_diagram(path)
        if diagram is not None:
            return diagram
        screenshot = self._screenshot(path, file_type)
        if screenshot is not None:
            return screenshot
        security = self._security_filename(path)
        if security is not None:
            return security
        technology = self._technology_document(path, file_type)
        if technology is not None:
            return technology
        specialized = self._specialized_rule(path, file_type)
        if specialized is not None:
            return specialized
        academic_certificate = self._academic_certificate(path)
        if academic_certificate is not None:
            return academic_certificate
        canonical_context = self._canonical_personal_context(path)
        if canonical_context is not None:
            return canonical_context
        employment_context = self._employment_context(path)
        if employment_context is not None:
            return employment_context
        personal_media = self._personal_media(path, file_type, metadata or {})
        if personal_media is not None:
            return personal_media
        source_context = self._source_context(path, file_type)
        if source_context is not None:
            return source_context
        if file_type == "BOOK":
            return Classification(
                "11_LIBROS_Y_BIBLIOTECA",
                confidence=0.98,
                reasons=[f"extension={path.suffix.lower()}"],
            )
        return Classification(
            "00_PARA_REVISAR", confidence=0.0, reasons=["no_high_confidence_rule"]
        )

    @staticmethod
    def _technical_diagram(path: Path) -> Classification | None:
        text = normalized(str(path))
        filename = path.name.casefold()
        compact_filename = re.sub(r"[^a-z0-9]+", "", normalized(path.stem))
        extension = path.suffix.lower()
        diagram_signal = (
            ".drawio" in filename
            or extension == ".vsdx"
            or first_phrase(text, ("c4model", "diagrama", "daigrama", "diagram"))
        )
        strong_image_signal = extension in {".png", ".jpg", ".jpeg"} and first_phrase(
            text,
            (
                "networking",
                "microservices",
                "microservicios",
                "versionamiento",
                "pipeline",
                "openshift",
                "kubernetes",
                "c4model",
            ),
        )
        if not diagram_signal and not strong_image_signal:
            return None
        if first_phrase(text, ("networking", "network", "redes")):
            subcategory = "Diagramas/Networking"
        elif first_phrase(
            text, ("versionamiento", "pipeline", "openshift", "kubernetes")
        ) or any(signal in compact_filename for signal in ("openshift", "kubernetes")):
            subcategory = "Diagramas/DevOps"
        elif first_phrase(
            text,
            (
                "architecture",
                "arquitectura",
                "c4model",
                "microservices",
                "microservicios",
                "adapter pattern",
            ),
        ):
            subcategory = "Diagramas/Arquitectura"
        else:
            subcategory = "Diagramas/Otros"
        return Classification(
            "03_TECNOLOGIA",
            subcategory,
            0.99,
            ["structural_signal=technical_diagram"],
        )

    @staticmethod
    def _screenshot(path: Path, file_type: str) -> Classification | None:
        if file_type != "PHOTO":
            return None
        filename = normalized(path.stem)
        if not re.match(r"^(captura de pantalla|screenshot|screen shot)(?: |$)", filename):
            return None
        return Classification(
            "04_FOTOS_Y_VIDEOS",
            "Capturas_Pantalla",
            0.99,
            ["filename_pattern=screenshot"],
        )

    @staticmethod
    def _security_filename(path: Path) -> Classification | None:
        text = normalized(str(path))
        extension = path.suffix.lower()
        cloud_signal = first_phrase(
            text,
            ("aws access credentials", "cloud credentials", "cloud account credentials"),
        )
        if cloud_signal:
            return Classification(
                PERSONAL_DOCUMENT_CATEGORY,
                "09_SEGURIDAD_DIGITAL/Cloud_Accounts",
                0.99,
                [f"semantic_match={normalized(cloud_signal)}"],
            )
        if extension == ".csv" and contains_phrase(text, "credentials"):
            return Classification(
                PERSONAL_DOCUMENT_CATEGORY,
                "09_SEGURIDAD_DIGITAL/Keys_Credentials",
                0.98,
                ["semantic_match=credentials_filename"],
            )
        if extension in {".pem", ".ppk"} and first_phrase(
            text, ("credential", "credentials", "ssh", "private key", "clave", "aws", "cloud")
        ):
            return Classification(
                PERSONAL_DOCUMENT_CATEGORY,
                "09_SEGURIDAD_DIGITAL/Keys_Credentials",
                0.98,
                ["semantic_match=key_extension+credential_context"],
            )
        return None

    @staticmethod
    def _technology_document(path: Path, file_type: str) -> Classification | None:
        if file_type != "DOCUMENT":
            return None
        text = normalized(str(path))
        if first_phrase(text, ("ci cd", "devsecops", "pruebas continuas")):
            subcategory = "DevOps/CI_CD"
        elif first_phrase(text, ("automatizacion", "automatization")):
            subcategory = "DevOps/Automatizacion"
        elif first_phrase(text, ("openshift", "linea base openshift")):
            subcategory = "DevOps/Plataforma"
        elif first_phrase(
            text,
            (
                "marco herramental",
                "politica versionamiento",
                "propuesta repositorio",
                "playbook devops",
                "playbook devsecops",
            ),
        ):
            subcategory = "DevOps"
        else:
            return None
        return Classification(
            "03_TECNOLOGIA",
            subcategory,
            0.97,
            ["semantic_match=technical_document"],
        )

    @staticmethod
    def _personal_media(
        path: Path, file_type: str, metadata: dict[str, Any]
    ) -> Classification | None:
        if file_type not in {"PHOTO", "VIDEO"}:
            return None
        camera_fields = (
            "DateTimeOriginal",
            "CreateDate",
            "MediaCreateDate",
            "Make",
            "Model",
            "GPSDateTime",
        )
        evidence = [field for field in camera_fields if metadata.get(field)]
        if file_type == "VIDEO":
            tags = (metadata.get("format") or {}).get("tags") or {}
            if tags.get("creation_time"):
                evidence.append("creation_time")
        if evidence:
            return Classification(
                "04_FOTOS_Y_VIDEOS",
                confidence=0.99,
                reasons=[f"media_metadata={','.join(evidence)}"],
            )
        filename = normalized(path.stem)
        if re.match(r"^(img|dsc|vid) \d+", filename) or re.match(r"^pxl \d+", filename):
            return Classification(
                "04_FOTOS_Y_VIDEOS", confidence=1.0, reasons=["filename_pattern=camera"]
            )
        if re.match(r"^photoroom \d+", filename):
            return Classification(
                "04_FOTOS_Y_VIDEOS", confidence=0.96, reasons=["filename_pattern=photoroom"]
            )
        if re.match(r"^whatsapp (image|video) \d{4} \d{2} \d{2}(?: |$)", filename):
            return Classification(
                "04_FOTOS_Y_VIDEOS", confidence=0.96, reasons=["filename_pattern=whatsapp_media"]
            )
        context = next(
            (parent.name for parent in path.parents if normalized(parent.name) in PHOTO_CONTEXT_NAMES),
            None,
        )
        if context:
            return Classification(
                "04_FOTOS_Y_VIDEOS",
                confidence=1.0,
                reasons=[f"photo_directory={context}"],
            )
        return None

    def _semantic_personal_document(self, path: Path) -> Classification | None:
        suffix = path.suffix.lower()
        if suffix not in PERSONAL_DOCUMENT_EXTENSIONS and suffix != ".txt":
            return None
        text = normalized(str(path))
        filename_text = normalized(path.stem)

        signature = first_phrase(filename_text, ("firma digital", "firma escaneada", "firma"))
        if signature and suffix in PERSONAL_DOCUMENT_EXTENSIONS:
            return self._personal(
                "08_TRAMITES/Firmas",
                0.98,
                f"semantic_match={normalized(signature)}",
            )

        recovery_codes = first_phrase(text, ("recovery codes", "backup codes"))
        if recovery_codes:
            return self._personal(
                "09_SEGURIDAD_DIGITAL/Recovery_Codes",
                0.99,
                f"semantic_match={normalized(recovery_codes)}",
            )

        if contains_phrase(text, "1password"):
            return self._personal(
                "09_SEGURIDAD_DIGITAL/Password_Manager",
                0.99,
                "semantic_match=1password",
            )

        # Text files retain their historical classification unless their filename/path carries
        # one of the explicit digital-security signals above. Their contents are never inspected.
        if suffix == ".txt":
            return None

        subsidy = first_phrase(
            text,
            ("tramite de subsidio", "certificado subsidio"),
        )
        if subsidy:
            return self._personal(
                "08_TRAMITES/Subsidios",
                0.98,
                f"semantic_match={normalized(subsidy)}",
            )

        antecedent = first_phrase(
            text,
            (
                "antecedentes policia",
                "antecedentes judiciales",
                "certificado procuraduria",
            ),
        )
        if antecedent:
            return self._personal(
                "08_TRAMITES/Antecedentes",
                0.98,
                f"semantic_match={normalized(antecedent)}",
            )

        if contains_phrase(text, "asso") and contains_phrase(text, "orden medico"):
            return self._personal(
                "03_LABORALES/Salud_Ocupacional",
                0.98,
                "semantic_match=orden medico+asso",
            )

        # AWS certificates are earned professional documents. Exam/study material deliberately
        # falls through to the specialized AWS study rule instead.
        if contains_phrase(text, "aws"):
            certificate = first_phrase(
                text,
                ("certificate", "certified", "certificado", "certificacion"),
            )
            study = first_phrase(
                text,
                (
                    "exam guide",
                    "guia examen",
                    "guia de examen",
                    "study guide",
                    "curso",
                    "material estudio",
                    "material de estudio",
                ),
            )
            if certificate and not study:
                return self._personal(
                    "04_PROFESIONALES/Certificaciones/AWS",
                    0.99,
                    f"semantic_match=aws+{normalized(certificate)}",
                )

        health_affiliation = first_phrase(
            text,
            (
                "afiliacion salud",
                "afiliacion a salud",
                "certificado afiliacion eps",
                "certificado de afiliacion eps",
                "eps",
                "sanitas",
            ),
        )
        if health_affiliation:
            return self._personal(
                "07_SEGUROS_Y_POLIZAS/Afiliaciones_Salud",
                0.98,
                f"semantic_match={normalized(health_affiliation)}",
            )

        pension_affiliation = first_phrase(
            text,
            (
                "colfondos",
                "porvenir",
                "colpensiones",
                "pension",
                "pensiones",
                "cesantias",
                "certificado cesantias",
                "certificado de cesantias",
                "certificadocesantias",
                "pensionesycesantia",
                "pensionesycesantias",
            ),
        )
        pension_and_severance = first_phrase(text, ("pension", "pensiones")) and first_phrase(
            text, ("cesantia", "cesantias")
        )
        if pension_affiliation or pension_and_severance:
            pension_reason = normalized(pension_affiliation) if pension_affiliation else "pension+cesantia"
            return self._personal(
                "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
                0.98,
                f"semantic_match={pension_reason}",
            )

        if contains_phrase(text, "proteccion") and first_phrase(
            text, ("certificado", "certificacion", "afiliacion")
        ):
            return self._personal(
                "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
                0.98,
                "semantic_match=proteccion+certificate_or_affiliation",
            )

        employment_offer = first_phrase(
            text,
            (
                "offer letter",
                "oferta laboral",
                "carta oferta",
                "contrato laboral",
                "contrato de trabajo",
            ),
        )
        if employment_offer:
            return self._personal(
                "03_LABORALES/Ofertas_Y_Contratos",
                0.98,
                f"semantic_match={normalized(employment_offer)}",
            )

        occupational_safety = first_phrase(
            text,
            (
                "sst",
                "seguridad y salud en el trabajo",
                "autoinspeccion puesto de trabajo",
                "autoinspeccion de puesto de trabajo",
            ),
        )
        if occupational_safety:
            return self._personal(
                "03_LABORALES/SST",
                0.98,
                f"semantic_match={normalized(occupational_safety)}",
            )

        # Some issuers concatenate the document type and their organization name. Keep this
        # conservative by requiring the complete compact signal at the start of the filename;
        # an occurrence embedded in an unrelated word does not qualify.
        ascii_filename = unicodedata.normalize("NFKD", path.stem).encode("ascii", "ignore").decode()
        compact_laboral = re.match(
            r"^(?i:certificadolaboral)(?:$|[A-Z0-9])", ascii_filename
        )
        if compact_laboral:
            return self._personal(
                "03_LABORALES/Certificados_Laborales",
                0.98,
                "semantic_match=certificadolaboral_prefix",
            )

        for subcategory, phrases in self.personal_document_rules.items():
            match = first_phrase(text, phrases)
            if match:
                return self._personal(
                    subcategory, 0.98, f"semantic_match={normalized(match)}"
                )

        personal_context = self._has_personal_context(path)

        exclusion_record = first_phrase(
            text,
            (
                "acta exclusion",
                "acta exclucion",
                "acta de exclusion",
                "acta de exclucion",
                "actaexclusion",
                "actaexclucion",
            ),
        )
        if exclusion_record:
            return self._personal(
                "08_TRAMITES",
                0.97,
                f"semantic_match={normalized(exclusion_record)}",
            )

        credential = first_phrase(
            text, ("acta grado", "acta de grado", "actadegrado", "diploma")
        )
        if credential:
            school = first_phrase(text, ("colegio", "bachiller"))
            if school:
                return self._personal(
                    "02_ESTUDIOS_Y_TITULOS/Colegio",
                    0.98,
                    f"semantic_match={normalized(credential)}+{normalized(school)}",
                )
            technology = first_phrase(
                text, ("tecnologia", "tecnologo", "tocnologia", "tocnologo")
            )
            if technology:
                return self._personal(
                    "02_ESTUDIOS_Y_TITULOS/Tecnologia",
                    0.98,
                    f"semantic_match={normalized(credential)}+{normalized(technology)}",
                )

        school_record = first_phrase(text, ("constancia colegio", "constacia colegio"))
        if school_record:
            return self._personal(
                "02_ESTUDIOS_Y_TITULOS/Colegio",
                0.98,
                f"semantic_match={normalized(school_record)}",
            )

        pregrado = first_phrase(
            text,
            (
                "diploma pregrado",
                "actadegrado pregrado",
                "acta grado profesional",
                "acta de grado profesional",
                "diploma profesional",
            ),
        )
        if pregrado:
            return self._personal(
                "02_ESTUDIOS_Y_TITULOS/Pregrado",
                0.98,
                f"semantic_match={normalized(pregrado)}",
            )

        posgrado = first_phrase(
            text,
            (
                "diploma posgrado",
                "acta grado posgrado",
                "acta de grado posgrado",
                "diploma maestria",
                "acta grado maestria",
                "acta de grado maestria",
                "diploma especializacion",
                "acta grado especializacion",
                "acta de grado especializacion",
            ),
        )
        if posgrado:
            return self._personal(
                "02_ESTUDIOS_Y_TITULOS/Posgrado",
                0.98,
                f"semantic_match={normalized(posgrado)}",
            )

        if credential and normalized(credential) != "diploma" and personal_context:
            return self._personal(
                "02_ESTUDIOS_Y_TITULOS/Otros",
                0.97,
                f"semantic_match={normalized(credential)}+personal_context",
            )

        if contains_phrase(text, "carta") and contains_phrase(text, "laboral"):
            return self._personal(
                "03_LABORALES/Cartas", 0.97, "semantic_match=carta+laboral"
            )
        if contains_phrase(text, "carta") and personal_context:
            return self._personal(
                "08_TRAMITES/Cartas", 0.97, "semantic_match=carta+personal_context"
            )

        work_history = first_phrase(text, ("historia laboral", "historialaboral"))
        if work_history:
            return self._personal(
                "03_LABORALES/Otros",
                0.98,
                f"semantic_match={normalized(work_history)}",
            )

        compact_pension = first_phrase(
            text,
            (
                "certificado afiliacion pensiones obligatorias",
                "certificadoafiliacionpensionesobligatorias",
            ),
        )
        if compact_pension and personal_context:
            return self._personal(
                "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
                0.98,
                f"semantic_match={normalized(compact_pension)}",
            )

        protection = first_phrase(text, ("proteccion", "pension", "fondo"))
        if (
            protection
            and personal_context
            and first_phrase(text, ("certificado", "certificacion", "constancia"))
        ):
            return self._personal(
                "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
                0.97,
                f"semantic_match=certificado+{normalized(protection)}",
            )

        if contains_phrase(text, "servicios publicos"):
            return self._personal(
                "06_SERVICIOS_Y_RESIDENCIA", 0.97, "semantic_match=servicios publicos"
            )
        utility = first_phrase(text, ("agua", "energia"))
        utility_context = first_phrase(text, ("factura", "recibo", "servicio", "contrato"))
        if utility and utility_context:
            return self._personal(
                "06_SERVICIOS_Y_RESIDENCIA",
                0.97,
                f"semantic_match={normalized(utility_context)}+{normalized(utility)}",
            )
        if utility and personal_context:
            return self._personal(
                "06_SERVICIOS_Y_RESIDENCIA",
                0.97,
                f"semantic_match={normalized(utility)}+personal_context",
            )

        if contains_phrase(text, "poliza"):
            return self._personal(
                "07_SEGUROS_Y_POLIZAS", 0.98, "semantic_match=poliza"
            )
        insurance = first_phrase(
            text,
            (
                "seguro vehiculo",
                "seguro vida",
                "seguro salud",
                "seguro hogar",
                "certificado seguro",
                "contrato seguro",
            ),
        )
        if insurance:
            return self._personal(
                "07_SEGUROS_Y_POLIZAS",
                0.97,
                f"semantic_match={normalized(insurance)}",
            )

        administrative = first_phrase(
            text,
            ("tramite administrativo", "formulario tramite", "solicitud tramite"),
        )
        if administrative:
            return self._personal(
                "08_TRAMITES", 0.97, f"semantic_match={normalized(administrative)}"
            )
        return None

    def _has_personal_context(self, path: Path) -> bool:
        configured = {
            normalized(name)
            for name in self.source_context_rules.get(PERSONAL_DOCUMENT_CATEGORY, [])
        }
        service_contexts = {
            "06 servicios y residencia",
            "servicios y residencia",
        }
        return any(
            normalized(parent.name) in configured | service_contexts for parent in path.parents
        )

    def _employment_context(self, path: Path) -> Classification | None:
        if path.suffix.lower() not in PERSONAL_DOCUMENT_EXTENSIONS:
            return None
        parent_names = {normalized(parent.name) for parent in path.parents}
        text = normalized(path.stem)

        ingreso_contexts = {"documentos ingreso", "documentosingreso"}
        if parent_names & ingreso_contexts:
            ingreso = first_phrase(
                text,
                (
                    "carta de intension",
                    "carta de intencion",
                    "lista de chequeo",
                    "formato creacion empleados nuevos",
                    "creacion empleados nuevos",
                    "autorizacion laboral",
                    "autorizacion de ingreso",
                    "autorizacion ingreso",
                    "autorizaciones",
                ),
            )
            if ingreso:
                return self._personal(
                    "03_LABORALES/Ingreso",
                    0.97,
                    f"employment_context=documentos_ingreso;semantic_match={normalized(ingreso)}",
                )

        retiro_contexts = {"documentos retiro", "documentosretiro"}
        if parent_names & retiro_contexts:
            retiro = first_phrase(
                text,
                (
                    "formato entrega del cargo",
                    "entrega del cargo",
                    "autorizacion uso datos personales",
                    "autorizacion para tratamiento de datos",
                ),
            )
            if retiro:
                return self._personal(
                    "03_LABORALES/Retiro",
                    0.97,
                    f"employment_context=documentos_retiro;semantic_match={normalized(retiro)}",
                )
        return None

    def _canonical_personal_context(self, path: Path) -> Classification | None:
        parents = list(path.parents)
        for index, parent in enumerate(parents):
            if normalized(parent.name) != normalized(PERSONAL_DOCUMENT_CATEGORY):
                continue
            descendants = list(reversed(parents[:index]))
            if not descendants:
                return None
            first = descendants[0]
            if normalized(first.name) not in CANONICAL_PERSONAL_SUBCATEGORIES:
                return None
            subcategory = "/".join(directory.name for directory in descendants)
            return self._personal(
                subcategory,
                0.99,
                f"canonical_directory={subcategory}",
            )
        return None

    @staticmethod
    def _academic_certificate(path: Path) -> Classification | None:
        if path.suffix.lower() not in PERSONAL_DOCUMENT_EXTENSIONS:
            return None
        parent_context = any(normalized(parent.name) == "certificados" for parent in path.parents)
        text = normalized(path.stem)
        document_signal = first_phrase(text, ("certificado", "certificacion", "diploma"))
        training_signal = first_phrase(
            text,
            (
                "informatica",
                "sistemas automatizados",
                "soporte vital",
                "primeros auxilios",
                "fundamentos",
                "tecnologo",
                "tecnologia",
                "electrico",
                "mei",
            ),
        )
        if not (parent_context and document_signal and training_signal):
            return None
        return Classification(
            "02_ESTUDIO_Y_FORMACION",
            "Certificaciones",
            0.96,
            [
                "source_directory=CERTIFICADOS",
                f"semantic_match={normalized(document_signal)}+{normalized(training_signal)}",
            ],
        )

    def _specialized_rule(self, path: Path, file_type: str = "DOCUMENT") -> Classification | None:
        text = normalized(str(path))
        matches: list[tuple[float, str, str, list[str]]] = []
        for category, subcategories in self.rules.items():
            if file_type in {"PHOTO", "VIDEO"} and category == "02_ESTUDIO_Y_FORMACION":
                continue
            for subcategory, keywords in subcategories.items():
                found = [keyword for keyword in keywords if contains_phrase(text, keyword)]
                if found:
                    parent_hit = any(
                        contains_phrase(normalized(parent.name), keyword)
                        for parent in path.parents
                        for keyword in found
                    )
                    specificity = 0.04 if "/" in subcategory else 0.0
                    score = min(
                        0.99,
                        0.90 + 0.03 * (len(found) - 1) + (0.03 if parent_hit else 0) + specificity,
                    )
                    reasons = [f"path_contains={keyword}" for keyword in found]
                    matches.append((score, category, subcategory, reasons))
        if not matches:
            return None
        score, category, subcategory, reasons = max(matches, key=lambda item: item[0])
        if score < self.threshold:
            return Classification(
                "00_PARA_REVISAR",
                confidence=score,
                reasons=reasons + [f"below_threshold={self.threshold}"],
            )
        return Classification(category, subcategory, score, reasons)

    def _source_context(self, path: Path, file_type: str) -> Classification | None:
        parent_names = [(parent.name, normalized(parent.name)) for parent in path.parents]
        for category, configured_names in self.source_context_rules.items():
            expected_names = {normalized(name) for name in configured_names}
            for original_name, normalized_name in parent_names:
                if normalized_name not in expected_names:
                    continue
                if category == PERSONAL_DOCUMENT_CATEGORY:
                    if path.suffix.lower() not in PERSONAL_DOCUMENT_EXTENSIONS:
                        continue
                    return Classification(
                        category,
                        "99_PARA_REVISAR",
                        0.95,
                        [f"source_directory={original_name}"],
                    )
                if file_type in {"DOCUMENT", "BOOK"}:
                    return Classification(
                        category,
                        confidence=0.97,
                        reasons=[f"source_directory={original_name}"],
                    )
        return None

    @staticmethod
    def _personal(subcategory: str, confidence: float, reason: str) -> Classification:
        return Classification(
            PERSONAL_DOCUMENT_CATEGORY,
            subcategory,
            confidence,
            [reason],
        )
