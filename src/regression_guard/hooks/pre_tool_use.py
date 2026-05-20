"""PreToolUse hook: warn or block edits that would touch captured fixes.

This is the differentiating feature. Two modes:

  warn (default)
    Inject captured decision summaries as `additionalContext` so Claude sees the
    history before applying its edit.

  strict
    Additionally compute Jaccard similarity between the proposed body for each
    touched symbol and (a) the captured post-fix body, (b) the captured pre-fix
    body. If the proposed change looks like the regression shape, deny it.

Hot path: must never call the LLM. Budget < 200ms typical.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from regression_guard.config import Config
from regression_guard.db import (
    active_decisions_for_symbol,
    init_db,
    log_event,
    upsert_session,
)
from regression_guard.diff.analyzer import analyze_change, file_change_from_tool_input
from regression_guard.guard.similarity import jaccard, looks_like_regression
from regression_guard.hooks._runtime import (
    emit_hook_output,
    log_jsonl,
    relative_to_root,
    safe_run,
)
from regression_guard.models import Decision, EditTouch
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


def _format_context(touches_with_decisions: list[tuple[EditTouch, list[Decision]]]) -> str:
    """Render a Markdown-ish summary suitable for additionalContext."""
    lines: list[str] = []
    lines.append("⚠️ **Regression Guard**: this edit touches symbols with captured fixes.")
    lines.append("")
    for _touch, decisions in touches_with_decisions:
        for d in decisions:
            lines.append(f"#### {d.file_path}::{d.symbol_name} (decision #{d.id})")
            if d.what_was_wrong:
                lines.append(f"- **What was wrong:** {d.what_was_wrong}")
            if d.what_fixed_it:
                lines.append(f"- **What fixed it:** {d.what_fixed_it}")
            if d.rationale:
                lines.append(f"- **Why this code is shaped this way:** {d.rationale}")
            if d.user_excerpt:
                excerpt = d.user_excerpt.replace("\n", " ").strip()
                if len(excerpt) > 200:
                    excerpt = excerpt[:197] + "..."
                lines.append(f'- **Originally reported by user:** "{excerpt}"')
            lines.append(f"- **Captured:** {d.created_at}")
            lines.append("")
    lines.append(
        "Before applying this edit, confirm you're not undoing the captured fix. "
        "If the user explicitly wants to remove or change the fix, proceed and explain why."
    )
    return "\n".join(lines)


def _deny_reason(touch: EditTouch, decision: Decision, sim_post: float, sim_pre: float) -> str:
    return (
        f"Regression Guard (strict mode): the proposed edit to "
        f"{decision.file_path}::{decision.symbol_name} looks like it would undo "
        f"the captured fix in decision #{decision.id} "
        f"(sim_to_post={sim_post:.2f}, sim_to_pre={sim_pre:.2f}).\n"
        f"  Originally fixed: {decision.what_fixed_it}\n"
        f"  Why: {decision.rationale}\n"
        f"If you intend to remove this fix, ask the user to confirm or run "
        f"`rg forget {decision.id}` first."
    )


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
        return 0

    session_id = str(payload.get("session_id") or "unknown")
    init_db(config.db_path)
    upsert_session(config.db_path, session_id, str(config.project_root))

    abs_path = _resolve_file_path(file_path, config.project_root)
    current_text = _read_current_file(abs_path) or ""

    try:
        change = file_change_from_tool_input(
            tool_name,
            {**tool_input, "file_path": relative_to_root(file_path, config.project_root)},
            current_text,
            direction="pre",
        )
    except ValueError as exc:
        log_jsonl(config, "pre_skipped_unparseable", {"file_path": file_path, "error": str(exc)})
        return 0

    touches = analyze_change(change)
    if not touches:
        return 0

    rel_file = change.file_path
    proj_root = str(config.project_root)

    # Collect (touch, [active decisions for that symbol]) pairs that matter.
    matched: list[tuple[EditTouch, list[Decision]]] = []
    for touch in touches:
        decs = active_decisions_for_symbol(config.db_path, proj_root, rel_file, touch.symbol.name)
        if decs:
            matched.append((touch, decs))

    if not matched:
        return 0

    log_event(
        config.db_path,
        session_id,
        "edit_proposed",
        {
            "file_path": rel_file,
            "tool": tool_name,
            "matched_symbols": [t.symbol.name for t, _ in matched],
            "mode": config.mode,
        },
    )

    # Strict mode: try to block before warning.
    if config.mode == "strict":
        for touch, decisions in matched:
            for d in decisions:
                if not d.post_edit_body:
                    continue
                if looks_like_regression(
                    proposed_body=touch.post_body,
                    post_fix_body=d.post_edit_body,
                    pre_fix_body=d.pre_edit_body,
                    deny_below_post=config.deny_below_post,
                    allow_above_pre=config.allow_above_pre,
                ):
                    sim_post = jaccard(touch.post_body, d.post_edit_body)
                    sim_pre = (
                        jaccard(touch.post_body, d.pre_edit_body or "") if d.pre_edit_body else 0.0
                    )
                    reason = _deny_reason(touch, d, sim_post, sim_pre)
                    log_event(
                        config.db_path,
                        session_id,
                        "guard_blocked",
                        {
                            "file_path": rel_file,
                            "symbol_name": touch.symbol.name,
                            "decision_id": d.id,
                            "sim_post": sim_post,
                            "sim_pre": sim_pre,
                        },
                    )
                    log_jsonl(
                        config,
                        "guard_blocked",
                        {"decision_id": d.id, "symbol_name": touch.symbol.name},
                    )
                    emit_hook_output(
                        {
                            "hookSpecificOutput": {
                                "hookEventName": "PreToolUse",
                                "permissionDecision": "deny",
                                "permissionDecisionReason": reason,
                            }
                        }
                    )
                    return 0

    # Warn mode (or strict-mode pass-through): inject context.
    context = _format_context(matched)
    emit_hook_output(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": context,
            }
        }
    )
    log_event(
        config.db_path,
        session_id,
        "guard_warned",
        {
            "file_path": rel_file,
            "decision_ids": [d.id for _, ds in matched for d in ds],
        },
    )
    log_jsonl(
        config,
        "guard_warned",
        {"file_path": rel_file, "matched_symbols": [t.symbol.name for t, _ in matched]},
    )
    return 0


def run() -> int:
    return safe_run(_handle)
