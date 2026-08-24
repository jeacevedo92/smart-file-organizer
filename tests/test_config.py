from pathlib import Path

from smart_file_organizer.config import load_config


def test_yaml_configuration_normalizes_extensions_and_paths(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        """sources: [./fictional]
destination: ./organized
exclude:
  extensions: [ISO]
  directory_names: [generated]
confidence_threshold: 0.95
"""
    )
    settings = load_config(config)
    assert ".iso" in settings.exclude.extensions
    assert "generated" in settings.exclude.directory_names
    assert settings.confidence_threshold == 0.95
    assert settings.sources[0].is_absolute()


def test_yaml_loads_source_context_rules(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        """source_context_rules:
  11_LIBROS_Y_BIBLIOTECA: [reading, lecturas]
"""
    )

    settings = load_config(config)

    assert settings.source_context_rules == {
        "11_LIBROS_Y_BIBLIOTECA": ["reading", "lecturas"]
    }


def test_yaml_loads_personal_document_rules(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        """personal_document_rules:
  08_TRAMITES: [apostilla, solicitud de visa]
"""
    )

    settings = load_config(config)

    assert settings.personal_document_rules == {
        "08_TRAMITES": ["apostilla", "solicitud de visa"]
    }
