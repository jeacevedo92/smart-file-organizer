from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from smart_file_organizer.cli import app
from smart_file_organizer.duplicates import DuplicateFinder
from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer import Executor, Planner
from smart_file_organizer.scanner import Scanner


def inventory_record(path: Path) -> FileRecord:
    stat = path.stat()
    return FileRecord(
        path.resolve(),
        path.name,
        path.suffix.lower(),
        None,
        stat.st_size,
        None,
        None,
        None,
        "DOCUMENT",
        mtime_ns=stat.st_mtime_ns,
    )


def test_plan_scoped_to_run_excludes_historical_rows(setup, tmp_path: Path) -> None:
    settings, database = setup
    historical = tmp_path / "historical"
    current = tmp_path / "current"
    historical.mkdir()
    current.mkdir()
    old = historical / "old.txt"
    new = current / "new.txt"
    old.write_text("old")
    new.write_text("new")
    database.upsert_file(inventory_record(old))

    scan = Scanner(settings, database).scan([current])
    plan = Planner(database, settings.destination, run_id=scan.run_id).build()
    rows = list(database.rows("SELECT source FROM plans WHERE plan_id=?", (plan.id,)))
    assert [row["source"] for row in rows] == [str(new.resolve())]
    assert plan.scan_run_id == scan.run_id


def test_plan_scoped_to_source_uses_descendants_only(setup, tmp_path: Path) -> None:
    settings, database = setup
    selected = tmp_path / "A"
    similar_prefix = tmp_path / "AB"
    selected.mkdir()
    similar_prefix.mkdir()
    inside = selected / "inside.txt"
    outside = similar_prefix / "outside.txt"
    inside.write_text("inside")
    outside.write_text("outside")
    database.upsert_file(inventory_record(inside))
    database.upsert_file(inventory_record(outside))

    plan = Planner(database, settings.destination, source=selected).build()
    rows = list(database.rows("SELECT source FROM plans WHERE plan_id=?", (plan.id,)))
    assert [row["source"] for row in rows] == [str(inside.resolve())]


def test_plan_ids_are_isolated_and_executor_uses_requested_plan(setup, tmp_path: Path) -> None:
    settings, database = setup
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first = first_root / "first.txt"
    second = second_root / "second.txt"
    first.write_text("one")
    second.write_text("two")
    database.upsert_file(inventory_record(first))
    database.upsert_file(inventory_record(second))

    first_plan = Planner(database, settings.destination, source=first_root).build()
    second_plan = Planner(database, settings.destination, source=second_root).build()
    assert first_plan.id != second_plan.id
    result = Executor(database, second_plan.id).execute(dry_run=True)
    assert result.planned == 1
    operations = list(database.rows("SELECT plan_id, source_path FROM operations"))
    assert [(row["plan_id"], row["source_path"]) for row in operations] == [
        (second_plan.id, str(second.resolve()))
    ]


def test_planning_requires_explicit_scope(setup) -> None:
    settings, database = setup
    with pytest.raises(ValueError, match="exactly one scope"):
        Planner(database, settings.destination)
    result = CliRunner().invoke(app, ["plan"])
    assert result.exit_code != 0
    assert "exactly one scope" in result.output
    organize_result = CliRunner().invoke(app, ["organize", "--dry-run"])
    assert organize_result.exit_code != 0
    assert "--plan" in organize_result.output


def test_interrupted_run_status_is_not_plannable(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    for index in range(3):
        (source / f"{index}.txt").write_text(str(index))

    def interrupt(event):
        if event.phase == "SCANNING" and event.summary.processed == 1:
            raise KeyboardInterrupt

    summary = Scanner(settings, database, progress=interrupt).scan([source])
    run = database.scan_run(summary.run_id)
    assert run["status"] == "INTERRUPTED"
    assert run["interrupted"] == 1
    with pytest.raises(ValueError, match="only completed runs"):
        Planner(database, settings.destination, run_id=summary.run_id)


def test_duplicates_within_scope_vs_master_inventory(setup, tmp_path: Path) -> None:
    settings, database = setup
    master = tmp_path / "master.txt"
    current_root = tmp_path / "current"
    current_root.mkdir()
    current = current_root / "copy.txt"
    master.write_text("same content")
    current.write_text("same content")
    database.upsert_file(inventory_record(master))
    scan = Scanner(settings, database).scan([current_root])

    within = DuplicateFinder(settings, database, run_id=scan.run_id)
    within.calculate_candidate_hashes()
    assert within.summarize().groups == 0

    against = DuplicateFinder(settings, database, run_id=scan.run_id, against_inventory=True)
    against.calculate_candidate_hashes()
    assert against.summarize().groups == 1
