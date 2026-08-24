from __future__ import annotations

import csv
import errno
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smart_file_organizer.classification import Classifier
from smart_file_organizer.cli import app
from smart_file_organizer.duplicates import DuplicateFinder
from smart_file_organizer.organizer import Executor, Planner
from smart_file_organizer.organizer import executor as executor_module
from smart_file_organizer.reports import ReportWriter
from smart_file_organizer.scanner import Scanner


def scan_and_hash(settings, database, source: Path):
    scan = Scanner(settings, database).scan([source])
    assert DuplicateFinder(settings, database, run_id=scan.run_id).calculate_candidate_hashes() == 0
    return scan


def rows(database, plan_id: int):
    return list(database.rows("SELECT * FROM plans WHERE plan_id=? ORDER BY id", (plan_id,)))


def internal_root(settings) -> Path:
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_internal_plan_moves_misplaced_file_and_marks_correct_file(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    misplaced = root / "cedula.png"
    organized = root / "01_IDENTIFICACION" / "Cedula" / "existing.png"
    organized.parent.mkdir(parents=True)
    misplaced.write_bytes(b"front")
    organized.write_bytes(b"back")
    scan = scan_and_hash(settings, database, root)

    summary = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    by_source = {row["source"]: row for row in rows(database, summary.id)}

    assert summary.mode == "INTERNAL_REORGANIZATION"
    assert (summary.moves, summary.already_organized) == (1, 1)
    assert by_source[str(misplaced)]["operation"] == "MOVE"
    assert by_source[str(organized)]["operation"] == "ALREADY_ORGANIZED"
    assert by_source[str(organized)]["destination"] == str(organized)


def test_internal_plan_rejects_source_outside_destination(setup, tmp_path: Path) -> None:
    settings, database = setup
    source = tmp_path / "outside"
    source.mkdir()
    (source / "file.pdf").write_bytes(b"x")
    scan = Scanner(settings, database).scan([source])

    with pytest.raises(ValueError, match="inside destination"):
        Planner(
            database,
            settings.destination,
            run_id=scan.run_id,
            internal_reorganize=True,
        )


def test_internal_different_content_collision_uses_numbered_name(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    misplaced = root / "cedula.png"
    organized = root / "01_IDENTIFICACION" / "Cedula" / "cedula.png"
    organized.parent.mkdir(parents=True)
    misplaced.write_bytes(b"AAAA")
    organized.write_bytes(b"BBBB")
    scan = scan_and_hash(settings, database, root)

    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    by_source = {row["source"]: row for row in rows(database, plan.id)}

    assert by_source[str(organized)]["operation"] == "ALREADY_ORGANIZED"
    assert by_source[str(misplaced)]["operation"] == "MOVE"
    assert Path(by_source[str(misplaced)]["destination"]).name == "cedula__001.png"
    assert organized.read_bytes() == b"BBBB"


def test_internal_exact_duplicate_prefers_organized_canonical_and_keeps_duplicate(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    duplicate = root / "cedula-copy.png"
    canonical = root / "01_IDENTIFICACION" / "Cedula" / "cedula.png"
    canonical.parent.mkdir(parents=True)
    duplicate.write_bytes(b"identical")
    canonical.write_bytes(b"identical")
    scan = scan_and_hash(settings, database, root)

    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    by_source = {row["source"]: row for row in rows(database, plan.id)}
    result = Executor(database, plan.id).execute(dry_run=False, mode="move")

    assert by_source[str(canonical)]["operation"] == "ALREADY_ORGANIZED"
    assert by_source[str(duplicate)]["operation"] == "EXACT_DUPLICATE"
    assert by_source[str(duplicate)]["canonical_source"] == str(canonical)
    assert (result.duplicates, result.already_organized, result.errors) == (1, 1, 0)
    assert duplicate.exists() and canonical.exists()


def test_internal_atomic_move_is_verified_and_removes_source(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    source = root / "cedula.png"
    source.write_bytes(b"identity")
    scan = scan_and_hash(settings, database, root)
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    destination = Path(rows(database, plan.id)[0]["destination"])

    result = Executor(database, plan.id).execute(dry_run=False, mode="move")

    assert (result.moved, result.errors) == (1, 0)
    assert not source.exists()
    assert destination.read_bytes() == b"identity"
    assert database.scalar("SELECT status FROM plans WHERE plan_id=?", (plan.id,)) == "MOVE_OK"


def test_internal_move_enotsup_uses_verified_copy_delete_fallback(
    setup, monkeypatch
) -> None:
    settings, database = setup
    root = internal_root(settings)
    source = root / "cedula.png"
    source.write_bytes(b"identity")
    scan = scan_and_hash(settings, database, root)
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    destination = Path(rows(database, plan.id)[0]["destination"])

    def unsupported_link(_source, _destination):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(executor_module, "atomic_move_noreplace", unsupported_link)
    result = Executor(database, plan.id).execute(dry_run=False, mode="move")

    assert (result.moved, result.errors) == (1, 0)
    assert any("verified copy-delete fallback" in message for message in result.messages)
    assert not source.exists()
    assert destination.read_bytes() == b"identity"


def test_internal_fallback_does_not_require_posix_metadata(setup, monkeypatch) -> None:
    settings, database = setup
    root = internal_root(settings)
    source = root / "cedula.png"
    source.write_bytes(b"identity")
    scan = scan_and_hash(settings, database, root)
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    destination = Path(rows(database, plan.id)[0]["destination"])

    def unsupported(_source, _destination, *args, **kwargs):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(executor_module, "atomic_move_noreplace", unsupported)
    monkeypatch.setattr(executor_module.shutil, "copystat", unsupported)
    result = Executor(database, plan.id).execute(dry_run=False, mode="move")

    assert (result.moved, result.errors) == (1, 0)
    assert not source.exists()
    assert destination.read_bytes() == b"identity"


def test_internal_fallback_failure_cleans_destination_and_preserves_source(
    setup, monkeypatch
) -> None:
    settings, database = setup
    root = internal_root(settings)
    source = root / "cedula.png"
    source.write_bytes(b"identity")
    scan = scan_and_hash(settings, database, root)
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    destination = Path(rows(database, plan.id)[0]["destination"])

    def unsupported_link(_source, _destination):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    def failed_copy(_source, final, _expected_hash):
        final.parent.mkdir(parents=True, exist_ok=True)
        final.write_bytes(b"incomplete")
        final.unlink()
        raise OSError("simulated fallback verification failure")

    monkeypatch.setattr(executor_module, "atomic_move_noreplace", unsupported_link)
    monkeypatch.setattr(Executor, "_safe_copy", staticmethod(failed_copy))
    result = Executor(database, plan.id).execute(dry_run=False, mode="move")

    assert (result.moved, result.errors) == (0, 1)
    assert source.read_bytes() == b"identity"
    assert not destination.exists()
    assert "simulated fallback verification failure" in result.error_details[0].reason
    assert database.scalar("SELECT status FROM plans WHERE plan_id=?", (plan.id,)) == "MOVE_ERROR"


def test_duplicate_cleanup_report_is_audit_only(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    first = root / "cedula.png"
    second = root / "nested" / "cedula-copy.png"
    second.parent.mkdir()
    first.write_bytes(b"same")
    second.write_bytes(b"same")
    scan = scan_and_hash(settings, database, root)
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()

    report = ReportWriter(database, settings.reports_directory).duplicate_cleanup_candidates(
        plan.id
    )
    with report.open(newline="") as handle:
        candidates = list(csv.DictReader(handle))

    assert len(candidates) == 1
    assert candidates[0]["safe_to_review"] == "YES"
    assert "no deletion performed" in candidates[0]["reason"]
    assert first.exists() and second.exists()


@pytest.mark.parametrize(
    ("filename", "subcategory"),
    [
        ("ActaDeGrado.png", "02_ESTUDIOS_Y_TITULOS/Otros"),
        ("constacia colegio.jpg", "02_ESTUDIOS_Y_TITULOS/Colegio"),
        ("agua.jpg", "06_SERVICIOS_Y_RESIDENCIA"),
        ("energia.png", "06_SERVICIOS_Y_RESIDENCIA"),
        ("carta.jpg", "08_TRAMITES/Cartas"),
        (
            "certificado proteccion.pdf",
            "07_SEGUROS_Y_POLIZAS/Pensiones_Y_Afiliaciones",
        ),
    ],
)
def test_new_personal_context_semantics(filename: str, subcategory: str) -> None:
    result = Classifier().classify(Path("/fictional/docs_sqa") / filename, "PHOTO", None)

    assert result.category == "01_DOCUMENTOS_PERSONALES"
    assert result.subcategory == subcategory
    assert result.confidence >= 0.95


def test_utility_name_outside_personal_context_remains_a_photo() -> None:
    result = Classifier().classify(Path("/fictional/photos/agua.jpg"), "PHOTO", None)

    assert result.category == "04_FOTOS_Y_VIDEOS"


def test_hdv_latex_bundle_preserves_relative_tree_and_ignores_resource_forks(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    bundle = root / "HDV"
    archive = bundle / "HDV.zip"
    latex_project = bundle / "HDV"
    nested = latex_project / "sections"
    nested.mkdir(parents=True)
    archive.write_bytes(b"zip")
    (latex_project / "main.tex").write_text("document")
    (latex_project / "moderncv.cls").write_text("class")
    (latex_project / "style.sty").write_text("style")
    photo = nested / "foto.jpg"
    photo.write_bytes(b"photo")
    (latex_project / "._foto.jpg").write_bytes(b"resource fork")
    scan = Scanner(settings, database).scan([root])
    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    by_source = {row["source"]: row for row in rows(database, plan.id)}

    assert str(photo) in by_source
    assert by_source[str(photo)]["subcategory"] == "05_HOJA_DE_VIDA/HDV/HDV/sections"
    assert Path(by_source[str(photo)]["destination"]) == (
        settings.destination
        / "01_DOCUMENTOS_PERSONALES"
        / "05_HOJA_DE_VIDA"
        / "HDV"
        / "HDV"
        / "sections"
        / "foto.jpg"
    )
    assert by_source[str(latex_project / "main.tex")]["category"] == (
        "01_DOCUMENTOS_PERSONALES"
    )
    assert by_source[str(archive)]["subcategory"] == "05_HOJA_DE_VIDA/HDV"
    assert str(latex_project / "._foto.jpg") not in by_source


def test_internal_review_file_can_move_outside_personal_tree(setup) -> None:
    settings, database = setup
    root = internal_root(settings)
    source = root / "Nueva carpeta" / "program.cpp"
    source.parent.mkdir()
    source.write_text("int main() {}")
    scan = Scanner(settings, database).scan([root])

    plan = Planner(
        database, settings.destination, run_id=scan.run_id, internal_reorganize=True
    ).build()
    row = rows(database, plan.id)[0]

    assert row["operation"] == "MOVE"
    assert Path(row["destination"]) == (
        settings.destination / "00_PARA_REVISAR" / "Nueva carpeta" / "program.cpp"
    )


def test_move_mode_requires_internal_plan_and_internal_execution_requires_move(
    setup, tmp_path: Path
) -> None:
    settings, database = setup
    external = tmp_path / "external"
    external.mkdir()
    (external / "file.txt").write_text("text")
    standard_scan = Scanner(settings, database).scan([external])
    standard = Planner(database, settings.destination, run_id=standard_scan.run_id).build()
    with pytest.raises(ValueError, match="requires an INTERNAL_REORGANIZATION"):
        Executor(database, standard.id).execute(dry_run=False, mode="move")

    root = internal_root(settings)
    (root / "cedula.png").write_bytes(b"identity")
    internal_scan = Scanner(settings, database).scan([root])
    internal = Planner(
        database,
        settings.destination,
        run_id=internal_scan.run_id,
        internal_reorganize=True,
    ).build()
    with pytest.raises(ValueError, match="must execute with --mode move"):
        Executor(database, internal.id).execute(dry_run=False, mode="copy")


def test_cli_exposes_internal_summary_cleanup_report_and_move_dry_run(setup, tmp_path) -> None:
    settings, database = setup
    root = internal_root(settings)
    (root / "cedula.png").write_bytes(b"identity")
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
        [
            "plan",
            "--config",
            str(config),
            "--run",
            str(scan.run_id),
            "--internal-reorganize",
        ],
    )
    plan_id = database.scalar("SELECT MAX(id) FROM organization_plans")
    preview = runner.invoke(
        app,
        [
            "organize",
            "--config",
            str(config),
            "--plan",
            str(plan_id),
            "--dry-run",
            "--mode",
            "move",
        ],
    )

    assert planned.exit_code == 0, planned.output
    assert "Mode: INTERNAL_REORGANIZATION" in planned.output
    assert "MOVE: 1" in planned.output
    assert "Potential duplicate cleanup:" in planned.output
    assert "Duplicate cleanup candidates:" in planned.output
    assert (settings.reports_directory / f"duplicate_cleanup_candidates_{plan_id}.csv").exists()
    assert preview.exit_code == 0, preview.output
    assert "Would move: 1" in preview.output
    assert (root / "cedula.png").exists()
