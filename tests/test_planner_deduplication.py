from __future__ import annotations

import csv
from pathlib import Path

from typer.testing import CliRunner

from smart_file_organizer.cli import app
from smart_file_organizer.duplicates import DuplicateFinder, sha256_file
from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer import Executor, Planner
from smart_file_organizer.organizer import planner as planner_module
from smart_file_organizer.reports import ReportWriter
from smart_file_organizer.scanner import Scanner


def scan_and_hash(settings, database, source: Path):
    scan = Scanner(settings, database).scan([source])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    return scan


def plan_rows(database, plan_id: int):
    return list(database.rows("SELECT * FROM plans WHERE plan_id=? ORDER BY id", (plan_id,)))


def test_two_identical_files_plan_one_copy_and_one_exact_duplicate(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    nested = source / "imagenes"
    nested.mkdir(parents=True)
    shallow = source / "cedula.png"
    deep = nested / "cedula.png"
    shallow.write_bytes(b"identical")
    deep.write_bytes(b"identical")
    scan = scan_and_hash(settings, database, source)

    summary = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = plan_rows(database, summary.id)

    assert [row["operation"] for row in rows] == ["COPY", "EXACT_DUPLICATE"]
    assert rows[0]["source"] == str(shallow.resolve())
    assert rows[1]["source"] == str(deep.resolve())
    assert rows[1]["destination"] == rows[0]["destination"]
    assert rows[1]["canonical_source"] == str(shallow.resolve())
    assert rows[1]["canonical_destination"] == rows[0]["destination"]
    assert not rows[1]["destination"].endswith("__001.png")
    assert (summary.copies, summary.exact_duplicates) == (1, 1)
    assert summary.duplicate_bytes_avoided == len(b"identical")


def test_three_identical_files_use_deterministic_shallow_canonical(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    (source / "a" / "deeper").mkdir(parents=True)
    (source / "z").mkdir()
    paths = [
        source / "same.pdf",
        source / "z" / "other-name.pdf",
        source / "a" / "deeper" / "same.pdf",
    ]
    for path in paths:
        path.write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)

    summary = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = plan_rows(database, summary.id)

    assert summary.copies == 1
    assert summary.exact_duplicates == 2
    assert rows[0]["source"] == str(paths[0].resolve())
    assert {row["canonical_source"] for row in rows[1:]} == {str(paths[0].resolve())}
    assert len({row["destination"] for row in rows}) == 1


def test_canonical_tiebreaks_by_shorter_then_lexical_path(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "scope"
    (source / "long-directory").mkdir(parents=True)
    (source / "x").mkdir()
    longer = source / "long-directory" / "a.pdf"
    shorter = source / "x" / "z.pdf"
    longer.write_bytes(b"same")
    shorter.write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = plan_rows(database, plan.id)

    assert rows[0]["source"] == str(shorter.resolve())


def test_same_filename_with_different_hash_uses_numbered_collision(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    (source / "nested").mkdir(parents=True)
    first = source / "cedula.png"
    second = source / "nested" / "cedula.png"
    first.write_bytes(b"AAAA")
    second.write_bytes(b"BBBB")
    scan = scan_and_hash(settings, database, source)

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = plan_rows(database, plan.id)

    assert [row["operation"] for row in rows] == ["COPY", "COPY"]
    assert Path(rows[0]["destination"]).name == "cedula.png"
    assert Path(rows[1]["destination"]).name == "cedula__001.png"
    assert rows[0]["sha256"] != rows[1]["sha256"]


def test_same_hash_with_different_filenames_is_deduplicated(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    (source / "a.pdf").write_bytes(b"same")
    (source / "different-name.pdf").write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()

    assert (plan.copies, plan.exact_duplicates) == (1, 1)
    assert len({row["destination"] for row in plan_rows(database, plan.id)}) == 1


def test_duplicate_against_published_master_inventory_is_skipped(setup, tmp_path: Path) -> None:
    settings, database = setup
    master_source = tmp_path / "old" / "master.pdf"
    master_source.parent.mkdir()
    master_source.write_bytes(b"published")
    published = settings.destination / "archive" / "master.pdf"
    published.parent.mkdir(parents=True)
    published.write_bytes(b"published")
    database.upsert_file(
        FileRecord(
            master_source,
            master_source.name,
            ".pdf",
            None,
            master_source.stat().st_size,
            None,
            None,
            None,
            "DOCUMENT",
            sha256=sha256_file(master_source),
        )
    )
    with database.connect() as connection:
        connection.execute(
            "UPDATE files SET destination_path=? WHERE source_path=?",
            (str(published), str(master_source)),
        )
    current = tmp_path / "current"
    current.mkdir()
    new_source = current / "new-name.pdf"
    new_source.write_bytes(b"published")
    scan = Scanner(settings, database).scan([current])
    database.update_hash(str(new_source.resolve()), sha256_file(new_source))

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    row = plan_rows(database, plan.id)[0]

    assert row["operation"] == "EXACT_DUPLICATE"
    assert row["canonical_source"] == str(master_source)
    assert row["canonical_destination"] == str(published)
    assert plan.copies == 0


def test_duplicate_against_existing_destination_is_idempotent(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    path = source / "notes.txt"
    path.write_bytes(b"same")
    scan = Scanner(settings, database).scan([source])
    database.update_hash(str(path.resolve()), sha256_file(path))
    destination = settings.destination / "00_PARA_REVISAR" / "notes.txt"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"same")

    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    row = plan_rows(database, plan.id)[0]

    assert row["operation"] == "EXACT_DUPLICATE"
    assert row["destination"] == str(destination)
    assert row["canonical_destination"] == str(destination)
    assert not destination.with_name("notes__001.txt").exists()


def test_planner_reuses_stored_hashes_without_reading_sources(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    first = source / "a.pdf"
    second = source / "b.pdf"
    first.write_bytes(b"same")
    second.write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)

    def unexpected_hash(path: Path):
        raise AssertionError(f"planner unexpectedly hashed {path}")

    monkeypatch.setattr(planner_module, "sha256_file", unexpected_hash)
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()

    assert (plan.copies, plan.exact_duplicates) == (1, 1)


def test_dry_run_and_execute_skip_duplicates_without_deleting_sources(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    first = source / "a.pdf"
    second = source / "b.pdf"
    first.write_bytes(b"same")
    second.write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)

    dry_plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    dry = Executor(database, dry_plan.id).execute(dry_run=True)
    assert (dry.would_copy, dry.duplicates) == (1, 1)
    assert first.exists() and second.exists()

    execute_plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    executed = Executor(database, execute_plan.id).execute(dry_run=False, mode="copy")
    assert (executed.copied, executed.duplicates, executed.errors) == (1, 1, 0)
    assert first.exists() and second.exists()
    rows = plan_rows(database, execute_plan.id)
    assert {row["status"] for row in rows} == {"COPY_OK", "EXACT_DUPLICATE"}


def test_plan_csv_and_summary_include_duplicate_audit_fields(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    (source / "a.pdf").write_bytes(b"same")
    (source / "b.pdf").write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()

    report = ReportWriter(database, settings.reports_directory).plan(plan.id)
    with report.open(newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert plan.operations == 2
    assert (plan.copies, plan.exact_duplicates) == (1, 1)
    assert rows[1]["operation"] == "EXACT_DUPLICATE"
    assert rows[1]["canonical_source"]
    assert rows[1]["canonical_destination"]


def test_cli_displays_plan_and_dry_run_duplicate_summaries(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "docs_sqa"
    source.mkdir()
    (source / "a.pdf").write_bytes(b"same")
    (source / "b.pdf").write_bytes(b"same")
    scan = scan_and_hash(settings, database, source)
    config = tmp_path / "config.yaml"
    config.write_text(
        f"database: {settings.database}\n"
        f"reports_directory: {settings.reports_directory}\n"
        f"destination: {settings.destination}\n"
    )
    runner = CliRunner()

    planned = runner.invoke(
        app, ["plan", "--config", str(config), "--run", str(scan.run_id)]
    )
    plan_id = database.scalar("SELECT MAX(id) FROM organization_plans")
    preview = runner.invoke(
        app,
        ["organize", "--config", str(config), "--plan", str(plan_id), "--dry-run"],
    )

    assert planned.exit_code == 0, planned.output
    assert "COPY: 1" in planned.output
    assert "EXACT_DUPLICATE: 1" in planned.output
    assert "Potential duplicate copies avoided: 4.0 B" in planned.output
    assert preview.exit_code == 0, preview.output
    assert "Would copy: 1" in preview.output
    assert "Exact duplicates skipped: 1" in preview.output
