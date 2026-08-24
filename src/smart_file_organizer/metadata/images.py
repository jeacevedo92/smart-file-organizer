from __future__ import annotations

import json
import os
import selectors
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Self

EXIFTOOL_ARGUMENTS = (
    "-json",
    "-DateTimeOriginal",
    "-CreateDate",
    "-ModifyDate",
    "-MediaCreateDate",
    "-Make",
    "-Model",
    "-GPSDateTime",
)


class ExifToolSession:
    """A lazy, persistent ExifTool process using its stay-open protocol."""

    def __init__(self, executable: str | None = None, timeout: float = 30.0):
        self.executable = executable or shutil.which("exiftool")
        self.timeout = timeout
        self.process: subprocess.Popen[bytes] | None = None
        self.calls = 0
        self.process_starts = 0
        self.failures = 0
        self._request_id = 0

    @property
    def available(self) -> bool:
        return self.executable is not None

    def extract(self, path: Path) -> tuple[dict[str, Any], str | None]:
        if not self.available:
            return {}, "ExifTool is not installed; image metadata is limited"
        self.calls += 1
        if "\n" in str(path) or "\r" in str(path):
            return self._one_shot(path)
        try:
            process = self._ensure_process()
            self._request_id += 1
            request_id = self._request_id
            assert process.stdin is not None
            for argument in (*EXIFTOOL_ARGUMENTS, str(path), f"-execute{request_id}"):
                process.stdin.write(f"{argument}\n".encode())
            process.stdin.flush()
            rows = json.loads(self._read_response(process, request_id))
            return (rows[0] if rows else {}), None
        except (BrokenPipeError, OSError, TimeoutError, json.JSONDecodeError, TypeError) as exc:
            self.failures += 1
            self._stop_process()
            return {}, f"ExifTool failed: {exc}"

    def _ensure_process(self) -> subprocess.Popen[bytes]:
        if self.process is None or self.process.poll() is not None:
            assert self.executable is not None
            self.process = subprocess.Popen(
                [self.executable, "-stay_open", "True", "-@", "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            self.process_starts += 1
        return self.process

    def _read_response(self, process: subprocess.Popen[bytes], request_id: int) -> str:
        assert process.stdout is not None
        ready = f"{{ready{request_id}}}".encode()
        deadline = time.monotonic() + self.timeout
        output = bytearray()
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError(f"request exceeded {self.timeout:g} seconds")
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    raise OSError("persistent process exited unexpectedly")
                output.extend(chunk)
                marker = output.find(ready)
                if marker >= 0:
                    return bytes(output[:marker]).decode(errors="replace")
        finally:
            selector.close()

    def _one_shot(self, path: Path) -> tuple[dict[str, Any], str | None]:
        assert self.executable is not None
        try:
            result = subprocess.run(
                [self.executable, *EXIFTOOL_ARGUMENTS, str(path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=self.timeout,
            )
            if result.returncode != 0:
                raise OSError(result.stderr.strip() or f"exit status {result.returncode}")
            rows = json.loads(result.stdout)
            return (rows[0] if rows else {}), None
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, TypeError) as exc:
            self.failures += 1
            return {}, f"ExifTool failed: {exc}"

    def close(self) -> None:
        process = self.process
        self.process = None
        if process is None or process.poll() is not None:
            return
        try:
            assert process.stdin is not None
            process.stdin.write(b"-stay_open\nFalse\n")
            process.stdin.flush()
            process.wait(timeout=3)
        except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def _stop_process(self) -> None:
        process = self.process
        self.process = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
