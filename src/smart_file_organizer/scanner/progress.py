from __future__ import annotations

from types import TracebackType
from typing import Self

from rich.console import Console, ConsoleOptions, Group, RenderResult
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from .filesystem import ProgressEvent


def human_size(value: float, suffix: str = "") -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1000 or unit == "TB":
            return f"{amount:.1f} {unit}{suffix}"
        amount /= 1000
    return f"{amount:.1f} TB{suffix}"


def duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ScanProgressDisplay:
    def __init__(self, console: Console):
        self.event: ProgressEvent | None = None
        self.live = Live(
            self,
            console=console,
            refresh_per_second=4,
            transient=True,
            redirect_stdout=False,
            redirect_stderr=False,
        )

    def __enter__(self) -> Self:
        self.live.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.live.stop()

    def update(self, event: ProgressEvent) -> None:
        # Keep the per-file hot path to one assignment. Rich builds the table at 4 Hz.
        self.event = event
        self.live.update(self, refresh=False)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        if self.event is None:
            yield Panel("Preparing scan…", title="Smart File Organizer")
            return
        yield self._render(self.event)

    @staticmethod
    def _render(event: ProgressEvent) -> Panel:
        summary = event.summary
        metrics = Table.grid(padding=(0, 2))
        metrics.add_column(style="cyan", min_width=25)
        metrics.add_column(justify="right")
        for label, value in (
            ("Files discovered", f"{summary.discovered:,}"),
            ("Files processed", f"{summary.processed:,}"),
            ("Already known / unchanged", f"{summary.unchanged:,}"),
            ("Reclassified", f"{summary.reclassified:,}"),
            ("New", f"{summary.new:,}"),
            ("Changed", f"{summary.changed:,}"),
            ("Photos", f"{summary.photos:,}"),
            ("Videos", f"{summary.videos:,}"),
            ("Documents", f"{summary.documents:,}"),
            ("Other", f"{summary.other:,}"),
            ("Excluded directories", f"{summary.excluded_directories:,}"),
            ("Errors", f"{summary.errors:,}"),
            ("Processed size", human_size(summary.processed_size)),
            ("Elapsed", duration(summary.elapsed)),
            ("Rate", f"{summary.files_per_second:.1f} files/s"),
        ):
            metrics.add_row(label, value)
        source = str(event.source) if event.source else "Preparing"
        current = str(event.current) if event.current else "—"
        heading = (
            f"[bold]{event.phase}[/bold]\n"
            f"Run {summary.run_id} · Source {event.source_index}/{event.source_count}: "
            f"[cyan]{source}[/cyan]"
        )
        return Panel(
            Group(heading, metrics, f"\n[dim]Current:[/dim]\n{current}"),
            title="Smart File Organizer",
            border_style="blue",
        )
