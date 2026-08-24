from pathlib import Path

from smart_file_organizer.classification import Classifier


def test_rule_classification_and_subcategory() -> None:
    result = Classifier().classify(Path("/courses/DevOps/kubernetes-notes.pdf"), "DOCUMENT", None)
    assert result.category == "02_ESTUDIO_Y_FORMACION"
    assert result.subcategory == "DevOps/Kubernetes"
    assert result.confidence >= 0.90


def test_threshold_routes_uncertain_result_to_review() -> None:
    rules = {"06_FINANZAS": {"Facturas": ["invoice"]}}
    result = Classifier(0.95, rules).classify(Path("invoice.pdf"), "DOCUMENT", None)
    assert result.category == "00_PARA_REVISAR"
    assert result.confidence == 0.90


def test_photo_is_deterministic() -> None:
    result = Classifier().classify(Path("IMG_1.JPG"), "PHOTO", "2024-01-01")
    assert result.category == "04_FOTOS_Y_VIDEOS"
    assert result.confidence == 1.0


def test_pdf_inside_books_uses_source_folder_context() -> None:
    result = Classifier().classify(
        Path("/Users/example/Documents/books/Habitos_atomicos_James_Clear.pdf"),
        "DOCUMENT",
        None,
    )
    assert result.category == "11_LIBROS_Y_BIBLIOTECA"
    assert result.confidence >= 0.95
    assert result.reasons == ["source_directory=books"]


def test_epub_inside_books_uses_source_folder_context() -> None:
    result = Classifier().classify(Path("/documents/books/novel.epub"), "BOOK", None)
    assert result.category == "11_LIBROS_Y_BIBLIOTECA"
    assert result.confidence >= 0.95
    assert result.reasons == ["source_directory=books"]


def test_pdf_outside_book_context_is_not_automatically_a_book() -> None:
    result = Classifier().classify(Path("/documents/Habitos_atomicos.pdf"), "DOCUMENT", None)
    assert result.category != "11_LIBROS_Y_BIBLIOTECA"
    assert result.category == "00_PARA_REVISAR"


def test_nested_book_folder_context_is_inherited() -> None:
    result = Classifier().classify(
        Path("/documents/books/personal-development/habits.pdf"), "DOCUMENT", None
    )
    assert result.category == "11_LIBROS_Y_BIBLIOTECA"
    assert result.reasons == ["source_directory=books"]


def test_source_folder_context_is_case_insensitive() -> None:
    result = Classifier().classify(Path("/documents/BiBliOtEcA/title.pdf"), "DOCUMENT", None)
    assert result.category == "11_LIBROS_Y_BIBLIOTECA"
    assert result.reasons == ["source_directory=BiBliOtEcA"]


def test_custom_source_context_extends_defaults_and_preserves_keyword_rules() -> None:
    classifier = Classifier(
        source_context_rules={"11_LIBROS_Y_BIBLIOTECA": ["reading-room"]}
    )
    custom = classifier.classify(Path("/documents/reading-room/title.pdf"), "DOCUMENT", None)
    built_in = classifier.classify(Path("/documents/books/title.pdf"), "DOCUMENT", None)
    keyword = classifier.classify(Path("/courses/kubernetes-notes.pdf"), "DOCUMENT", None)

    assert custom.category == "11_LIBROS_Y_BIBLIOTECA"
    assert built_in.category == "11_LIBROS_Y_BIBLIOTECA"
    assert keyword.category == "02_ESTUDIO_Y_FORMACION"
