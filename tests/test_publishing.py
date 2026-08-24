from __future__ import annotations

import csv
import errno
import os
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from smart_file_organizer import cli
from smart_file_organizer.duplicates import sha256_file
from smart_file_organizer.models import FileRecord
from smart_file_organizer.organizer import executor as executor_module
from smart_file_organizer.organizer.executor import FALLBACK_MESSAGE, Executor
from smart_file_organizer.organizer.planner import Planner


def add_record(database, path: Path) -> None:
    database.upsert_file(
        FileRecord(
            path,
            path.name,
            path.suffix.lower(),
            None,
            path.stat().st_size,
            None,
            None,
            "2024-08-01T00:00:00+00:00",
            "OTHER",
            category="00_PARA_REVISAR",
            classification_confidence=1.0,
        )
    )


def unsupported_link(source: Path, destination: Path) -> None:
    raise OSError(errno.ENOTSUP, "Operation not supported", destination)


def test_atomic_publish_success(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.txt"
    destination = tmp_path / "published" / "source.txt"
    source.write_bytes(b"atomic content")
    real_link = os.link
    calls = []

    def observed_link(staged, final):
        calls.append((Path(staged), Path(final)))
        real_link(staged, final)

    monkeypatch.setattr(executor_module.os, "link", observed_link)
    publication = Executor._safe_copy(source, destination, sha256_file(source))

    assert publication == "atomic"
    assert calls and calls[0][1] == destination
    assert destination.read_bytes() == b"atomic content"
    assert source.read_bytes() == b"atomic content"
    assert not list(destination.parent.glob("*.sfo-tmp"))


def test_atomic_enotsup_uses_verified_fallback(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.txt"
    destination = tmp_path / "published" / "source.txt"
    source.write_bytes(b"fallback content")
    monkeypatch.setattr(executor_module.os, "link", unsupported_link)

    publication = Executor._safe_copy(source, destination, sha256_file(source))

    assert publication == "fallback"
    assert destination.read_bytes() == source.read_bytes()
    assert sha256_file(destination) == sha256_file(source)
    assert not list(destination.parent.glob("*.sfo-tmp"))


def test_fallback_collision_never_overwrites_and_uses_suffix(setup, tmp_path, monkeypatch) -> None:
    settings, database = setup
    source = tmp_path / "notes.txt"
    source.write_bytes(b"source content")
    add_record(database, source)
    plan = Planner(database, settings.destination, source=source).build()
    intended = settings.destination / "00_PARA_REVISAR" / "notes.txt"
    calls = 0

    def racing_unsupported_link(staged, final):
        nonlocal calls
        calls += 1
        if calls == 1:
            Path(final).write_bytes(b"racing content")
        raise OSError(errno.ENOTSUP, "Operation not supported", final)

    monkeypatch.setattr(executor_module.os, "link", racing_unsupported_link)
    result = Executor(database, plan.id).execute(dry_run=False)

    assert result.errors == 0
    assert result.copied == 1
    assert intended.read_bytes() == b"racing content"
    assert intended.with_name("notes__001.txt").read_bytes() == b"source content"
    assert source.read_bytes() == b"source content"
    assert any(FALLBACK_MESSAGE in message for message in result.messages)


def test_fallback_verification_failure_cleans_destination_and_preserves_source(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.txt"
    destination = tmp_path / "published" / "source.txt"
    source.write_bytes(b"must survive")
    expected_hash = sha256_file(source)
    real_hash = executor_module.sha256_file

    def corrupt_final_hash(path: Path) -> str:
        if Path(path) == destination:
            return "0" * 64
        return real_hash(path)

    monkeypatch.setattr(executor_module.os, "link", unsupported_link)
    monkeypatch.setattr(executor_module, "sha256_file", corrupt_final_hash)

    with pytest.raises(OSError, match="Published file SHA256"):
        Executor._safe_copy(source, destination, expected_hash)

    assert source.read_bytes() == b"must survive"
    assert not destination.exists()
    assert not list(destination.parent.glob("*.sfo-tmp"))


def test_incomplete_fallback_destination_is_removed(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.txt"
    destination = tmp_path / "published" / "source.txt"
    source.write_bytes(b"source remains intact")
    real_copy = shutil.copyfileobj
    copy_calls = 0

    def failing_second_copy(src, dst, length=0):
        nonlocal copy_calls
        copy_calls += 1
        if copy_calls == 2:
            dst.write(b"partial")
            raise OSError("simulated fallback write failure")
        return real_copy(src, dst, length)

    monkeypatch.setattr(executor_module.os, "link", unsupported_link)
    monkeypatch.setattr(executor_module.shutil, "copyfileobj", failing_second_copy)

    with pytest.raises(OSError, match="simulated fallback write failure"):
        Executor._safe_copy(source, destination, sha256_file(source))

    assert source.read_bytes() == b"source remains intact"
    assert not destination.exists()
    assert not list(destination.parent.glob("*.sfo-tmp"))


def test_fallback_exclusive_create_does_not_overwrite(tmp_path: Path) -> None:
    temporary = tmp_path / "verified.tmp"
    destination = tmp_path / "destination.txt"
    temporary.write_bytes(b"new")
    destination.write_bytes(b"existing")

    with pytest.raises(FileExistsError):
        Executor._fallback_publish(
            temporary, destination, temporary.stat().st_size, sha256_file(temporary)
        )

    assert destination.read_bytes() == b"existing"
    assert temporary.read_bytes() == b"new"


def test_cli_prints_execution_error_and_writes_errors_csv(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source = tmp_path / "source.txt"
    source.write_bytes(b"source")
    add_record(database, source)
    plan = Planner(database, settings.destination, source=source).build()
    config = tmp_path / "config.yaml"
    config.write_text(
        f"database: {settings.database}\n"
        f"reports_directory: {settings.reports_directory}\n"
        f"destination: {settings.destination}\n"
    )

    def failing_copy(source_path, destination_path, expected_hash):
        raise OSError(errno.ENOTSUP, "Operation not supported", destination_path)

    monkeypatch.setattr(Executor, "_safe_copy", staticmethod(failing_copy))
    result = CliRunner().invoke(
        cli.app,
        [
            "organize",
            "--config",
            str(config),
            "--plan",
            str(plan.id),
            "--execute",
            "--mode",
            "copy",
        ],
    )

    assert result.exit_code == 1
    unwrapped_output = result.output.replace("\n", "")
    assert "ERROR" in result.output
    assert f"Source: {source}" in unwrapped_output
    assert "Destination:" in result.output
    assert f"Reason: [Errno {errno.ENOTSUP}] Operation not supported" in unwrapped_output
    with (settings.reports_directory / "errors.csv").open(newline="") as handle:
        errors = list(csv.DictReader(handle))
    assert len(errors) == 1
    assert errors[0]["error_type"] == "EXECUTION"
    assert errors[0]["source_path"] == str(source)
    assert errors[0]["status"] == "COPY_ERROR"
    assert "Operation not supported" in errors[0]["error"]


def test_failed_plan_can_be_retried_without_recopying_completed_items(
    setup, tmp_path: Path, monkeypatch
) -> None:
    settings, database = setup
    source = tmp_path / "source.txt"
    source.write_bytes(b"retry")
    add_record(database, source)
    plan = Planner(database, settings.destination, source=source).build()

    def failed_publication(source_path, destination_path, expected_hash):
        raise OSError(errno.ENOTSUP, "Operation not supported", destination_path)

    monkeypatch.setattr(Executor, "_safe_copy", staticmethod(failed_publication))
    first = Executor(database, plan.id).execute(dry_run=False)
    assert first.errors == 1
    assert database.organization_plan(plan.id)["status"] == "COMPLETED_WITH_ERRORS"

    monkeypatch.undo()
    retried = Executor(database, plan.id).execute(dry_run=False)
    assert retried.errors == 0
    assert retried.copied == 1
    assert database.organization_plan(plan.id)["status"] == "COMPLETED"
    assert database.scalar("SELECT status FROM plans WHERE plan_id=?", (plan.id,)) == "COPY_OK"
