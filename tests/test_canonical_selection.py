from __future__ import annotations

import csv
import json
from pathlib import Path

from typer.testing import CliRunner

from smart_file_organizer.cli import app
from smart_file_organizer.duplicates import sha256_file
from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer import Executor, Planner
from smart_file_organizer.reports import ReportWriter


def add_classified(
    database,
    path: Path,
    category: str,
    subcategory: str,
    confidence: float,
    reasons: list[str],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"exact duplicate content")
    stat = path.stat()
    database.upsert_file(
        FileRecord(
            path,
            path.name,
            path.suffix.lower(),
            "application/pdf",
            stat.st_size,
            None,
            None,
            None,
            "DOCUMENT",
            sha256=sha256_file(path),
            category=category,
            subcategory=subcategory,
            classification_confidence=confidence,
            classification_reason=json.dumps(reasons),
            mtime_ns=stat.st_mtime_ns,
        )
    )


def plan_rows(database, plan_id: int):
    return list(database.rows("SELECT * FROM plans WHERE plan_id=? ORDER BY id", (plan_id,)))


def build_internal(settings, database, root: Path):
    return Planner(
        database,
        settings.destination,
        source=root,
        internal_reorganize=True,
    ).build()


def test_semantic_classification_beats_shallower_review_source(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    review = root / "imprimir" / "92290045416CC123.pdf"
    semantic = root / "doc" / "CERTIFICADOS" / "diploma informatica basica.pdf"
    add_classified(
        database,
        review,
        "01_DOCUMENTOS_PERSONALES",
        "99_PARA_REVISAR",
        0.95,
        ["source_directory=01_DOCUMENTOS_PERSONALES"],
    )
    add_classified(
        database,
        semantic,
        "02_ESTUDIO_Y_FORMACION",
        "Certificaciones",
        0.96,
        ["source_directory=CERTIFICADOS", "semantic_match=diploma+informatica"],
    )

    plan = build_internal(settings, database, root)
    by_source = {row["source"]: row for row in plan_rows(database, plan.id)}

    assert by_source[str(semantic)]["operation"] == "MOVE"
    assert by_source[str(review)]["operation"] == "EXACT_DUPLICATE"
    assert by_source[str(review)]["canonical_source"] == str(semantic)
    assert by_source[str(review)]["canonical_destination"] == by_source[str(semantic)][
        "destination"
    ]


def test_already_organized_beats_other_strong_semantic_candidate(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    organized = (
        root
        / "02_ESTUDIOS_Y_TITULOS"
        / "Tecnologia"
        / "diploma_tecnologia.pdf"
    )
    semantic = root / "incoming" / "diploma descriptivo.pdf"
    add_classified(
        database,
        organized,
        "01_DOCUMENTOS_PERSONALES",
        "02_ESTUDIOS_Y_TITULOS/Tecnologia",
        0.98,
        ["canonical_directory=02_ESTUDIOS_Y_TITULOS/Tecnologia"],
    )
    add_classified(
        database,
        semantic,
        "02_ESTUDIO_Y_FORMACION",
        "Certificaciones",
        0.99,
        ["semantic_match=diploma+tecnologia"],
    )

    plan = build_internal(settings, database, root)
    by_source = {row["source"]: row for row in plan_rows(database, plan.id)}

    assert by_source[str(organized)]["operation"] == "ALREADY_ORGANIZED"
    assert by_source[str(semantic)]["operation"] == "EXACT_DUPLICATE"
    assert by_source[str(semantic)]["canonical_source"] == str(organized)


def test_one_strong_candidate_is_shared_by_all_group_members(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    weak_a = root / "a.pdf"
    weak_b = root / "nested" / "b.pdf"
    strong = root / "deep" / "CERTIFICADOS" / "certificate.pdf"
    for path in (weak_a, weak_b):
        add_classified(
            database,
            path,
            "01_DOCUMENTOS_PERSONALES",
            "99_PARA_REVISAR",
            0.95,
            ["source_directory=01_DOCUMENTOS_PERSONALES"],
        )
    add_classified(
        database,
        strong,
        "02_ESTUDIO_Y_FORMACION",
        "Certificaciones",
        0.96,
        ["semantic_match=certificado+informatica"],
    )

    plan = build_internal(settings, database, root)
    rows = plan_rows(database, plan.id)
    canonical = next(row for row in rows if row["operation"] == "MOVE")
    duplicates = [row for row in rows if row["operation"] == "EXACT_DUPLICATE"]

    assert canonical["source"] == str(strong)
    assert len(duplicates) == 2
    assert {row["canonical_source"] for row in duplicates} == {str(strong)}
    assert {row["canonical_destination"] for row in duplicates} == {
        canonical["destination"]
    }


def test_equally_strong_incompatible_destinations_are_unresolved_conflict(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    copnia = root / "incoming" / "copnia.pdf"
    degree = root / "other" / "acta.pdf"
    add_classified(
        database,
        copnia,
        "01_DOCUMENTOS_PERSONALES",
        "04_PROFESIONALES/COPNIA",
        0.98,
        ["semantic_match=copnia"],
    )
    add_classified(
        database,
        degree,
        "01_DOCUMENTOS_PERSONALES",
        "02_ESTUDIOS_Y_TITULOS/Otros",
        0.98,
        ["semantic_match=acta de grado"],
    )

    plan = build_internal(settings, database, root)
    rows = plan_rows(database, plan.id)
    preview = Executor(database, plan.id).execute(dry_run=True, mode="move")
    report = ReportWriter(
        database, settings.reports_directory
    ).duplicate_classification_conflicts(plan.id)
    with report.open(newline="") as handle:
        conflicts = list(csv.DictReader(handle))

    assert plan.classification_conflicts == 2
    assert {row["operation"] for row in rows} == {
        "CANONICAL_CLASSIFICATION_CONFLICT"
    }
    assert preview.would_move == 0
    assert preview.classification_conflicts == 2
    assert copnia.exists() and degree.exists()
    assert len({row["canonical_source"] for row in rows}) == 1
    assert len({row["canonical_destination"] for row in rows}) == 1
    assert len(conflicts) == 2
    assert {row["resolution"] for row in conflicts} == {"UNRESOLVED_NO_MOVE"}


def test_path_depth_is_only_a_late_tiebreaker(setup) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    shallow = root / "certificate.pdf"
    deep = root / "a" / "b" / "descriptive-certificate.pdf"
    for path in (shallow, deep):
        add_classified(
            database,
            path,
            "02_ESTUDIO_Y_FORMACION",
            "Certificaciones",
            0.96,
            ["semantic_match=certificado+informatica"],
        )

    plan = build_internal(settings, database, root)
    rows = plan_rows(database, plan.id)
    canonical = next(row for row in rows if row["operation"] == "MOVE")

    assert canonical["source"] == str(shallow)
    assert next(row for row in rows if row["source"] == str(deep))[
        "canonical_source"
    ] == str(shallow)


def test_cli_generates_conflict_report_for_internal_plan(setup, tmp_path: Path) -> None:
    settings, database = setup
    root = settings.destination / "01_DOCUMENTOS_PERSONALES"
    first = root / "incoming" / "copnia.pdf"
    second = root / "other" / "acta.pdf"
    add_classified(
        database,
        first,
        "01_DOCUMENTOS_PERSONALES",
        "04_PROFESIONALES/COPNIA",
        0.98,
        ["semantic_match=copnia"],
    )
    add_classified(
        database,
        second,
        "01_DOCUMENTOS_PERSONALES",
        "02_ESTUDIOS_Y_TITULOS/Otros",
        0.98,
        ["semantic_match=acta de grado"],
    )
    config = tmp_path / "config.yaml"
    config.write_text(
        f"database: {settings.database}\n"
        f"reports_directory: {settings.reports_directory}\n"
        f"destination: {settings.destination}\n"
    )

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "--config",
            str(config),
            "--source",
            str(root),
            "--internal-reorganize",
        ],
    )
    plan_id = database.scalar("SELECT MAX(id) FROM organization_plans")

    assert result.exit_code == 0, result.output
    assert "CANONICAL_CLASSIFICATION_CONFLICT: 2" in result.output
    assert "Duplicate classification conflicts:" in result.output
    assert (
        settings.reports_directory / f"duplicate_classification_conflicts_{plan_id}.csv"
    ).exists()
