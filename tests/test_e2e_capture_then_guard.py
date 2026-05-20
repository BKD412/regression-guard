"""End-to-end: capture a fix in session 1, then propose a regression in session 2."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from regression_guard.cli import main
from regression_guard.db import list_decisions, list_events
from regression_guard.hooks import dispatch
from regression_guard.models import FixSignal


def _pipe(sub: str, payload: dict, cwd: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(cwd))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    return dispatch(["rg-hook", sub])


def _capture_output(
    sub: str, payload: dict, cwd: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, dict | None]:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(cwd))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = dispatch(["rg-hook", sub])
    raw = out.getvalue().strip()
    parsed = json.loads(raw) if raw else None
    return code, parsed


def _init(cwd: Path, mode: str = "warn") -> None:
    runner = CliRunner()
    runner.invoke(main, ["init"], env={"CLAUDE_PROJECT_DIR": str(cwd)})
    if mode != "warn":
        runner.invoke(main, ["mode", mode], env={"CLAUDE_PROJECT_DIR": str(cwd)})


_BUGGY = (
    "def sum_first_n(n):\n"
    "    total = 0\n"
    "    for i in range(n + 1):\n"
    "        total += i\n"
    "    return total\n"
)
_FIXED = (
    "def sum_first_n(n):\n"
    "    total = 0\n"
    "    for i in range(n):\n"
    "        total += i\n"
    "    return total\n"
)


def _session1_capture(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate the user reporting + Claude fixing the off-by-one."""
    target = cwd / "app.py"
    target.write_text(_FIXED)  # post-edit content is what's on disk

    session = "s1"
    _pipe(
        "prompt",
        {"session_id": session, "prompt": "There's an off-by-one bug in sum_first_n."},
        cwd,
        monkeypatch,
    )
    fake = FixSignal(
        is_fix=True,
        confidence=0.92,
        what_was_wrong="Used range(n + 1), summing one extra value.",
        what_fixed_it="Switched to range(n) so the loop sums exactly n values.",
        rationale="sum_first_n must sum the first n integers (0..n-1).",
    )
    with patch("regression_guard.hooks.post_tool_use.classify", return_value=fake):
        _pipe(
            "post",
            {
                "session_id": session,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "app.py",
                    "old_string": "    for i in range(n + 1):\n",
                    "new_string": "    for i in range(n):\n",
                },
            },
            cwd,
            monkeypatch,
        )


def test_warn_mode_capture_then_guard(tmp_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init(tmp_project, mode="warn")
    _session1_capture(tmp_project, monkeypatch)

    db = tmp_project / ".regression-guard" / "store.db"
    rows = list_decisions(db)
    assert len(rows) == 1
    assert rows[0].symbol_name == "sum_first_n"

    # Session 2: agent tries to "refactor" sum_first_n in a way that restores the bug.
    code, output = _capture_output(
        "pre",
        {
            "session_id": "s2",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "app.py",
                "old_string": "    for i in range(n):\n",
                "new_string": "    for i in range(n + 1):\n",
            },
        },
        tmp_project,
        monkeypatch,
    )
    assert code == 0
    assert output is not None
    hso = output["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert "additionalContext" in hso
    assert "sum_first_n" in hso["additionalContext"]
    # Warn mode never denies
    assert hso.get("permissionDecision") != "deny"

    events = list_events(db)
    types = [e.event_type for e in events]
    assert "prompt_seen" in types
    assert "fix_captured" in types
    assert "guard_warned" in types


def test_strict_mode_blocks_regression_after_capture(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_project, mode="strict")
    _session1_capture(tmp_project, monkeypatch)

    db = tmp_project / ".regression-guard" / "store.db"
    rows = list_decisions(db)
    assert len(rows) == 1

    code, output = _capture_output(
        "pre",
        {
            "session_id": "s2",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "app.py",
                "old_string": "    for i in range(n):\n",
                "new_string": "    for i in range(n + 1):\n",
            },
        },
        tmp_project,
        monkeypatch,
    )
    assert code == 0
    assert output is not None
    hso = output["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny"
    assert "decision #" in hso["permissionDecisionReason"]
    assert "range" in hso["permissionDecisionReason"].lower()

    events = list_events(db)
    types = [e.event_type for e in events]
    assert "guard_blocked" in types
