from __future__ import annotations

import os
from pathlib import Path

from smart_file_organizer.scanner import Scanner


def make_files(source: Path, count: int) -> None:
    source.mkdir()
    for index in range(count):
        (source / f"file-{index}.txt").write_text(f"fictional-{index}")


def test_interrupted_scan_commits_and_resumes(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    make_files(source, 5)

    def interrupt_after_two(event):
        if event.phase == "SCANNING" and event.summary.processed == 2:
            raise KeyboardInterrupt

    interrupted = Scanner(settings, database, progress=interrupt_after_two).scan([source])
    assert interrupted.interrupted is True
    assert interrupted.processed == 2
    assert database.scalar("SELECT COUNT(*) FROM files") == 2
    assert (
        database.scalar("SELECT COUNT(*) FROM scan_run_files WHERE run_id=?", (interrupted.run_id,))
        == 2
    )
    assert database.scalar("PRAGMA integrity_check") == "ok"

    resumed = Scanner(settings, database).scan([source])
    assert resumed.interrupted is False
    assert resumed.unchanged == 2
    assert resumed.new == 3
    assert database.scalar("SELECT COUNT(*) FROM files") == 5
    assert (
        database.scalar("SELECT COUNT(*) FROM scan_run_files WHERE run_id=?", (resumed.run_id,))
        == 5
    )


def test_unchanged_skipped_and_changed_rescanned(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    make_files(source, 1)
    path = source / "file-0.txt"

    first = Scanner(settings, database).scan([source])
    assert (first.new, first.analyzed) == (1, 1)
    assert database.scalar("SELECT COUNT(*) FROM files WHERE sha256 IS NOT NULL") == 0
    with database.connect() as connection:
        connection.execute("UPDATE files SET sha256='old-hash'")

    second = Scanner(settings, database).scan([source])
    assert (second.unchanged, second.analyzed, second.database_writes) == (1, 0, 1)

    original = path.stat()
    path.write_text("modified-00")  # Same length as fictional-0.
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns + 1_000_000_000))
    third = Scanner(settings, database).scan([source])
    assert (third.changed, third.analyzed) == (1, 1)
    row = next(database.rows("SELECT sha256, mtime_ns FROM files"))
    assert row["sha256"] is None
    assert row["mtime_ns"] == path.stat().st_mtime_ns


def test_progress_callback_failure_does_not_change_scan(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    make_files(source, 2)

    def broken_display(event):
        raise RuntimeError("fictional renderer failure")

    scanner = Scanner(settings, database, progress=broken_display)
    summary = scanner.scan([source])
    assert summary.processed == 2
    assert database.scalar("SELECT COUNT(*) FROM files") == 2
    assert any("Progress display disabled" in warning for warning in scanner.warnings)


def test_legacy_timestamp_is_upgraded_without_metadata_rescan(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    make_files(source, 1)
    Scanner(settings, database).scan([source])
    with database.connect() as connection:
        connection.execute("UPDATE files SET mtime_ns=NULL")

    summary = Scanner(settings, database).scan([source])
    assert (summary.unchanged, summary.analyzed, summary.database_writes) == (1, 0, 2)
    assert (
        database.scalar("SELECT mtime_ns FROM files") == (source / "file-0.txt").stat().st_mtime_ns
    )
