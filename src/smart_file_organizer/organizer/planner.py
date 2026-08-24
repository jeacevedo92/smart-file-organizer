from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

from ..database import Database
from ..duplicates import sha256_file
from ..models import PlanItem, PlanSummary

BUNDLE_FILE_TYPES = {
    "PRESERVED_BUNDLE_ASSET",
    "WEB_ARCHIVE_ASSET",
    "PROTECTED_BUNDLE_ASSET",
}


def parse_year_month(value: str | None) -> tuple[str, str] | None:
    if not value:
        return None
    match = re.match(r"^(\d{4})[:-](\d{2})", value)
    if not match:
        return None
    year, month = match.groups()
    if not 1 <= int(month) <= 12:
        return None
    return year, f"{year}-{month}"


def unique_destination(
    candidate: Path, reserved: set[Path], source_hash: str | None
) -> tuple[Path, str]:
    if candidate not in reserved and not candidate.exists():
        reserved.add(candidate)
        return candidate, "COPY"
    if candidate.exists() and candidate.is_file() and source_hash:
        try:
            if sha256_file(candidate) == source_hash:
                reserved.add(candidate)
                return candidate, "DUPLICATE"
        except OSError:
            pass
    counter = 1
    while True:
        renamed = candidate.with_name(f"{candidate.stem}__{counter:03d}{candidate.suffix}")
        if renamed not in reserved and not renamed.exists():
            reserved.add(renamed)
            return renamed, "COPY"
        counter += 1


def escaped_like_prefix(path: Path) -> str:
    value = str(path).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    separator = os.sep.replace("\\", "\\\\")
    return f"{value}{separator}%"


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def canonical_path_key(path: Path) -> tuple[int, int, str, str]:
    value = str(path)
    return len(path.parts), len(value), value.casefold(), value


