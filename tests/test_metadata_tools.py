from __future__ import annotations

import io
from pathlib import Path

from smart_file_organizer.metadata import extractor, images
from smart_file_organizer.metadata.extractor import MetadataExtractor
from smart_file_organizer.metadata.images import ExifToolSession
from smart_file_organizer.scanner import Scanner


class UnavailableExif:
    calls = 0
    process_starts = 0
    failures = 0

    def extract(self, path):
        return {}, "ExifTool is not installed; image metadata is limited"

    def close(self):
        pass


def test_exiftool_unavailable_has_safe_fallback(monkeypatch) -> None:
    monkeypatch.setattr(images.shutil, "which", lambda name: None)
    session = ExifToolSession()
    values, warning = session.extract(Path("fictional.jpg"))
    assert values == {}
    assert "not installed" in warning
    assert session.calls == 0


def test_ffprobe_unavailable_and_mkv_not_probed() -> None:
    metadata = MetadataExtractor(exiftool=UnavailableExif(), ffprobe_available=False)
    video = metadata.extract(Path("clip.mp4"), ".mp4", "created", "modified")
    uncertain = metadata.extract(Path("movie.mkv"), ".mkv", "created", "modified")
    assert "not installed" in video.warning
    assert uncertain.warning is None
    assert metadata.ffprobe_calls == 0


def test_metadata_failure_does_not_abort_scan(setup, tmp_path: Path, monkeypatch) -> None:
    settings, database = setup
    source = tmp_path / "source"
    source.mkdir()
    (source / "fictional.mp4").write_bytes(b"not a real video")

    def fail(path):
        raise RuntimeError("fictional ffprobe failure")

    monkeypatch.setattr(extractor, "ffprobe_metadata", fail)
    metadata = MetadataExtractor(exiftool=UnavailableExif(), ffprobe_available=True)
    summary = Scanner(settings, database, metadata=metadata).scan([source])
    assert summary.processed == 1
    assert summary.errors == 0
    assert summary.metadata_failures == 1


def test_exiftool_reuses_one_persistent_process(monkeypatch) -> None:
    created = []

    class FakeProcess:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO()
            self.returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.returncode = 0
            return 0

        def terminate(self):
            self.returncode = 0

        def kill(self):
            self.returncode = -9

    def fake_popen(*args, **kwargs):
        process = FakeProcess()
        created.append(process)
        return process

    monkeypatch.setattr(images.subprocess, "Popen", fake_popen)
    session = ExifToolSession(executable="/fictional/exiftool")
    monkeypatch.setattr(session, "_read_response", lambda process, request_id: "[{}]")
    session.extract(Path("one.jpg"))
    session.extract(Path("two.jpg"))
    assert session.calls == 2
    assert session.process_starts == 1
    assert len(created) == 1
    session.close()
