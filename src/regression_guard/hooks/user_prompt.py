"""UserPromptSubmit hook handler.

Persists the latest user prompt for this session so the PostToolUse fix
detector can correlate edits with the "why" the user gave.
"""

from __future__ import annotations

from typing import Any

from regression_guard.config import Config
from regression_guard.db import init_db, log_event, upsert_session
from regression_guard.hooks._runtime import log_jsonl, safe_run


def _handle(payload: dict[str, Any], config: Config) -> int:
    session_id = str(payload.get("session_id") or "unknown")
    prompt = str(payload.get("prompt") or "")

    init_db(config.db_path)
    upsert_session(
        config.db_path,
        session_id=session_id,
        project_root=str(config.project_root),
        last_prompt=prompt or None,
    )
    log_event(
        config.db_path,
        session_id=session_id,
        event_type="prompt_seen",
        payload={"length": len(prompt)},
    )
    log_jsonl(
        config,
        "prompt_seen",
        {"session_id": session_id, "length": len(prompt)},
    )
    return 0


def run() -> int:
    return safe_run(_handle)