class Planner:
    def __init__(
        self,
        database: Database,
        destination: Path,
        *,
        run_id: int | None = None,
        source: Path | None = None,
        internal_reorganize: bool = False,
    ):
        if (run_id is None) == (source is None):
            raise ValueError("Planning requires exactly one scope: run_id or source")
        self.database = database
        self.destination = destination.resolve(strict=False)
        self.run_id = run_id
        self.source_scope = source.expanduser().resolve(strict=False) if source else None
        self.internal_reorganize = internal_reorganize
        self.mode = "INTERNAL_REORGANIZATION" if internal_reorganize else "STANDARD"
        self.run_sources: list[Path] = []
        if run_id is not None:
            run = database.scan_run(run_id)
            if run is None:
                raise ValueError(f"Scan run does not exist: {run_id}")
            if run["status"] != "COMPLETED":
                raise ValueError(
                    f"Scan run {run_id} is {run['status']}; only completed runs can be planned"
                )
            self.run_sources = sorted(
                database.scan_run_sources(run_id), key=lambda path: len(path.parts), reverse=True
            )
        if internal_reorganize:
            roots = self.run_sources if run_id is not None else [self.source_scope]
            if not roots or any(root is None or not is_within(root, self.destination) for root in roots):
                raise ValueError(
                    "Internal reorganization requires every source root to be inside destination"
                )

    def build(self) -> PlanSummary:
        plan_id = self.database.create_organization_plan(
            self.destination, self.run_id, self.source_scope, self.mode
        )
        try:
            items = list(self._items())
            count = self.database.insert_plan_items(plan_id, iter(items))
        except BaseException:
            self.database.update_plan_status(plan_id, "FAILED")
            raise
        copies = sum(item.operation == "COPY" for item in items)
        moves = sum(item.operation == "MOVE" for item in items)
        duplicates = sum(item.operation == "EXACT_DUPLICATE" for item in items)
        already_organized = sum(item.operation == "ALREADY_ORGANIZED" for item in items)
        conflicts = sum(
            item.operation == "CANONICAL_CLASSIFICATION_CONFLICT" for item in items
        )
        review = sum(
            item.operation in {"COPY", "MOVE"}
            and (
                item.category == "00_PARA_REVISAR"
                or item.subcategory.startswith("99_PARA_REVISAR")
            )
            for item in items
        )
        avoided = sum(item.size for item in items if item.operation == "EXACT_DUPLICATE")
        return PlanSummary(
            plan_id,
            count,
            self.run_id,
            self.source_scope,
            copies,
            duplicates,
            review,
            avoided,
            moves,
            already_organized,
            self.mode,
            conflicts,
        )

    def _scope_sql(self, columns: str = "f.*") -> tuple[str, tuple]:
        if self.run_id is not None:
            return (
                f"""SELECT {columns} FROM files f
                JOIN scan_run_files srf ON srf.file_id=f.id
                WHERE srf.run_id=? AND f.status != 'SCAN_ERROR'""",
                (self.run_id,),
            )
        assert self.source_scope is not None
        return (
            f"""SELECT {columns} FROM files f WHERE f.status != 'SCAN_ERROR'
            AND (f.source_path=? OR f.source_path LIKE ? ESCAPE '\\')""",
            (str(self.source_scope), escaped_like_prefix(self.source_scope)),
        )

    def _items(self) -> Iterator[PlanItem]:
        query, parameters = self._scope_sql()
        rows = list(self.database.rows(f"{query} ORDER BY f.source_path", parameters))
        scoped_ids = {int(row["id"]) for row in rows}
        bundle_rows = [row for row in rows if row["file_type"] in BUNDLE_FILE_TYPES]
        regular_rows = [row for row in rows if row["file_type"] not in BUNDLE_FILE_TYPES]
        duplicate_of, conflict_of = self._scope_duplicates(regular_rows)
        related_media = self._related_media(regular_rows)
        reserved: set[Path] = set()
        planned_primary: dict[int, PlanItem] = {}

        for row in bundle_rows:
            destination = self._expected_destination(row)
            reserved.add(destination)
            yield self._plan_item(row, destination, "SKIP_BUNDLE")

        primary_rows = [
            row
            for row in regular_rows
            if int(row["id"]) not in duplicate_of and int(row["id"]) not in conflict_of
        ]
        for row in sorted(primary_rows, key=lambda value: canonical_path_key(Path(value["source_path"]))):
            item = self._primary_item(row, scoped_ids, related_media, reserved)
            planned_primary[int(row["id"])] = item
            yield item

        duplicate_rows = [row for row in rows if int(row["id"]) in duplicate_of]
        for row in sorted(
            duplicate_rows, key=lambda value: canonical_path_key(Path(value["source_path"]))
        ):
            canonical = duplicate_of[int(row["id"])]
            canonical_item = planned_primary[int(canonical["id"])]
            yield self._exact_duplicate_item(
                row,
                canonical_item.destination,
                Path(canonical["source_path"]),
            )

        conflict_rows = [row for row in rows if int(row["id"]) in conflict_of]
        for row in sorted(
            conflict_rows, key=lambda value: canonical_path_key(Path(value["source_path"]))
        ):
            selected = conflict_of[int(row["id"])]
            yield self._classification_conflict_item(row, selected)

    def _scope_duplicates(self, rows: list) -> tuple[dict[int, object], dict[int, object]]:
        groups: dict[tuple[int, str], list] = {}
        for row in rows:
            if row["sha256"]:
                groups.setdefault((row["size"], row["sha256"]), []).append(row)
        duplicate_of: dict[int, object] = {}
        conflict_of: dict[int, object] = {}
        for group in groups.values():
            if len(group) < 2:
                continue
            conflict = self._classification_conflict(group)
            if conflict is not None:
                for row in group:
                    conflict_of[int(row["id"])] = conflict
                continue
            canonical = min(group, key=self._canonical_row_key)
            for row in group:
                if row["id"] != canonical["id"]:
                    duplicate_of[int(row["id"])] = canonical
        return duplicate_of, conflict_of

    def _canonical_row_key(self, row) -> tuple:
        source = Path(row["source_path"])
        if not self.internal_reorganize:
            return (0, *canonical_path_key(source))
        quality = self._classification_quality(row)
        return (
            0 if self._is_correctly_organized(row) else 1,
            *(-value for value in quality),
            *canonical_path_key(source),
        )

    def _is_correctly_organized(self, row) -> bool:
        if not self.internal_reorganize:
            return False
        source = Path(row["source_path"])
        return source.resolve(strict=False) == self._expected_destination(row).resolve(
            strict=False
        )

    @staticmethod
    def _classification_reasons(row) -> list[str]:
        try:
            reasons = json.loads(row["classification_reason"] or "[]")
        except (TypeError, json.JSONDecodeError):
            return [str(row["classification_reason"] or "")]
        return reasons if isinstance(reasons, list) else [str(reasons)]

    def _classification_quality(self, row) -> tuple[int, float, int, int, int]:
        reasons = self._classification_reasons(row)
        strong = any(
            reason.startswith(
                ("semantic_match=", "preserved_bundle=", "canonical_directory=", "path_contains=")
            )
            for reason in reasons
        )
        source_context = any(reason.startswith("source_directory=") for reason in reasons)
        signal_quality = 2 if strong else 1 if source_context else 0
        review = row["category"] == "00_PARA_REVISAR" or str(row["subcategory"]).startswith(
            "99_PARA_REVISAR"
        )
        specificity = 1 + len([part for part in str(row["subcategory"]).split("/") if part])
        semantic_priority = max(
            (
                4
                if reason.startswith("preserved_bundle=")
                else 3
                if reason.startswith("semantic_match=")
                else 2
                if reason.startswith(("canonical_directory=", "path_contains="))
                else 0
            )
            for reason in reasons
        ) if reasons else 0
        return (
            signal_quality,
            float(row["classification_confidence"]),
            0 if review else 1,
            specificity,
            semantic_priority,
        )

    def _classification_conflict(self, group: list):
        if not self.internal_reorganize:
            return None
        if any(self._is_correctly_organized(row) for row in group):
            return None
        best_quality = max(self._classification_quality(row) for row in group)
        strongest = [
            row for row in group if self._classification_quality(row) == best_quality
        ]
        if best_quality[0] < 2:
            return None
        destinations = {(row["category"], row["subcategory"]) for row in strongest}
        if len(destinations) < 2:
            return None
        return min(strongest, key=lambda row: canonical_path_key(Path(row["source_path"])))

    def _related_media(self, rows: list) -> dict[tuple[str, str], tuple[Path, str | None, str]]:
        related: dict[tuple[str, str], tuple[Path, str | None, str]] = {}
        media_rows = sorted(rows, key=lambda row: 0 if row["file_type"] == "PHOTO" else 1)
        for row in media_rows:
            if row["file_type"] not in {"PHOTO", "VIDEO"}:
                continue
            source = Path(row["source_path"])
            root = self._source_root(source)
            key = (str(source.parent), source.stem.casefold())
            related.setdefault(
                key,
                (
                    self.destination / self._relative_directory(row, source, root),
                    row["media_date"],
                    row["file_type"],
                ),
            )
        return related

    def _primary_item(
        self,
        row,
        scoped_ids: set[int],
        related_media: dict[tuple[str, str], tuple[Path, str | None, str]],
        reserved: set[Path],
    ) -> PlanItem:
        source = Path(row["source_path"])
        root = self._source_root(source)
        relative = self._relative_directory(row, source, root)
        relationship_key = (str(source.parent), source.stem.casefold())
        related = related_media.get(relationship_key)
        is_related_sidecar = row["file_type"] == "SIDECAR" and related
        is_compatible_live_video = (
            row["file_type"] == "VIDEO"
            and related
            and related[2] == "PHOTO"
            and compatible_media_dates(row["media_date"], related[1])
        )
        directory = (
            related[0]
            if is_related_sidecar or is_compatible_live_video
            else self.destination / relative
        )
        raw_destination = directory / row["filename"]
        if self.internal_reorganize and source.resolve(strict=False) == raw_destination.resolve(
            strict=False
        ):
            item = self._plan_item(row, source, "ALREADY_ORGANIZED")
            item.canonical_source = source
            item.canonical_destination = source
            reserved.add(source)
            return item

        inventory_duplicate = self._published_inventory_duplicate(row, scoped_ids)
        if inventory_duplicate is not None:
            canonical_source, canonical_destination = inventory_duplicate
            reserved.add(canonical_destination)
            return self._exact_duplicate_item(
                row, canonical_destination, canonical_source
            )

        destination, operation = unique_destination(raw_destination, reserved, row["sha256"])
        if operation == "DUPLICATE":
            return self._exact_duplicate_item(
                row,
                destination,
                self._destination_owner(destination, row) or destination,
            )
        return self._plan_item(
            row, destination, "MOVE" if self.internal_reorganize else "COPY"
        )

    def _expected_destination(self, row) -> Path:
        source = Path(row["source_path"])
        root = self._source_root(source)
        return self.destination / self._relative_directory(row, source, root) / row["filename"]

    def _published_inventory_duplicate(
        self, row, scoped_ids: set[int]
    ) -> tuple[Path, Path] | None:
        if not row["sha256"]:
            return None
        candidates = list(
            self.database.rows(
                """SELECT id, source_path, destination_path, file_type FROM files
                WHERE size=? AND sha256=? AND id != ? ORDER BY source_path""",
                (row["size"], row["sha256"], row["id"]),
            )
        )
        candidates.sort(key=lambda value: canonical_path_key(Path(value["source_path"])))
        for candidate in candidates:
            if candidate["file_type"] in BUNDLE_FILE_TYPES:
                continue
            if int(candidate["id"]) in scoped_ids:
                continue
            source = Path(candidate["source_path"])
            published_paths = []
            if candidate["destination_path"]:
                published_paths.append(Path(candidate["destination_path"]))
            if is_within(source, self.destination):
                published_paths.append(source)
            for published in published_paths:
                try:
                    if (
                        published.is_file()
                        and published.stat().st_size == row["size"]
                        and sha256_file(published) == row["sha256"]
                    ):
                        return source, published
                except OSError:
                    continue
        return None

    def _destination_owner(self, destination: Path, row) -> Path | None:
        owners = list(
            self.database.rows(
                """SELECT source_path FROM files WHERE size=? AND sha256=?
                AND (source_path=? OR destination_path=?) ORDER BY source_path""",
                (row["size"], row["sha256"], str(destination), str(destination)),
            )
        )
        owner = next(iter(owners), None)
        return Path(owner["source_path"]) if owner else None

    @staticmethod
    def _plan_item(row, destination: Path, operation: str) -> PlanItem:
        return PlanItem(
            Path(row["source_path"]),
            destination,
            operation,
            row["category"],
            row["subcategory"],
            row["classification_confidence"],
            row["classification_reason"],
            row["size"],
            row["sha256"],
        )

    @staticmethod
    def _exact_duplicate_item(
        row, canonical_destination: Path, canonical_source: Path
    ) -> PlanItem:
        item = Planner._plan_item(row, canonical_destination, "EXACT_DUPLICATE")
        item.canonical_source = canonical_source
        item.canonical_destination = canonical_destination
        return item

    def _classification_conflict_item(self, row, selected) -> PlanItem:
        selected_source = Path(selected["source_path"])
        selected_destination = self._expected_destination(selected)
        item = self._plan_item(
            row,
            self._expected_destination(row),
            "CANONICAL_CLASSIFICATION_CONFLICT",
        )
        item.canonical_source = selected_source
        item.canonical_destination = selected_destination
        return item

    def _source_root(self, source: Path) -> Path:
        if self.source_scope is not None:
            return self.source_scope
        return next((root for root in self.run_sources if is_within(source, root)), source.parent)

    @staticmethod
    def _relative_directory(row, source: Path, source_root: Path) -> Path:
        category = row["category"]
        if category == "04_FOTOS_Y_VIDEOS":
            if row["subcategory"]:
                return Path(category, *row["subcategory"].split("/"))
            date_parts = parse_year_month(row["media_date"])
            return Path(category, *(date_parts or ("SIN_FECHA",)))
        if category == "00_PARA_REVISAR":
            try:
                relative_parent = source.relative_to(source_root).parent
            except ValueError:
                relative_parent = Path()
            return Path(category, relative_parent)
        if row["subcategory"]:
            return Path(category, *row["subcategory"].split("/"))
        return Path(category)


def compatible_media_dates(first: str | None, second: str | None) -> bool:
    """Conservatively relate Live Photo components captured on the same date."""
    if not first or not second:
        return False
    return first[:10].replace(":", "-") == second[:10].replace(":", "-")
