from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def ffprobe_metadata(path: Path) -> tuple[dict[str, Any], str | None]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=format_name,duration:format_tags=creation_time:stream=codec_name,width,height",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
    except FileNotFoundError:
        return {}, "ffprobe is not installed; video metadata is limited"
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {}, f"ffprobe failed: {exc}"
    if result.returncode != 0:
        return {}, f"ffprobe failed: {result.stderr.strip()}"
    try:
        return json.loads(result.stdout), None
    except json.JSONDecodeError:
        return {}, "ffprobe returned invalid JSON"
