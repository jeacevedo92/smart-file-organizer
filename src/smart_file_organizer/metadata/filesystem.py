from __future__ import annotations

from datetime import UTC, datetime
from os import stat_result


def iso_timestamp(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, UTC).isoformat()


def filesystem_dates(stat: stat_result) -> tuple[str | None, str | None]:
    birth = getattr(stat, "st_birthtime", None)
    return iso_timestamp(birth), iso_timestamp(stat.st_mtime)
