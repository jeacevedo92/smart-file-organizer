from __future__ import annotations

import csv
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smart_file_organizer.cleanup import CleanupExecutor, CleanupPlanner
from smart_file_organizer.cli import app
from smart_file_organizer.duplicates import DuplicateFinder
from smart_file_organizer.scanner import Scanner


def scan_hash_and_plan(settings, database, root: Path):
    scan = Scanner(settings, database).scan([root])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    return scan, CleanupPlanner(settings, database, scan.run_id).build()


def service_duplicates(settings, count: int = 2):
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_bytes(b"same exact content")
    duplicates = []
    for index in range(count - 1):
        duplicate = root / f"legacy-{index}" / f"energia-copy-{index}.jpg"
        duplicate.parent.mkdir(exist_ok=True)
        duplicate.write_bytes(b"same exact content")
        duplicates.append(duplicate)
    return root, canonical, duplicates


def cleanup_rows(database, plan_id: int):
    return list(
        database.rows(
            "SELECT * FROM duplicate_cleanup_items WHERE cleanup_plan_id=? ORDER BY id",
            (plan_id,),
        )
    )


def test_organized_canonical_wins_and_multiple_legacy_duplicates_are_eligible(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings, 4)

    _, plan = scan_hash_and_plan(settings, database, root)
    rows = cleanup_rows(database, plan.id)

    assert (plan.groups, plan.canonicals, plan.eligible) == (1, 1, 3)
    assert next(row for row in rows if row["action"] == "KEEP_CANONICAL")[
        "canonical_source"
    ] == str(canonical)
    assert {row["duplicate_source"] for row in rows if row["action"].startswith("DELETE")} == {
        str(path) for path in duplicates
    }
    assert {Path(row["duplicate_source"]).name for row in rows if row["duplicate_source"]} == {
        path.name for path in duplicates
    }


