from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .cleanup import CleanupExecutor, CleanupPlanner
from .config import Settings, load_config
from .consolidation import ConsolidationExecutor, ConsolidationPlanner
from .database import Database
from .duplicates import DuplicateFinder
from .organizer import Executor, Planner
from .reports import ReportWriter
from .scanner import Scanner
from .scanner.progress import ScanProgressDisplay, duration

app = typer.Typer(
    name="sfo",
    help="Safely inventory, classify, and organize personal files.",
    no_args_is_help=True,
)
console = Console()


def version_callback(value: bool) -> None:
    if value:
        console.print(f"sfo {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool | None, typer.Option("--version", callback=version_callback, is_eager=True)
    ] = None,
) -> None:
    """Smart File Organizer: conservative by design, auditable by default."""


def context(config: Path | None) -> tuple[Settings, Database, ReportWriter]:
    try:
        settings = load_config(config)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--config") from exc
    database = Database(settings.database)
    database.initialize()
    return settings, database, ReportWriter(database, settings.reports_directory)


@app.command()
def scan(
    source: Annotated[
        list[Path] | None, typer.Option("--source", help="Source directory; repeatable")
    ] = None,
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    refresh_metadata: Annotated[
        bool,
        typer.Option(
            "--refresh-metadata",
            help="Refresh optional image/video metadata for physically unchanged files",
        ),
    ] = False,
) -> None:
    """Inventory files. This command never moves, copies, renames, or deletes files."""
    settings, database, reports = context(config)
    sources = select_sources(source, settings.sources)
    if not sources:
        raise typer.BadParameter("Provide at least one --source or configure sources")
    display = ScanProgressDisplay(console)
    scanner = (
        Scanner(
            settings,
            database,
            progress=display.update,
            refresh_metadata=True,
        )
        if refresh_metadata
        else Scanner(settings, database, progress=display.update)
    )
    try:
        with display:
            summary = scanner.scan(sources)
            if not summary.interrupted:
                reports.inventory()
                reports.errors()
                reports.ignored()
    except NotADirectoryError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(2) from exc
    title = (
        "Smart File Organizer — Scan interrupted"
        if summary.interrupted
        else "Smart File Organizer — Scan complete"
    )
    table = Table(title=title)
    table.add_column("Metric")
    table.add_column("Count", justify="right")
    for label, value in (
        ("Files discovered", summary.discovered),
        ("Files processed", summary.processed),
        ("Already known / unchanged", summary.unchanged),
        ("Reclassified", summary.reclassified),
        ("New", summary.new),
        ("Changed", summary.changed),
        ("Excluded directories", summary.excluded_directories),
        ("Ignored files", summary.ignored_files),
        ("Errors", summary.errors),
    ):
        table.add_row(label, f"{value:,}")
    table.add_section()
    for label, value in (
        ("Photos", summary.photos),
        ("Videos", summary.videos),
        ("Documents", summary.documents),
        ("Other", summary.other),
    ):
        table.add_row(label, f"{value:,}")
    console.print(table)
    console.print(f"Scan run: [bold]{summary.run_id}[/bold]")
    for index, selected_source in enumerate(sources, start=1):
        console.print(
            f"Source {index}/{len(sources)}: {selected_source.expanduser().resolve(strict=False)}"
        )
    console.print(f"Elapsed time: {duration(summary.elapsed)}")
    console.print(f"Rate: {summary.files_per_second:.1f} files/s")
    console.print(f"Throughput: {human_size(int(summary.bytes_per_second))}/s")
    console.print(f"Metadata failures: {summary.metadata_failures:,}")
    console.print(
        f"ExifTool calls/processes: {summary.exiftool_calls:,}/{summary.exiftool_processes:,}"
    )
    console.print(f"ffprobe calls: {summary.ffprobe_calls:,}")
    console.print(f"Database writes: {summary.database_writes:,}")
    if summary.reclassified:
        if refresh_metadata:
            console.print("[yellow]Metadata and classification refreshed.[/yellow]")
        else:
            console.print("[yellow]Classification refreshed due to rules/version change.[/yellow]")
    if refresh_metadata:
        console.print("[yellow]Optional media metadata refresh requested.[/yellow]")
    for warning in sorted(scanner.warnings):
        console.print(f"[yellow]Warning:[/yellow] {warning}")
    if summary.interrupted:
        console.print("\n[yellow]Scan interrupted by user.[/yellow]")
        console.print("Progress saved. Run the same command to resume.")
        raise typer.Exit(130)


