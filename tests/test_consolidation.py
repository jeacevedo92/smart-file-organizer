from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from smart_file_organizer.cli import app
from smart_file_organizer.consolidation import ConsolidationExecutor, ConsolidationPlanner
from smart_file_organizer.scanner import Scanner


def personal_root(settings) -> Path:
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    root.mkdir(parents=True, exist_ok=True)
    return root


def scan_and_plan(settings, database, root: Path):
    scan = Scanner(settings, database).scan([root])
    return scan, ConsolidationPlanner(settings, database, scan.run_id).build()


def rows(database, plan_id: int):
    return list(
        database.rows(
            "SELECT * FROM consolidation_items WHERE consolidation_plan_id=? ORDER BY id",
            (plan_id,),
        )
    )


def action_row(database, plan_id: int, action: str):
    return next(row for row in rows(database, plan_id) if row["action"] == action)


def test_legacy_duplicate_uses_canonical_survivor(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    legacy = root / "copnia" / "1143949253.jpg"
    canonical.parent.mkdir()
    legacy.parent.mkdir()
    canonical.write_bytes(b"identical")
    legacy.write_bytes(b"identical")

    _, plan = scan_and_plan(settings, database, root)
    delete = action_row(database, plan.id, "SAFE_DELETE_DUPLICATE")

    assert plan.safe_deletes == 1
    assert delete["source"] == str(legacy)
    assert delete["canonical_source"] == str(canonical)
    assert delete["verified"] == 1


def test_unique_legacy_file_moves_and_is_never_deleted(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    source = root / "documentos" / "cedula.png"
    source.parent.mkdir()
    source.write_bytes(b"unique identity")

    _, plan = scan_and_plan(settings, database, root)
    move = action_row(database, plan.id, "MOVE_TO_CANONICAL")
    destination = Path(move["destination"])
    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert (plan.moves, plan.safe_deletes) == (1, 0)
    assert (result.moved, result.deleted, result.errors) == (1, 0, 0)
    assert not source.exists()
    assert destination.read_bytes() == b"unique identity"


def test_empty_legacy_directory_is_removed_but_canonical_directory_is_never_planned(
    setup,
) -> None:
    settings, database = setup
    root = personal_root(settings)
    legacy = root / "poliza"
    canonical = root / "08_TRAMITES"
    legacy.mkdir()
    canonical.mkdir()

    _, plan = scan_and_plan(settings, database, root)
    directory_sources = {
        row["source"]
        for row in rows(database, plan.id)
        if row["action"] == "REMOVE_EMPTY_DIRECTORY"
    }
    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert str(legacy) in directory_sources
    assert str(canonical) not in directory_sources
    assert result.directories_removed == 1
    assert not legacy.exists()
    assert canonical.is_dir()


def test_non_empty_legacy_directory_is_not_removed(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    legacy = root / "Nueva carpeta (2)"
    legacy.mkdir()
    (legacy / "program.cpp").write_text("int main() {}")

    _, plan = scan_and_plan(settings, database, root)

    assert plan.manual_review == 1
    assert all(
        not (row["action"] == "REMOVE_EMPTY_DIRECTORY" and row["source"] == str(legacy))
        for row in rows(database, plan.id)
    )
    assert legacy.is_dir()


def test_nested_empty_directories_are_removed_bottom_up(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    outer = root / "legacy"
    inner = outer / "a" / "b"
    inner.mkdir(parents=True)

    _, plan = scan_and_plan(settings, database, root)
    planned = [
        Path(row["source"])
        for row in rows(database, plan.id)
        if row["action"] == "REMOVE_EMPTY_DIRECTORY"
    ]
    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert planned == sorted(planned, key=lambda path: len(path.parts), reverse=True)
    assert result.directories_removed == 3
    assert not outer.exists()


def test_legacy_bundle_is_protected_and_keeps_its_directory(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    bundle = root / "HDV" / "HDV"
    bundle.mkdir(parents=True)
    (bundle / "main.tex").write_text("document")
    (bundle / "moderncv.cls").write_text("class")
    (bundle / "style.sty").write_text("style")

    _, plan = scan_and_plan(settings, database, root)
    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert plan.bundle_protected == 3
    assert plan.removable_directories == 0
    assert result.deleted == 0 and result.moved == 0
    assert (bundle / "main.tex").exists()


def test_legacy_hdv_bundle_with_canonical_survivors_never_deletes_per_file(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    legacy_root = root / "documentos" / "HDV"
    legacy_project = legacy_root / "HDV"
    canonical_root = root / "05_HOJA_DE_VIDA" / "HDV"
    canonical_project = canonical_root / "HDV"
    legacy_project.mkdir(parents=True)
    canonical_project.mkdir(parents=True)
    contents = {
        "HDV.zip": b"zip",
        "HDV/main.tex": b"document",
        "HDV/moderncv.cls": b"class",
        "HDV/style.sty": b"style",
        "HDV/foto.jpg": b"photo",
    }
    for relative, content in contents.items():
        legacy = legacy_root / relative
        canonical = canonical_root / relative
        legacy.parent.mkdir(parents=True, exist_ok=True)
        canonical.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(content)
        canonical.write_bytes(content)

    _, plan = scan_and_plan(settings, database, root)
    plan_rows = rows(database, plan.id)
    legacy_rows = [
        row for row in plan_rows if Path(row["source"]).is_relative_to(legacy_root)
    ]

    assert len(legacy_rows) == len(contents)
    assert {row["action"] for row in legacy_rows} == {"SKIP_BUNDLE"}
    assert all(
        not (
            row["action"] == "REMOVE_EMPTY_DIRECTORY"
            and Path(row["source"]).is_relative_to(legacy_root)
        )
        for row in plan_rows
    )
    assert plan.safe_deletes == 0


def test_saved_html_bundle_blocks_asset_and_parent_directory_removal(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    legacy = root / "documentos" / "imprimir"
    assets = legacy / "Policía Nacional de Colombia_files"
    assets.mkdir(parents=True)
    html = legacy / "Policía Nacional de Colombia.html"
    asset = assets / "style.css"
    html.write_text("<html></html>")
    asset.write_text("style")

    _, plan = scan_and_plan(settings, database, root)
    plan_rows = rows(database, plan.id)
    by_source = {row["source"]: row for row in plan_rows}

    assert by_source[str(html)]["action"] == "SKIP_BUNDLE"
    assert by_source[str(asset)]["action"] == "SKIP_BUNDLE"
    removable = {
        row["source"]
        for row in plan_rows
        if row["action"] == "REMOVE_EMPTY_DIRECTORY"
    }
    assert str(assets) not in removable
    assert str(legacy) not in removable
    assert str(legacy.parent) not in removable


def test_manual_review_descendant_blocks_all_required_parents(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    parent = root / "doc"
    nested = parent / "old" / "deeper"
    nested.mkdir(parents=True)
    manual = nested / "AVAST SEIALES.txt"
    manual.write_text("unknown")

    _, plan = scan_and_plan(settings, database, root)
    plan_rows = rows(database, plan.id)
    assert next(row for row in plan_rows if row["source"] == str(manual))[
        "action"
    ] == "MANUAL_REVIEW"
    removable = {
        Path(row["source"])
        for row in plan_rows
        if row["action"] == "REMOVE_EMPTY_DIRECTORY"
    }
    assert not {parent, parent / "old", nested} & removable


def test_symlink_changed_after_scan_is_protected(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    target = root / "08_TRAMITES" / "target.pdf"
    source = root / "legacy" / "source.pdf"
    target.parent.mkdir()
    source.parent.mkdir()
    target.write_bytes(b"target")
    source.write_bytes(b"source")
    scan = Scanner(settings, database).scan([root])
    source.unlink()
    source.symlink_to(target)

    plan = ConsolidationPlanner(settings, database, scan.run_id).build()

    manual = action_row(database, plan.id, "MANUAL_REVIEW")
    assert manual["source"] == str(source)
    assert "symlink" in manual["reason"]
    assert source.is_symlink()


def test_changed_source_after_plan_is_skipped(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    source = root / "legacy" / "cedula.png"
    source.parent.mkdir()
    source.write_bytes(b"original")
    _, plan = scan_and_plan(settings, database, root)
    source.write_bytes(b"changed!")

    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert result.skipped >= 1
    assert source.read_bytes() == b"changed!"
    assert database.scalar(
        "SELECT status FROM consolidation_items WHERE action='MOVE_TO_CANONICAL'"
    ) == "SKIPPED_CHANGED"


def test_missing_canonical_after_plan_preserves_legacy_duplicate(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    legacy = root / "legacy" / "energia-copy.jpg"
    canonical.parent.mkdir()
    legacy.parent.mkdir()
    canonical.write_bytes(b"same")
    legacy.write_bytes(b"same")
    _, plan = scan_and_plan(settings, database, root)
    canonical.unlink()

    result = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert result.deleted == 0 and result.skipped >= 1
    assert legacy.exists()


def test_repeated_execution_is_idempotent_and_legacy_folder_disappears(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    legacy = root / "legacy" / "energia-copy.jpg"
    canonical.parent.mkdir()
    legacy.parent.mkdir()
    canonical.write_bytes(b"same")
    legacy.write_bytes(b"same")
    _, plan = scan_and_plan(settings, database, root)

    first = ConsolidationExecutor(database, plan.id).execute(dry_run=False)
    second = ConsolidationExecutor(database, plan.id).execute(dry_run=False)

    assert (first.deleted, first.directories_removed) == (1, 1)
    assert second.errors == 0
    assert second.already_done >= 2
    assert canonical.exists()
    assert not legacy.parent.exists()


def test_same_filename_different_hash_moves_with_collision_suffix(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    legacy = root / "legacy" / "energia.jpg"
    canonical.parent.mkdir()
    legacy.parent.mkdir()
    canonical.write_bytes(b"AAAA")
    legacy.write_bytes(b"BBBB")

    _, plan = scan_and_plan(settings, database, root)
    move = action_row(database, plan.id, "MOVE_TO_CANONICAL")

    assert plan.safe_deletes == 0
    assert Path(move["destination"]).name == "energia__001.jpg"
    assert canonical.read_bytes() == b"AAAA"


def test_root_level_loose_duplicate_and_unique_file_are_both_handled(setup) -> None:
    settings, database = setup
    root = personal_root(settings)
    canonical = root / "06_SERVICIOS_Y_RESIDENCIA" / "energia.jpg"
    duplicate = root / "energia-copy.jpg"
    unique = root / "Fecha (2).docx"
    canonical.parent.mkdir()
    canonical.write_bytes(b"same")
    duplicate.write_bytes(b"same")
    unique.write_bytes(b"unique")

    _, plan = scan_and_plan(settings, database, root)
    by_source = {row["source"]: row for row in rows(database, plan.id)}

    assert by_source[str(duplicate)]["action"] == "SAFE_DELETE_DUPLICATE"
    assert by_source[str(unique)]["action"] == "MOVE_TO_CANONICAL"
    assert Path(by_source[str(unique)]["destination"]).parts[-2] == "99_PARA_REVISAR"


def test_consolidation_dry_run_and_cli_report_do_not_modify_files(setup, tmp_path: Path) -> None:
    settings, database = setup
    root = personal_root(settings)
    source = root / "legacy" / "cedula.png"
    source.parent.mkdir()
    source.write_bytes(b"unique")
    scan = Scanner(settings, database).scan([root])
    config = tmp_path / "config.yaml"
    config.write_text(
        f"database: {settings.database}\n"
        f"reports_directory: {settings.reports_directory}\n"
        f"destination: {settings.destination}\n"
    )
    runner = CliRunner()

    planned = runner.invoke(
        app,
        ["consolidation-plan", "--config", str(config), "--run", str(scan.run_id)],
    )
    plan_id = database.scalar("SELECT MAX(id) FROM consolidation_plans")
    preview = runner.invoke(
        app,
        ["consolidate", "--config", str(config), "--plan", str(plan_id), "--dry-run"],
    )
    shortcut = runner.invoke(
        app,
        [
            "consolidate",
            "--config",
            str(config),
            "--run",
            str(scan.run_id),
            "--dry-run",
        ],
    )

    assert planned.exit_code == 0, planned.output
    assert preview.exit_code == 0, preview.output
    assert shortcut.exit_code == 0, shortcut.output
    assert "Consolidation plan ID:" in shortcut.output
    assert "Consolidation dry-run" in preview.output
    assert "Unique files to move: 1" in preview.output
    assert (settings.reports_directory / f"consolidation_plan_{plan_id}.csv").exists()
    assert source.exists()
