"""Runtime discovery shared by the Linux gamescope adapters."""

from __future__ import annotations

import json
import os
from pathlib import Path


def runtime_file() -> Path:
    override = os.environ.get("OK_NTE_GAMESCOPE_RUNTIME")
    if override:
        return Path(override)
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return Path(runtime_dir) / "ok-nte-gamescope.json"


def load_runtime_info() -> dict:
    path = runtime_file()
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_gamescope_pid() -> int | None:
    env = os.environ.get("OK_NTE_GAMESCOPE_PID")
    if env:
        try:
            return int(env)
        except ValueError:
            pass
    info = load_runtime_info()
    pid = info.get("pid")
    try:
        return int(pid) if pid is not None else None
    except (TypeError, ValueError):
        return None
