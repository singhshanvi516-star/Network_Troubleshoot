"""Atomic, no-overwrite JSON run-file writer."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned.strip("._-") or "unnamed"


def save_run(run: dict[str, Any], output_dir: str | Path, *, probe_name: str,
             kind: str, host: str | None = None) -> Path:
    """Write JSON through a same-directory temporary file and never overwrite."""
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    timestamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    target_label = _safe_name(host or "all")
    stem = f"{_safe_name(probe_name)}_{_safe_name(kind)}_{timestamp}_{target_label}"
    temp_path: Path | None = None
    reserved_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=folder, prefix=f".{stem}.", suffix=".tmp",
                                         delete=False) as stream:
            temp_path = Path(stream.name)
            json.dump(run, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

        counter = 0
        while True:
            suffix = f"_{counter}" if counter else ""
            candidate = folder / f"{stem}{suffix}.json"
            try:
                descriptor = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(descriptor)
                reserved_path = candidate
                break
            except FileExistsError:
                counter += 1
        os.replace(temp_path, reserved_path)
        temp_path = None
        final_path = reserved_path
        reserved_path = None
        return final_path
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if reserved_path is not None:
            reserved_path.unlink(missing_ok=True)
        raise
