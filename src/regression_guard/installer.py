"""Install/uninstall Claude Code hooks by merging .claude/settings.json.

The merge is order-preserving and idempotent. We add Regression Guard's hook
entries to the relevant arrays without clobbering any existing user-defined hooks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Each hook entry written by the installer carries a marker so `uninstall-hooks`
# can find and remove them safely without touching the user's own hooks.
_MARKER = "regression-guard"

# (event, matcher | None, command, timeout_seconds)
_HOOK_ENTRIES: list[tuple[str, str | None, str, int]] = [
    ("UserPromptSubmit", None, "rg-hook prompt", 5),
    ("PreToolUse", "Write|Edit|MultiEdit", "rg-hook pre", 5),
    ("PostToolUse", "Write|Edit|MultiEdit", "rg-hook post", 10),
]


@dataclass
class InstallResult:
    settings_path: Path
    created: bool
    backed_up_to: Path | None
    added: list[str]
    already_present: list[str]


def _hook_obj(command: str, timeout: int) -> dict[str, Any]:
    return {
        "type": "command",
        "command": command,
        "timeout": timeout,
        "_source": _MARKER,
    }


def _ensure_event_list(settings: dict[str, Any], event: str) -> list[dict[str, Any]]:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        # Replace nonsense, but warn the user via the CLI layer.
        hooks = {}
        settings["hooks"] = hooks
    event_list = hooks.setdefault(event, [])
    if not isinstance(event_list, list):
        event_list = []
        hooks[event] = event_list
    return event_list


def _matches_block(block: dict[str, Any], matcher: str | None) -> bool:
    block_matcher = block.get("matcher")
    if matcher is None:
        return block_matcher in (None, "")
    return block_matcher == matcher


def _block_has_command(block: dict[str, Any], command: str) -> bool:
    for h in block.get("hooks", []) or []:
        if isinstance(h, dict) and h.get("command") == command:
            return True
    return False


def install_hooks(settings_path: Path) -> InstallResult:
    """Merge Regression Guard hook entries into the given settings.json.

    Creates the file (and parent dir) if missing. Backs up an existing file
    once per change to `<path>.bak`. Idempotent: re-running adds nothing.
    """
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    created = not settings_path.exists()

    if created:
        settings: dict[str, Any] = {}
        original_text = ""
    else:
        original_text = settings_path.read_text(encoding="utf-8")
        try:
            settings = json.loads(original_text) if original_text.strip() else {}
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Could not parse {settings_path}: {exc}. Fix or remove the file and re-run."
            ) from exc
        if not isinstance(settings, dict):
            raise RuntimeError(f"{settings_path} must contain a JSON object at the top level.")

    added: list[str] = []
    already: list[str] = []

    for event, matcher, command, timeout in _HOOK_ENTRIES:
        event_list = _ensure_event_list(settings, event)
        target_block: dict[str, Any] | None = None
        for block in event_list:
            if isinstance(block, dict) and _matches_block(block, matcher):
                target_block = block
                break
        if target_block is None:
            target_block = {"hooks": []}
            if matcher is not None:
                target_block["matcher"] = matcher
            event_list.append(target_block)

        target_block.setdefault("hooks", [])
        if not isinstance(target_block["hooks"], list):
            target_block["hooks"] = []

        if _block_has_command(target_block, command):
            already.append(f"{event}:{command}")
        else:
            target_block["hooks"].append(_hook_obj(command, timeout))
            added.append(f"{event}:{command}")

    new_text = json.dumps(settings, indent=2) + "\n"

    backup: Path | None = None
    if not created and new_text != original_text and original_text.strip():
        backup = settings_path.with_suffix(settings_path.suffix + ".bak")
        backup.write_text(original_text, encoding="utf-8")

    if created or new_text != original_text:
        settings_path.write_text(new_text, encoding="utf-8")

    return InstallResult(
        settings_path=settings_path,
        created=created,
        backed_up_to=backup,
        added=added,
        already_present=already,
    )


def uninstall_hooks(settings_path: Path) -> tuple[int, Path | None]:
    """Remove only Regression Guard hook entries. Returns (removed_count, backup_path)."""
    if not settings_path.exists():
        return 0, None
    original_text = settings_path.read_text(encoding="utf-8")
    try:
        settings = json.loads(original_text) if original_text.strip() else {}
    except json.JSONDecodeError:
        return 0, None
    if not isinstance(settings, dict):
        return 0, None

    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0, None

    rg_commands = {cmd for _, _, cmd, _ in _HOOK_ENTRIES}
    removed = 0

    for event_name, event_list in list(hooks.items()):
        if not isinstance(event_list, list):
            continue
        new_event_list: list[dict[str, Any]] = []
        for block in event_list:
            if not isinstance(block, dict):
                new_event_list.append(block)
                continue
            inner = block.get("hooks")
            if not isinstance(inner, list):
                new_event_list.append(block)
                continue
            kept: list[dict[str, Any]] = []
            for h in inner:
                if isinstance(h, dict) and (
                    h.get("_source") == _MARKER or h.get("command") in rg_commands
                ):
                    removed += 1
                    continue
                kept.append(h)
            block["hooks"] = kept
            if kept:
                new_event_list.append(block)
            # else drop the now-empty block
        if new_event_list:
            hooks[event_name] = new_event_list
        else:
            hooks.pop(event_name, None)

    if not hooks:
        settings.pop("hooks", None)

    new_text = json.dumps(settings, indent=2) + "\n" if settings else ""
    backup: Path | None = None
    if new_text != original_text:
        backup = settings_path.with_suffix(settings_path.suffix + ".bak")
        backup.write_text(original_text, encoding="utf-8")
        if new_text:
            settings_path.write_text(new_text, encoding="utf-8")
        else:
            settings_path.unlink()
    return removed, backup


def append_to_gitignore(project_root: Path, entry: str = ".regression-guard/") -> bool:
    """Append `entry` to .gitignore (creating it if missing). Idempotent."""
    gi = project_root / ".gitignore"
    if gi.exists():
        text = gi.read_text(encoding="utf-8")
        lines = text.splitlines()
        if any(
            line.strip() == entry.strip() or line.strip() == entry.rstrip("/") for line in lines
        ):
            return False
        if text and not text.endswith("\n"):
            text += "\n"
        text += entry + "\n"
        gi.write_text(text, encoding="utf-8")
        return True
    gi.write_text(entry + "\n", encoding="utf-8")
    return True
