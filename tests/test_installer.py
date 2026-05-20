"""Tests for the .claude/settings.json installer."""

from __future__ import annotations

import json
from pathlib import Path

from regression_guard.installer import (
    append_to_gitignore,
    install_hooks,
    uninstall_hooks,
)


def test_install_creates_settings(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    result = install_hooks(settings)
    assert result.created is True
    assert result.backed_up_to is None
    assert settings.exists()

    data = json.loads(settings.read_text())
    hooks = data["hooks"]
    assert set(hooks.keys()) == {"UserPromptSubmit", "PreToolUse", "PostToolUse"}

    pre_block = hooks["PreToolUse"][0]
    assert pre_block["matcher"] == "Write|Edit|MultiEdit"
    commands = [h["command"] for h in pre_block["hooks"]]
    assert "rg-hook pre" in commands


def test_install_is_idempotent(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    install_hooks(settings)
    second = install_hooks(settings)
    assert second.added == []
    assert len(second.already_present) == 3

    data = json.loads(settings.read_text())
    for ev in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
        commands = [h["command"] for b in data["hooks"][ev] for h in b["hooks"]]
        assert sum(1 for c in commands if c.startswith("rg-hook")) == 1


def test_install_preserves_existing_hooks(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo hi"}],
                        }
                    ],
                    "PostToolUse": [
                        {
                            "matcher": "Write|Edit|MultiEdit",
                            "hooks": [{"type": "command", "command": "my-custom-hook"}],
                        }
                    ],
                }
            },
            indent=2,
        )
    )
    result = install_hooks(settings)
    assert result.backed_up_to is not None
    assert result.backed_up_to.exists()

    data = json.loads(settings.read_text())
    # Existing Bash block untouched
    pre = data["hooks"]["PreToolUse"]
    bash_block = next(b for b in pre if b.get("matcher") == "Bash")
    assert bash_block["hooks"][0]["command"] == "echo hi"
    # Our PreToolUse block was added with the Write|Edit|MultiEdit matcher
    rg_pre = next(b for b in pre if b.get("matcher") == "Write|Edit|MultiEdit")
    rg_cmds = [h["command"] for h in rg_pre["hooks"]]
    assert "rg-hook pre" in rg_cmds

    # PostToolUse already had a Write|Edit|MultiEdit block; rg-hook post added to it
    post = data["hooks"]["PostToolUse"]
    matching_blocks = [b for b in post if b.get("matcher") == "Write|Edit|MultiEdit"]
    assert len(matching_blocks) == 1
    cmds = [h["command"] for h in matching_blocks[0]["hooks"]]
    assert "my-custom-hook" in cmds
    assert "rg-hook post" in cmds


def test_uninstall_removes_only_ours(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo hi"}],
                        }
                    ]
                }
            },
            indent=2,
        )
    )
    install_hooks(settings)
    removed, backup = uninstall_hooks(settings)
    assert removed == 3
    assert backup is not None

    data = json.loads(settings.read_text())
    # Only the user's Bash hook should remain
    pre = data["hooks"]["PreToolUse"]
    assert len(pre) == 1
    assert pre[0]["hooks"][0]["command"] == "echo hi"
    assert "PostToolUse" not in data["hooks"]
    assert "UserPromptSubmit" not in data["hooks"]


def test_uninstall_when_nothing_installed(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    removed, backup = uninstall_hooks(settings)
    assert removed == 0
    assert backup is None


def test_gitignore_append_idempotent(tmp_path: Path) -> None:
    assert append_to_gitignore(tmp_path) is True
    assert (tmp_path / ".gitignore").read_text() == ".regression-guard/\n"
    assert append_to_gitignore(tmp_path) is False

    # Pre-existing gitignore with other content
    other = tmp_path / "other"
    other.mkdir()
    (other / ".gitignore").write_text("node_modules/\n")
    assert append_to_gitignore(other) is True
    assert (other / ".gitignore").read_text() == "node_modules/\n.regression-guard/\n"
    assert append_to_gitignore(other) is False
