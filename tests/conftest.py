from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from smart_file_organizer.config import Settings
from smart_file_organizer.database import Database


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Settings, Database]:
    settings = Settings(
        database=tmp_path / "state" / "organizer.db",
        reports_directory=tmp_path / "state" / "reports",
        destination=tmp_path / "destination",
    )
    database = Database(settings.database)
    database.initialize()
    return settings, database
