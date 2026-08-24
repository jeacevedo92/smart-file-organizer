from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from smart_file_organizer import cli
from smart_file_organizer.scanner import ScanSummary


def test_cli_source_overrides_config_and_supports_multiple(tmp_path: Path, monkeypatch) -> None:
    configured = tmp_path / "configured"
    cli_a = tmp_path / "cli-a"
    cli_b = tmp_path / "cli-b"
    config = tmp_path / "config.yaml"
    config.write_text(
        f"""sources:
  - {configured}
database: {tmp_path / "state.db"}
reports_directory: {tmp_path / "reports"}
"""
    )
    captured: list[list[Path]] = []

    class FakeScanner:
        def __init__(self, settings, database, progress=None):
            self.warnings = set()

        def scan(self, sources):
            captured.append(sources)
            return ScanSummary()

    monkeypatch.setattr(cli, "Scanner", FakeScanner)
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        [
            "scan",
            "--config",
            str(config),
            "--source",
            str(cli_a),
            "--source",
            str(cli_b),
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured == [[cli_a, cli_b]]
    assert configured not in captured[0]


def test_config_sources_used_without_cli_source(tmp_path: Path, monkeypatch) -> None:
    configured = tmp_path / "configured"
    config = tmp_path / "config.yaml"
    config.write_text(
        f"""sources:
  - {configured}
database: {tmp_path / "state.db"}
reports_directory: {tmp_path / "reports"}
"""
    )
    captured = []

    class FakeScanner:
        def __init__(self, settings, database, progress=None):
            self.warnings = set()

        def scan(self, sources):
            captured.append(sources)
            return ScanSummary()

    monkeypatch.setattr(cli, "Scanner", FakeScanner)
    result = CliRunner().invoke(cli.app, ["scan", "--config", str(config)])
    assert result.exit_code == 0, result.output
    assert captured == [[configured.resolve()]]


def test_scan_cli_displays_reclassified_metric(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source"
    source.mkdir()
    config = tmp_path / "config.yaml"
    config.write_text(
        f"sources: [{source}]\n"
        f"database: {tmp_path / 'state.db'}\n"
        f"reports_directory: {tmp_path / 'reports'}\n"
    )

    class FakeScanner:
        def __init__(self, settings, database, progress=None):
            self.warnings = set()

        def scan(self, sources):
            return ScanSummary(discovered=1, processed=1, unchanged=1, reclassified=1)

    monkeypatch.setattr(cli, "Scanner", FakeScanner)
    result = CliRunner().invoke(cli.app, ["scan", "--config", str(config)])

    assert result.exit_code == 0, result.output
    assert "Reclassified" in result.output
    assert "Classification refreshed due to rules/version change." in result.output
