"""Tests for the PreToolUse guard hook (warn + strict modes)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from regression_guard.cli import main
from regression_guard.db import (
    init_db,
    insert_decision,
    list_events,
    sha256_text,
)
from regression_guard.hooks.pre_tool_use import run as pre_run
from regression_guard.models import Decision, utcnow_iso


def _init(cwd: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["init"], env={"CLAUDE_PROJECT_DIR": str(cwd)})
    assert res.exit_code == 0, res.output


def _set_mode(cwd: Path, mode: str) -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["mode", mode], env={"CLAUDE_PROJECT_DIR": str(cwd)})
    assert res.exit_code == 0, res.output


def _seed(
    cwd: Path,
    *,
    file_path: str,
    symbol: str,
    pre_body: str,
    post_body: str,
) -> int:
    db = cwd / ".regression-guard" / "store.db"
    init_db(db)
    decision = Decision(
        id=None,
        created_at=utcnow_iso(),
        project_root=str(cwd),
        file_path=file_path,
        symbol_name=symbol,
        symbol_kind="function",
        symbol_signature=None,
        pre_edit_hash=sha256_text(pre_body),
        post_edit_hash=sha256_text(post_body),
        pre_edit_body=pre_body,
        post_edit_body=post_body,
        what_was_wrong="off-by-one in the loop",
        what_fixed_it="changed range(n+1) to range(n)",
        rationale="Function must sum the first n integers; range(n+1) over-counts.",
        user_excerpt="fix the off-by-one",
        session_id="seed",
        confidence=0.9,
    )
    new_id = insert_decision(db, decision)
    assert new_id is not None
    return new_id


def _run_pre(payload: dict, cwd: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[int, dict | None]:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(cwd))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = pre_run()
    raw = out.getvalue().strip()
    parsed: dict | None = None
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
    return code, parsed


def _setup_python_fixture(cwd: Path) -> tuple[str, str, str]:
    """Write the post-fix Python file to disk and return (post_body, pre_body, file_text)."""
    file_text = (
        "def sum_first_n(n):\n"
        "    total = 0\n"
        "    for i in range(n):\n"
        "        total += i\n"
        "    return total\n"
    )
    target = cwd / "app.py"
    target.write_text(file_text)

    post_body = file_text  # whole file is the symbol body in this trivial case
    pre_body = file_text.replace("range(n)", "range(n + 1)")
    return post_body, pre_body, file_text


def test_warn_mode_emits_additional_context(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_project)
    post_body, pre_body, file_text = _setup_python_fixture(tmp_project)

    # Seed a decision with the proper extracted-symbol bodies
    _seed(
        tmp_project,
        file_path="app.py",
        symbol="sum_first_n",
        pre_body=pre_body,
        post_body=post_body,
    )

    # A clarifying refactor — different body, no obvious regression shape
    payload = {
        "session_id": "warn-session",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": "app.py",
            "old_string": "    total = 0\n",
            "new_string": "    total: int = 0  # accumulator\n",
        },
    }
    code, output = _run_pre(payload, tmp_project, monkeypatch)
    assert code == 0
    assert output is not None, "expected JSON stdout from warn-mode pre hook"
    hso = output["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert "additionalContext" in hso
    ctx = hso["additionalContext"]
    assert "sum_first_n" in ctx
    assert "off-by-one" in ctx
    assert "permissionDecision" not in hso  # warn mode does NOT block

    events = list_events(tmp_project / ".regression-guard" / "store.db")
    assert any(e.event_type == "guard_warned" for e in events)


def test_warn_mode_silent_when_no_match(tmp_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init(tmp_project)
    target = tmp_project / "app.py"
    target.write_text("def other():\n    return 1\n")

    payload = {
        "session_id": "no-match",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": "app.py",
            "old_string": "    return 1\n",
            "new_string": "    return 2\n",
        },
    }
    code, output = _run_pre(payload, tmp_project, monkeypatch)
    assert code == 0
    assert output is None


def test_strict_mode_denies_regression_shaped_edit(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_project)
    _set_mode(tmp_project, "strict")
    post_body, pre_body, _ = _setup_python_fixture(tmp_project)
    decision_id = _seed(
        tmp_project,
        file_path="app.py",
        symbol="sum_first_n",
        pre_body=pre_body,
        post_body=post_body,
    )

    # Proposed edit: literally restore the buggy range(n + 1)
    payload = {
        "session_id": "strict-deny",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": "app.py",
            "old_string": "    for i in range(n):\n",
            "new_string": "    for i in range(n + 1):\n",
        },
    }
    code, output = _run_pre(payload, tmp_project, monkeypatch)
    assert code == 0
    assert output is not None
    hso = output["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert f"#{decision_id}" in hso["permissionDecisionReason"]

    events = list_events(tmp_project / ".regression-guard" / "store.db")
    assert any(e.event_type == "guard_blocked" for e in events)


def test_strict_mode_allows_non_regression_edit(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_project)
    _set_mode(tmp_project, "strict")
    post_body, pre_body, _ = _setup_python_fixture(tmp_project)
    _seed(
        tmp_project,
        file_path="app.py",
        symbol="sum_first_n",
        pre_body=pre_body,
        post_body=post_body,
    )

    # A small, non-regression-shaped edit: add a type hint
    payload = {
        "session_id": "strict-allow",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": "app.py",
            "old_string": "def sum_first_n(n):\n",
            "new_string": "def sum_first_n(n: int) -> int:\n",
        },
    }
    code, output = _run_pre(payload, tmp_project, monkeypatch)
    assert code == 0
    assert output is not None
    hso = output["hookSpecificOutput"]
    # Should still warn (matched a known symbol), but NOT deny
    assert hso.get("permissionDecision") != "deny"
    assert "additionalContext" in hso


def test_unrelated_file_passes_through(tmp_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init(tmp_project)
    target = tmp_project / "other.py"
    target.write_text("def helper():\n    return 1\n")

    payload = {
        "session_id": "unrelated",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": "other.py",
            "old_string": "    return 1\n",
            "new_string": "    return 2\n",
        },
    }
    code, output = _run_pre(payload, tmp_project, monkeypatch)
    assert code == 0
    assert output is None
