"""Smoke tests for `rg init` and `rg doctor`."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from regression_guard.cli import main


def _run(args: list[str], cwd: Path) -> tuple[int, str]:
    runner = CliRunner()
    result = runner.invoke(main, args, env={"CLAUDE_PROJECT_DIR": str(cwd)})
    return result.exit_code, result.output


def test_init_creates_everything(tmp_project: Path) -> None:
    code, out = _run(["init"], tmp_project)
    assert code == 0, out
    rg_dir = tmp_project / ".regression-guard"
    assert (rg_dir / "store.db").exists()
    assert (rg_dir / "config.toml").exists()
    assert (tmp_project / ".gitignore").read_text() == ".regression-guard/\n"
    settings = tmp_project / ".claude" / "settings.json"
    assert settings.exists()
    data = json.loads(settings.read_text())
    assert set(data["hooks"].keys()) == {"UserPromptSubmit", "PreToolUse", "PostToolUse"}


def test_init_is_idempotent(tmp_project: Path) -> None:
    _run(["init"], tmp_project)
    code, out = _run(["init"], tmp_project)
    assert code == 0, out
    assert "already initialized" in out.lower() or "already present" in out.lower()


def test_doctor_passes_after_init(tmp_project: Path) -> None:
    _run(["init"], tmp_project)
    code, out = _run(["doctor"], tmp_project)
    assert code == 0, out
    assert "data dir" in out
    assert "db schema version" in out
    assert "hooks registered" in out


def test_doctor_fails_before_init(tmp_project: Path) -> None:
    code, out = _run(["doctor"], tmp_project)
    assert code == 1
    assert "data dir missing" in out or "db not initialized" in out


def test_list_empty(tmp_project: Path) -> None:
    _run(["init"], tmp_project)
    code, out = _run(["list"], tmp_project)
    assert code == 0
    assert "No decisions match" in out or "No decisions yet" in out


def test_mode_get_and_set(tmp_project: Path) -> None:
    _run(["init"], tmp_project)
    code, out = _run(["mode"], tmp_project)
    assert code == 0
    assert out.strip() == "warn"

    code, out = _run(["mode", "strict"], tmp_project)
    assert code == 0
    assert "strict" in out

    code, out = _run(["mode"], tmp_project)
    assert code == 0
    assert out.strip() == "strict"


def test_uninstall_hooks_command(tmp_project: Path) -> None:
    _run(["init"], tmp_project)
    code, out = _run(["uninstall-hooks"], tmp_project)
    assert code == 0
    assert "Removed" in out
    settings_text = (
        (tmp_project / ".claude" / "settings.json").read_text()
        if (tmp_project / ".claude" / "settings.json").exists()
        else ""
    )
    assert "rg-hook" not in settings_text
