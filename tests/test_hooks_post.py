"""Tests for the PostToolUse hook handler."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from regression_guard.cli import main
from regression_guard.db import list_decisions, list_events
from regression_guard.detect.llm import classify as _real_classify  # noqa: F401
from regression_guard.hooks.post_tool_use import run as post_run
from regression_guard.hooks.user_prompt import run as prompt_run
from regression_guard.models import FixSignal


def _run_init(cwd: Path) -> None:
    from click.testing import CliRunner

    runner = CliRunner()
    res = runner.invoke(main, ["init"], env={"CLAUDE_PROJECT_DIR": str(cwd)})
    assert res.exit_code == 0, res.output


def _pipe(handler, payload: dict, cwd: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(cwd))
    text = json.dumps(payload)
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = handler()
    return code


def test_post_hook_captures_python_fix(tmp_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _run_init(tmp_project)
    target = tmp_project / "app.py"
    # Write the POST-edit state to disk
    target.write_text(
        "def sum_first_n(n):\n"
        "    total = 0\n"
        "    for i in range(n):\n"
        "        total += i\n"
        "    return total\n"
    )

    session = "session-abc"
    code = _pipe(
        prompt_run,
        {"session_id": session, "prompt": "Fix the off-by-one bug in sum_first_n."},
        tmp_project,
        monkeypatch,
    )
    assert code == 0

    # Mock the LLM call so the test is deterministic and offline
    fake = FixSignal(
        is_fix=True,
        confidence=0.9,
        what_was_wrong="Used range(n+1), counted one extra value.",
        what_fixed_it="Switched to range(n) so the loop has n iterations.",
        rationale="The function should sum the first n integers; range(n+1) included an extra value.",
    )
    with patch("regression_guard.hooks.post_tool_use.classify", return_value=fake):
        code = _pipe(
            post_run,
            {
                "session_id": session,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "app.py",
                    "old_string": "    for i in range(n + 1):\n",
                    "new_string": "    for i in range(n):\n",
                },
            },
            tmp_project,
            monkeypatch,
        )
    assert code == 0

    rows = list_decisions(tmp_project / ".regression-guard" / "store.db")
    assert len(rows) == 1, rows
    d = rows[0]
    assert d.symbol_name == "sum_first_n"
    assert d.confidence == pytest.approx(0.9)
    assert "off-by-one" in d.what_was_wrong.lower() or "range" in d.what_was_wrong.lower()

    events = list_events(tmp_project / ".regression-guard" / "store.db")
    types = [e.event_type for e in events]
    assert "prompt_seen" in types
    assert "edit_applied" in types
    assert "fix_captured" in types


def test_post_hook_skips_when_no_bug_keyword(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_init(tmp_project)
    target = tmp_project / "app.py"
    target.write_text("def f():\n    return 2\n")

    session = "s2"
    _pipe(
        prompt_run,
        {"session_id": session, "prompt": "Refactor f for clarity."},
        tmp_project,
        monkeypatch,
    )
    with patch("regression_guard.hooks.post_tool_use.classify") as mocked:
        _pipe(
            post_run,
            {
                "session_id": session,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "app.py",
                    "old_string": "    return 1\n",
                    "new_string": "    return 2\n",
                },
            },
            tmp_project,
            monkeypatch,
        )
        mocked.assert_not_called()

    rows = list_decisions(tmp_project / ".regression-guard" / "store.db")
    assert rows == []


def test_post_hook_unsupported_language_no_capture(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_init(tmp_project)
    target = tmp_project / "main.rs"
    target.write_text("fn main() { 2 }\n")

    session = "s3"
    _pipe(prompt_run, {"session_id": session, "prompt": "fix the bug"}, tmp_project, monkeypatch)
    _pipe(
        post_run,
        {
            "session_id": session,
            "tool_name": "Edit",
            "tool_input": {"file_path": "main.rs", "old_string": "1", "new_string": "2"},
        },
        tmp_project,
        monkeypatch,
    )
    rows = list_decisions(tmp_project / ".regression-guard" / "store.db")
    assert rows == []


def test_post_hook_supersedes_prior_decision(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_init(tmp_project)
    target = tmp_project / "app.py"
    target.write_text("def f():\n    return 2\n")

    session = "s4"
    _pipe(
        prompt_run, {"session_id": session, "prompt": "Fix the bug in f."}, tmp_project, monkeypatch
    )
    fake = FixSignal(
        is_fix=True,
        confidence=0.9,
        what_was_wrong="returned wrong value",
        what_fixed_it="return 2 instead of 1",
        rationale="contract requires 2",
    )
    with patch("regression_guard.hooks.post_tool_use.classify", return_value=fake):
        _pipe(
            post_run,
            {
                "session_id": session,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "app.py",
                    "old_string": "    return 1\n",
                    "new_string": "    return 2\n",
                },
            },
            tmp_project,
            monkeypatch,
        )

    # Second fix to the same symbol → new active decision, old one superseded
    target.write_text("def f():\n    return 3\n")
    fake2 = FixSignal(
        is_fix=True,
        confidence=0.9,
        what_was_wrong="still wrong",
        what_fixed_it="return 3 instead of 2",
        rationale="contract updated",
    )
    with patch("regression_guard.hooks.post_tool_use.classify", return_value=fake2):
        _pipe(
            post_run,
            {
                "session_id": session,
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "app.py",
                    "old_string": "    return 2\n",
                    "new_string": "    return 3\n",
                },
            },
            tmp_project,
            monkeypatch,
        )

    db = tmp_project / ".regression-guard" / "store.db"
    active = list_decisions(db)
    assert len(active) == 1
    assert "3" in active[0].what_fixed_it

    all_rows = list_decisions(db, include_inactive=True)
    assert len(all_rows) == 2
    superseded = [r for r in all_rows if r.superseded_by is not None]
    assert len(superseded) == 1


def test_dispatcher_routes_prompt_and_post(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: pipe payloads through `rg-hook` (the console script entrypoint)."""
    _run_init(tmp_project)
    target = tmp_project / "app.py"
    target.write_text("def f():\n    return 2\n")

    from regression_guard.hooks import dispatch

    session = "dispatcher-session"

    # prompt
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_project))
    import io
    import sys

    payload_prompt = json.dumps({"session_id": session, "prompt": "Fix the bug in f."})
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload_prompt))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert dispatch(["rg-hook", "prompt"]) == 0

    payload_post = json.dumps(
        {
            "session_id": session,
            "tool_name": "Edit",
            "tool_input": {
                "file_path": "app.py",
                "old_string": "    return 1\n",
                "new_string": "    return 2\n",
            },
        }
    )
    fake = FixSignal(
        is_fix=True,
        confidence=0.9,
        what_was_wrong="wrong return",
        what_fixed_it="return 2",
        rationale="contract",
    )
    with patch("regression_guard.hooks.post_tool_use.classify", return_value=fake):
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload_post))
        monkeypatch.setattr(sys, "stdout", io.StringIO())
        assert dispatch(["rg-hook", "post"]) == 0

    rows = list_decisions(tmp_project / ".regression-guard" / "store.db")
    assert len(rows) == 1
    assert rows[0].symbol_name == "f"