def test_cleanup_dry_run_never_modifies_filesystem(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, plan = scan_hash_and_plan(settings, database, root)

    summary = CleanupExecutor(database, plan.id).execute(dry_run=True)

    assert summary.deleted == 0
    assert summary.eligible == 1
    assert canonical.exists() and duplicates[0].exists()
    assert database.scalar(
        "SELECT status FROM duplicate_cleanup_items WHERE action='DELETE_EXACT_DUPLICATE'"
    ) == "PLANNED"


def test_execute_reverifies_and_deletes_only_duplicate(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, plan = scan_hash_and_plan(settings, database, root)

    summary = CleanupExecutor(database, plan.id).execute(dry_run=False)

    assert (summary.deleted, summary.errors, summary.skipped) == (1, 0, 0)
    assert canonical.exists()
    assert not duplicates[0].exists()
    assert database.scalar(
        "SELECT status FROM duplicate_cleanup_items WHERE action='DELETE_EXACT_DUPLICATE'"
    ) == "DELETE_SUCCESS"


def test_canonical_missing_before_execute_preserves_duplicate(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, plan = scan_hash_and_plan(settings, database, root)
    canonical.unlink()

    summary = CleanupExecutor(database, plan.id).execute(dry_run=False)

    assert (summary.deleted, summary.skipped) == (0, 1)
    assert duplicates[0].exists()
    assert database.scalar(
        "SELECT status FROM duplicate_cleanup_items WHERE action='DELETE_EXACT_DUPLICATE'"
    ) == "DELETE_SKIPPED_CANONICAL_MISSING"


@pytest.mark.parametrize("changed_target", ["duplicate", "canonical"])
def test_changed_content_after_plan_is_never_deleted(setup, changed_target: str) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, plan = scan_hash_and_plan(settings, database, root)
    target = canonical if changed_target == "canonical" else duplicates[0]
    target.write_bytes(b"different same size!")

    summary = CleanupExecutor(database, plan.id).execute(dry_run=False)

    assert (summary.deleted, summary.skipped) == (0, 1)
    assert canonical.exists() and duplicates[0].exists()
    status = database.scalar(
        "SELECT status FROM duplicate_cleanup_items WHERE action='DELETE_EXACT_DUPLICATE'"
    )
    assert status in {"DELETE_SKIPPED_CHANGED", "DELETE_SKIPPED_HASH_MISMATCH"}


def test_same_size_different_sha_and_same_filename_do_not_form_cleanup_group(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    first = root / "one" / "same.pdf"
    second = root / "two" / "same.pdf"
    first.parent.mkdir(parents=True)
    second.parent.mkdir()
    first.write_bytes(b"AAAA")
    second.write_bytes(b"BBBB")

    _, plan = scan_hash_and_plan(settings, database, root)

    assert (plan.groups, plan.eligible) == (0, 0)
    assert first.exists() and second.exists()


def test_symlink_is_manual_review_and_never_deleted(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    scan = Scanner(settings, database).scan([root])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    duplicate = duplicates[0]
    duplicate.unlink()
    duplicate.symlink_to(canonical)

    plan = CleanupPlanner(settings, database, scan.run_id).build()
    rows = cleanup_rows(database, plan.id)

    assert plan.eligible == 0
    assert plan.manual_review == 1
    assert duplicate.is_symlink()
    assert next(row for row in rows if row["duplicate_source"])["verified"] == 0


def test_preserved_bundle_group_is_never_cleaned_individually(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    bundle = root / "HDV" / "HDV"
    legacy = root / "legacy"
    bundle.mkdir(parents=True)
    legacy.mkdir()
    (bundle / "main.tex").write_bytes(b"same")
    (bundle / "moderncv.cls").write_bytes(b"class")
    (bundle / "style.sty").write_bytes(b"style")
    (legacy / "main-copy.tex").write_bytes(b"same")

    _, plan = scan_hash_and_plan(settings, database, root)

    assert plan.eligible == 0
    assert plan.bundle_protected == 1
    assert {row["action"] for row in cleanup_rows(database, plan.id)} == {
        "KEEP_CANONICAL",
        "SKIP_BUNDLE_ASSET",
    }


def test_duplicate_already_missing_is_skipped_and_execution_is_idempotent(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, missing_plan = scan_hash_and_plan(settings, database, root)
    duplicates[0].unlink()

    missing = CleanupExecutor(database, missing_plan.id).execute(dry_run=False)

    assert (missing.deleted, missing.skipped) == (0, 1)
    assert canonical.exists()

    root, canonical, duplicates = service_duplicates(settings)
    _, repeated_plan = scan_hash_and_plan(settings, database, root)
    first = CleanupExecutor(database, repeated_plan.id).execute(dry_run=False)
    second = CleanupExecutor(database, repeated_plan.id).execute(dry_run=False)

    assert first.deleted == 1
    assert second.deleted == 0
    assert second.already_deleted == 1
    assert canonical.exists() and not duplicates[0].exists()


def test_review_canonical_requires_manual_review(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    canonical = root / "99_PARA_REVISAR" / "unknown.pdf"
    duplicate = root / "legacy" / "unknown-copy.pdf"
    canonical.parent.mkdir(parents=True)
    duplicate.parent.mkdir()
    canonical.write_bytes(b"same")
    duplicate.write_bytes(b"same")

    _, plan = scan_hash_and_plan(settings, database, root)

    assert (plan.eligible, plan.manual_review) == (0, 1)
    assert canonical.exists() and duplicate.exists()


def test_missing_historical_inventory_path_is_not_treated_as_physical_copy(setup) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    scan = Scanner(settings, database).scan([root])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    duplicates[0].unlink()

    plan = CleanupPlanner(settings, database, scan.run_id).build()

    assert (plan.groups, plan.canonicals, plan.eligible) == (0, 0, 0)
    assert canonical.exists()


def test_unlink_permission_error_is_audited_and_preserves_both_files(
    setup, monkeypatch
) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    _, plan = scan_hash_and_plan(settings, database, root)
    duplicate = duplicates[0]
    original_unlink = Path.unlink

    def denied(path: Path, *args, **kwargs):
        if path == duplicate:
            raise PermissionError("fictional permission denial")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    summary = CleanupExecutor(database, plan.id).execute(dry_run=False)

    assert (summary.deleted, summary.errors) == (0, 1)
    assert canonical.exists() and duplicate.exists()
    assert database.scalar(
        "SELECT status FROM duplicate_cleanup_items WHERE action='DELETE_EXACT_DUPLICATE'"
    ) == "DELETE_ERROR"


def test_cli_creates_csv_and_dry_run_is_non_destructive(setup, tmp_path: Path) -> None:
    settings, database = setup
    root, canonical, duplicates = service_duplicates(settings)
    scan = Scanner(settings, database).scan([root])
    finder = DuplicateFinder(settings, database, run_id=scan.run_id)
    assert finder.calculate_candidate_hashes() == 0
    config = tmp_path / "config.yaml"
    config.write_text(
        f"database: {settings.database}\n"
        f"reports_directory: {settings.reports_directory}\n"
        f"destination: {settings.destination}\n"
    )
    runner = CliRunner()

    planned = runner.invoke(
        app,
        ["duplicate-cleanup-plan", "--config", str(config), "--run", str(scan.run_id)],
    )
    plan_id = database.scalar("SELECT MAX(id) FROM duplicate_cleanup_plans")
    preview = runner.invoke(
        app,
        ["duplicate-cleanup", "--config", str(config), "--plan", str(plan_id), "--dry-run"],
    )

    assert planned.exit_code == 0, planned.output
    assert "Exact duplicates eligible for deletion: 1" in planned.output
    report = settings.reports_directory / f"duplicate_cleanup_plan_{plan_id}.csv"
    assert report.exists()
    with report.open(newline="") as handle:
        fields = set(next(csv.DictReader(handle)).keys())
    assert {
        "group_id",
        "sha256",
        "size",
        "canonical_source",
        "duplicate_source",
        "action",
        "reason",
        "classification",
        "subcategory",
        "confidence",
        "verified",
        "potential_savings",
        "initial_status",
        "final_status",
        "processed_at",
        "error",
    } <= fields
    assert preview.exit_code == 0, preview.output
    assert "Duplicate cleanup dry-run" in preview.output
    assert "Deleted: 0" in preview.output
    assert canonical.exists() and duplicates[0].exists()
