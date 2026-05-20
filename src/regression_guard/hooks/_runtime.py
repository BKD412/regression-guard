"""Shared runtime helpers for hook handlers.

Every hook entrypoint MUST be wrapped in `safe_run` so that any exception is
swallowed and logged — crashing Claude Code is a worse failure than missing
a capture.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from regression_guard.config import Config, load_config
from regression_guard.models import utcnow_iso

_LOG_ROTATE_BYTES = 5 * 1024 * 1024  # 5 MB


def read_stdin_json() -> dict[str, Any]:
    """Read hook input from stdin and parse as JSON. Returns {} on any error."""
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def project_root_from_payload(payload: dict[str, Any]) -> Path:
    """Resolve the project root, preferring the hook payload, then env, then CWD."""
    if isinstance(payload, dict):
        candidate = payload.get("cwd") or payload.get("project_dir") or payload.get("workspace")
        if isinstance(candidate, str) and candidate:
            return Path(candidate).resolve()
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return Path(os.environ["CLAUDE_PROJECT_DIR"]).resolve()
    return Path.cwd().resolve()


def log_jsonl(config: Config, event: str, payload: dict[str, Any]) -> None:
    """Append a structured JSON line to .regression-guard/hook.log. Rotates at 5 MB."""
    path = config.hook_log_path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _LOG_ROTATE_BYTES:
            rotated = path.with_suffix(path.suffix + ".1")
            try:
                rotated.unlink()
            except FileNotFoundError:
                pass
            path.rename(rotated)
        line = json.dumps(
            {"at": utcnow_iso(), "event": event, **payload},
            default=str,
        )
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        # Logging must never crash the hook.
        pass


def safe_run(handler: Callable[[dict[str, Any], Config], int]) -> int:
    """Run a hook handler with full exception/stdin safety.

    Returns the handler's exit code, or 0 if anything went wrong.
    """
    payload = read_stdin_json()
    try:
        root = project_root_from_payload(payload)
        config = load_config(root)
    except Exception:
        # Can't even load config — just exit cleanly.
        return 0

    try:
        return int(handler(payload, config) or 0)
    except Exception as exc:
        try:
            log_jsonl(
                config,
                "hook_error",
                {
                    "error": str(exc),
                    "traceback": traceback.format_exc(limit=4),
                },
            )
        except Exception:
            pass
        return 0


def emit_hook_output(decision: dict[str, Any]) -> None:
    """Write JSON to stdout for Claude Code to consume."""
    try:
        sys.stdout.write(json.dumps(decision))
        sys.stdout.flush()
    except Exception:
        pass


def relative_to_root(file_path: str, root: Path) -> str:
    """Return file_path relative to root, falling back to the absolute path."""
    try:
        p = Path(file_path)
        if not p.is_absolute():
            return str(p)
        return str(p.resolve().relative_to(root))
    except Exception:
        return file_path
