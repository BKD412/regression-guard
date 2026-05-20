"""PostToolUse hook: detect fixes and persist Decisions.

Pipeline:
  1. Resolve session + last user prompt.
  2. Build pre/post text for the edit. The file on disk already reflects the edit,
     so we invert the operations to reconstruct the pre-state.
  3. Identify changed symbols.
  4. Run the heuristic. If it doesn't fire, log and exit.
  5. If it fires, classify each meaningful change with Haiku (or fall back).
  6. Insert Decisions for each accepted symbol.

This hook is the long pole — budget < 5s worst case. The LLM call has its own
timeout; if it fires, we fall back to heuristic summaries.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from regression_guard.config import Config
from regression_guard.db import (
    get_last_prompt,
    init_db,
    insert_decision,
    log_event,
    sha256_text,
    upsert_session,
)
from regression_guard.detect.heuristic import evaluate as evaluate_heuristic
from regression_guard.detect.llm import ClassifyInput, classify, heuristic_fallback
from regression_guard.diff.analyzer import (
    analyze_change,
    file_change_from_tool_input,
    is_meaningful_change,
)
from regression_guard.hooks._runtime import (
    log_jsonl,
    relative_to_root,
    safe_run,
)
from regression_guard.models import Decision, EditTouch, utcnow_iso
from regression_guard.symbols import is_supported

_SUPPORTED_TOOLS = {"Edit", "MultiEdit", "Write"}


def _read_current_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _resolve_file_path(file_path: str, project_root: Path) -> Path:
    p = Path(file_path)
    if p.is_absolute():
        return p
    return project_root / p


def _persist_touch(
    config: Config,
    session_id: str,
    user_prompt: str,
    touch: EditTouch,
    signal,
) -> int | None:
    rel_path = touch.symbol.file_path
    decision = Decision(
        id=None,
        created_at=utcnow_iso(),
        project_root=str(config.project_root),
        file_path=rel_path,
        symbol_name=touch.symbol.name,
        symbol_kind=touch.symbol.kind,
        symbol_signature=touch.symbol.signature,
        pre_edit_hash=sha256_text(touch.pre_body) if touch.pre_body else None,
        post_edit_hash=sha256_text(touch.post_body),
        pre_edit_body=touch.pre_body or None,
        post_edit_body=touch.post_body,
        what_was_wrong=signal.what_was_wrong,
        what_fixed_it=signal.what_fixed_it,
        rationale=signal.rationale,
        user_excerpt=user_prompt[:1000],
        session_id=session_id,
        confidence=signal.confidence,
    )
    return insert_decision(config.db_path, decision)


def _handle(payload: dict[str, Any], config: Config) -> int:
    tool_name = str(payload.get("tool_name") or "")
    if tool_name not in _SUPPORTED_TOOLS:
        return 0
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return 0

    file_path = str(tool_input.get("file_path") or "")
    if not file_path:
        return 0
    if not is_supported(file_path):
        # Still log so we can see what we're skipping.
        log_jsonl(config, "edit_skipped_unsupported", {"file_path": file_path, "tool": tool_name})
        return 0

    session_id = str(payload.get("session_id") or "unknown")
    init_db(config.db_path)
    upsert_session(config.db_path, session_id, str(config.project_root))
    user_prompt = get_last_prompt(config.db_path, session_id) or ""

    abs_path = _resolve_file_path(file_path, config.project_root)
    current_text = _read_current_file(abs_path)
    if current_text is None:
        log_jsonl(
            config,
            "edit_skipped_unreadable",
            {"file_path": file_path, "tool": tool_name},
        )
        return 0

    try:
        change = file_change_from_tool_input(
            tool_name,
            {**tool_input, "file_path": relative_to_root(file_path, config.project_root)},
            current_text,
            direction="post",
        )
    except ValueError as exc:
        log_jsonl(config, "edit_skipped_unparseable", {"file_path": file_path, "error": str(exc)})
        return 0

    touches = analyze_change(change)
    if not touches:
        log_event(
            config.db_path,
            session_id,
            "edit_applied",
            {"file_path": file_path, "tool": tool_name, "touched": 0},
        )
        return 0

    result = evaluate_heuristic(
        user_prompt=user_prompt,
        touches=touches,
        pre_text=change.pre_text,
        post_text=change.post_text,
        max_symbols=config.max_symbols,
        max_net_lines=config.max_net_lines,
    )

    log_event(
        config.db_path,
        session_id,
        "edit_applied",
        {
            "file_path": change.file_path,
            "tool": tool_name,
            "touched": [t.symbol.name for t in touches],
            "heuristic_fires": result.fires,
            "reasons": result.reasons,
        },
    )

    if not result.fires:
        log_jsonl(
            config,
            "heuristic_skipped",
            {
                "file_path": change.file_path,
                "reasons": result.reasons,
                "touched": [t.symbol.name for t in touches],
            },
        )
        return 0

    persisted_ids: list[int] = []
    for touch in result.meaningful_symbols:
        if not is_meaningful_change(touch.pre_body, touch.post_body):
            continue
        signal = None
        if user_prompt:
            signal = classify(
                ClassifyInput(
                    user_prompt=user_prompt,
                    file_path=change.file_path,
                    symbol_name=touch.symbol.name,
                    pre_body=touch.pre_body,
                    post_body=touch.post_body,
                ),
                model=config.llm_model,
                timeout_seconds=config.llm_timeout_seconds,
            )
        if signal is None:
            signal = heuristic_fallback(user_prompt, touch)
        if not signal.is_fix:
            continue
        if signal.confidence < config.min_confidence:
            log_jsonl(
                config,
                "fix_rejected_low_confidence",
                {
                    "symbol": touch.symbol.name,
                    "confidence": signal.confidence,
                    "threshold": config.min_confidence,
                },
            )
            continue
        new_id = _persist_touch(config, session_id, user_prompt, touch, signal)
        if new_id is None:
            continue
        persisted_ids.append(new_id)
        log_event(
            config.db_path,
            session_id,
            "fix_captured",
            {
                "decision_id": new_id,
                "file_path": change.file_path,
                "symbol_name": touch.symbol.name,
                "confidence": signal.confidence,
            },
        )

    log_jsonl(
        config,
        "post_tool_use_done",
        {
            "file_path": change.file_path,
            "persisted_ids": persisted_ids,
            "touched": [t.symbol.name for t in touches],
        },
    )
    return 0


def run() -> int:
    return safe_run(_handle)
