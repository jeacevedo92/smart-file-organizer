from __future__ import annotations

from pathlib import Path

import pytest

from smart_file_organizer.scanner import Scanner


def test_exclusions_are_pruned_and_extensions_are_case_insensitive(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    (source / "node_modules" / "deep").mkdir(parents=True)
    (source / "node_modules" / "deep" / "secret.txt").write_text("x")
    source.mkdir(exist_ok=True)
    (source / "disk.ISO").write_bytes(b"x")
    (source / "keep.txt").write_text("ok")
    settings.exclude.extensions = {".iso"}
    summary = Scanner(settings, database).scan([source])
    assert summary.discovered == 1
    assert summary.excluded_directories == 1
    assert summary.ignored_files == 1
    assert database.scalar("SELECT COUNT(*) FROM files") == 1


def test_unicode_spaces_uppercase_and_no_extension(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    for name in ("foto Ñ.JPG", "without extension"):
        (source / name).write_bytes(b"fictional")
    Scanner(settings, database).scan([source])
    rows = list(database.rows("SELECT filename, extension, file_type FROM files ORDER BY filename"))
    assert [row["filename"] for row in rows] == ["foto Ñ.JPG", "without extension"]
    assert rows[0]["extension"] == ".jpg"
    assert rows[0]["file_type"] == "PHOTO"
    assert rows[1]["extension"] == ""


def test_nonexistent_source_is_rejected(setup, tmp_path: Path) -> None:
    settings, database = setup
    with pytest.raises(NotADirectoryError):
        Scanner(settings, database).scan([tmp_path / "missing"])


def test_permission_error_is_audited(setup, tmp_path: Path, monkeypatch) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    blocked = source / "blocked.txt"
    blocked.write_text("x")
    scanner = Scanner(settings, database)
    original = scanner._record

    def fail(path: Path, stat):
        if path == blocked:
            raise PermissionError("fictional permission denial")
        return original(path, stat)

    monkeypatch.setattr(scanner, "_record", fail)
    summary = scanner.scan([source])
    assert summary.errors == 1
    row = next(database.rows("SELECT status, error FROM files"))
    assert row["status"] == "SCAN_ERROR"
    assert "permission" in row["error"]