@app.command()
def duplicates(
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    run_id: Annotated[int | None, typer.Option("--run", min=1)] = None,
    source: Annotated[Path | None, typer.Option("--source")] = None,
    against_inventory: Annotated[
        bool, typer.Option("--against-inventory", help="Compare scope with all inventory")
    ] = False,
) -> None:
    """Find exact duplicates using equal size and SHA256. Never deletes files."""
    if (run_id is None) == (source is None):
        raise typer.BadParameter("Provide exactly one scope: --run or --source")
    settings, database, reports = context(config)
    try:
        finder = DuplicateFinder(
            settings,
            database,
            run_id=run_id,
            source=source,
            against_inventory=against_inventory,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    with console.status("[bold]HASHING[/bold] scoped duplicate candidates…"):
        errors = finder.calculate_candidate_hashes()
    summary = finder.summarize()
    scope_name = f"run_{run_id}" if run_id is not None else "source"
    comparison = "inventory" if against_inventory else "within"
    path = reports.duplicates(finder.rows(), f"{scope_name}_{comparison}")
    console.print(
        "Comparison: "
        + ("scope against entire inventory" if against_inventory else "inside scope only")
    )
    console.print(f"Exact duplicate groups: [bold]{summary.groups:,}[/bold]")
    console.print(f"Files in groups: {summary.files:,}")
    console.print(f"Potential savings: {human_size(summary.potential_savings)}")
    console.print(f"Report: {path}")
    if errors:
        console.print(f"[yellow]Hash errors: {errors}[/yellow]")


@app.command("duplicate-cleanup-plan")
def duplicate_cleanup_plan(
    run_id: Annotated[int, typer.Option("--run", min=1)],
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
) -> None:
    """Create a persistent, non-deleting exact-duplicate cleanup plan."""
    settings, database, reports = context(config)
    try:
        summary = CleanupPlanner(settings, database, run_id).build()
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--run") from exc
    report = reports.duplicate_cleanup_plan(summary.id)
    console.print(f"Duplicate cleanup plan ID: [bold]{summary.id}[/bold]")
    console.print(f"Run: {summary.run_id}")
    console.print(f"Groups: {summary.groups:,}")
    console.print(f"Canonical files kept: {summary.canonicals:,}")
    console.print(f"Exact duplicates eligible for deletion: {summary.eligible:,}")
    console.print(f"Manual review: {summary.manual_review:,}")
    console.print(f"Bundle assets protected: {summary.bundle_protected:,}")
    console.print(f"Potential savings: {human_size(summary.potential_savings)}")
    console.print(f"Report: {report}")


@app.command("duplicate-cleanup")
def duplicate_cleanup(
    plan_id: Annotated[int, typer.Option("--plan", min=1)],
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run/--execute", help="Preview by default")] = True,
) -> None:
    """Preview or explicitly execute a persisted exact-duplicate cleanup plan."""
    _, database, reports = context(config)
    try:
        summary = CleanupExecutor(database, plan_id).execute(dry_run=dry_run)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--plan") from exc
    title = "Duplicate cleanup dry-run" if dry_run else "Duplicate cleanup complete"
    console.print(f"[bold]{title}[/bold]")
    console.print(f"Groups: {summary.groups:,}")
    console.print(f"Canonical files kept: {summary.canonicals:,}")
    console.print(f"Exact duplicates eligible for deletion: {summary.eligible:,}")
    console.print(f"Manual review: {summary.manual_review:,}")
    console.print(f"Bundle assets protected: {summary.bundle_protected:,}")
    console.print(f"Potential savings: {human_size(summary.potential_savings)}")
    console.print(f"Deleted: {summary.deleted:,}")
    console.print(f"Skipped: {summary.skipped:,}")
    console.print(f"Already deleted: {summary.already_deleted:,}")
    console.print(f"errors: {summary.errors:,}")
    report = reports.duplicate_cleanup_plan(plan_id)
    console.print(f"Report: {report}")
    if summary.errors:
        raise typer.Exit(1)


def print_consolidation_summary(summary, *, dry_run: bool) -> None:
    title = "Consolidation dry-run" if dry_run else "Consolidation complete"
    console.print(f"[bold]{title}[/bold]")
    console.print(f"Legacy files inspected: {summary.legacy_files:,}")
    console.print(f"Safe duplicate deletes: {summary.safe_deletes:,}")
    console.print(f"Unique files to move: {summary.moves:,}")
    console.print(f"Manual review: {summary.manual_review:,}")
    console.print(f"Bundle assets protected: {summary.bundle_protected:,}")
    console.print(f"Empty directories removable: {summary.removable_directories:,}")
    console.print(f"Potential savings: {human_size(summary.potential_savings)}")
    if hasattr(summary, "deleted"):
        console.print(f"Deleted: {summary.deleted:,}")
        console.print(f"Moved: {summary.moved:,}")
        console.print(f"Directories removed: {summary.directories_removed:,}")
        console.print(f"Already completed: {summary.already_done:,}")
        console.print(f"Skipped: {summary.skipped:,}")
        console.print(f"errors: {summary.errors:,}")


@app.command("consolidation-plan")
def consolidation_plan(
    run_id: Annotated[int, typer.Option("--run", min=1)],
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
) -> None:
    """Create a persistent post-reorganization consolidation plan."""
    settings, database, reports = context(config)
    try:
        summary = ConsolidationPlanner(settings, database, run_id).build()
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--run") from exc
    report = reports.consolidation_plan(summary.id)
    console.print(f"Consolidation plan ID: [bold]{summary.id}[/bold]")
    print_consolidation_summary(summary, dry_run=True)
    console.print(f"Report: {report}")


@app.command("consolidate")
def consolidate(
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    run_id: Annotated[int | None, typer.Option("--run", min=1)] = None,
    plan_id: Annotated[int | None, typer.Option("--plan", min=1)] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run/--execute", help="Preview by default")] = True,
) -> None:
    """Preview or explicitly execute a persisted consolidation plan."""
    if (run_id is None) == (plan_id is None):
        raise typer.BadParameter("Provide exactly one of --run or --plan")
    if not dry_run and run_id is not None:
        raise typer.BadParameter(
            "Real consolidation requires a separately reviewed --plan", param_hint="--plan"
        )
    settings, database, reports = context(config)
    if run_id is not None:
        try:
            plan_summary = ConsolidationPlanner(settings, database, run_id).build()
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--run") from exc
        plan_id = plan_summary.id
        console.print(f"Consolidation plan ID: [bold]{plan_id}[/bold]")
    assert plan_id is not None
    try:
        summary = ConsolidationExecutor(database, plan_id).execute(dry_run=dry_run)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--plan") from exc
    print_consolidation_summary(summary, dry_run=dry_run)
    report = reports.consolidation_plan(plan_id)
    console.print(f"Report: {report}")
    if summary.errors:
        raise typer.Exit(1)


@app.command()
def plan(
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    destination: Annotated[Path | None, typer.Option("--destination")] = None,
    run_id: Annotated[int | None, typer.Option("--run", min=1)] = None,
    source: Annotated[Path | None, typer.Option("--source")] = None,
    internal_reorganize: Annotated[
        bool,
        typer.Option(
            "--internal-reorganize",
            help="Plan safe moves for sources already inside destination",
        ),
    ] = False,
) -> None:
    """Create an auditable organization plan without changing source files."""
    if (run_id is None) == (source is None):
        raise typer.BadParameter("Planning requires exactly one scope: --run or --source")
    settings, database, reports = context(config)
    target = destination or settings.destination
    if target is None:
        raise typer.BadParameter("Provide --destination or configure destination")
    try:
        summary = Planner(
            database,
            target,
            run_id=run_id,
            source=source,
            internal_reorganize=internal_reorganize,
        ).build()
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    path = reports.plan(summary.id)
    console.print(f"Plan ID: [bold]{summary.id}[/bold]")
    if summary.scan_run_id is not None:
        console.print(f"Created from scan run: {summary.scan_run_id}")
    else:
        console.print(f"Source scope: {summary.source_scope}")
    console.print(f"Operations: [bold]{summary.operations:,}[/bold]")
    console.print(f"Mode: {summary.mode}")
    console.print(f"COPY: {summary.copies:,}")
    console.print(f"MOVE: {summary.moves:,}")
    console.print(f"EXACT_DUPLICATE: {summary.exact_duplicates:,}")
    console.print(f"ALREADY_ORGANIZED: {summary.already_organized:,}")
    console.print(
        f"CANONICAL_CLASSIFICATION_CONFLICT: {summary.classification_conflicts:,}"
    )
    console.print(f"LOW_CONFIDENCE_REVIEW: {summary.review:,}")
    duplicate_label = (
        "Potential duplicate cleanup"
        if summary.mode == "INTERNAL_REORGANIZATION"
        else "Potential duplicate copies avoided"
    )
    console.print(f"{duplicate_label}: {human_size(summary.duplicate_bytes_avoided)}")
    console.print(f"Report: {path}")
    if summary.mode == "INTERNAL_REORGANIZATION":
        cleanup_report = reports.duplicate_cleanup_candidates(summary.id)
        console.print(f"Duplicate cleanup candidates: {cleanup_report}")
        if summary.classification_conflicts:
            conflict_report = reports.duplicate_classification_conflicts(summary.id)
            console.print(f"Duplicate classification conflicts: {conflict_report}")


@app.command()
def organize(
    plan_id: Annotated[int, typer.Option("--plan", min=1)],
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run/--execute", help="Preview by default")] = True,
    mode: Annotated[str, typer.Option(help="copy (default) or move")] = "copy",
) -> None:
    """Execute the stored plan. Defaults to a non-modifying dry-run."""
    if mode not in {"copy", "move"}:
        raise typer.BadParameter("Mode must be 'copy' or 'move'", param_hint="--mode")
    _, database, report_writer = context(config)
    try:
        result = Executor(database, plan_id).execute(dry_run=dry_run, mode=mode)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--plan") from exc
    label = "Dry-run complete" if dry_run else "Organization complete"
    console.print(f"[bold]{label}[/bold] for plan {plan_id}: {result.planned:,} planned")
    if dry_run:
        console.print(f"Would copy: {result.would_copy:,}")
        console.print(f"Would move: {result.would_move:,}")
        console.print(f"Exact duplicates skipped: {result.duplicates:,}")
        console.print(f"Already organized: {result.already_organized:,}")
        console.print(f"Classification conflicts: {result.classification_conflicts:,}")
        console.print(f"errors={result.errors:,}")
    else:
        console.print(
            f"copied={result.copied:,} moved={result.moved:,} "
            f"duplicates={result.duplicates:,} "
            f"classification_conflicts={result.classification_conflicts:,} "
            f"errors={result.errors:,}"
        )
    for message in result.messages:
        console.print(f"[yellow]{message}[/yellow]")
    if result.errors:
        for detail in result.error_details:
            console.print("[red bold]ERROR[/red bold]")
            console.print(f"Source: {detail.source}")
            console.print(f"Destination: {detail.destination}")
            console.print(f"Reason: {detail.reason}")
        error_report = report_writer.errors()
        console.print(f"Errors report: {error_report}")
        raise typer.Exit(1)


@app.command()
def reports(
    config: Annotated[Path | None, typer.Option("--config", exists=True, dir_okay=False)] = None,
) -> None:
    """Regenerate all CSV reports from the audit database."""
    _, _, writer = context(config)
    writer.all()
    console.print(f"Reports written to {writer.directory}")


def human_size(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TiB"


def select_sources(cli_sources: list[Path] | None, configured: list[Path]) -> list[Path]:
    """CLI sources are an exclusive override of configured sources."""
    return cli_sources if cli_sources else configured


if __name__ == "__main__":
    app()
