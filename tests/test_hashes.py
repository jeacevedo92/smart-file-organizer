from pathlib import Path

from smart_file_organizer.duplicates import DuplicateFinder, sha256_file
from smart_file_organizer.models import FileRecord


def record(path: Path) -> FileRecord:
    return FileRecord(
        path, path.name, path.suffix.lower(), None, path.stat().st_size, None, None, None, "OTHER"
    )


def test_sha256_is_stable(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_duplicates_require_same_size_and_hash(setup, tmp_path: Path) -> None:
    settings, database = setup
    paths = [tmp_path / "a", tmp_path / "b", tmp_path / "c"]
    paths[0].write_bytes(b"same")
    paths[1].write_bytes(b"same")
    paths[2].write_bytes(b"diff")
    for path in paths:
        database.upsert_file(record(path))
    finder = DuplicateFinder(settings, database)
    assert finder.calculate_candidate_hashes() == 0
    summary = finder.summarize()
    assert (summary.groups, summary.files, summary.potential_savings) == (1, 2, 4)
