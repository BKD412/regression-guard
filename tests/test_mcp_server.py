"""Tests for the MCP server's public helper functions.

We don't drive the full async stdio MCP protocol here — that's covered by
running `rg mcp` manually. The helpers are what the protocol wires to, and
they're what other agents will exercise.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from regression_guard.cli import main
from regression_guard.db import init_db, insert_decision, sha256_text
from regression_guard.mcp_server import recall, recent, search
from regression_guard.models import Decision, utcnow_iso


def _init_and_seed(cwd: Path) -> int:
    runner = CliRunner()
    runner.invoke(main, ["init"], env={"CLAUDE_PROJECT_DIR": str(cwd)})
    db = cwd / ".regression-guard" / "store.db"
    init_db(db)
    return insert_decision(
        db,
        Decision(
            id=None,
            created_at=utcnow_iso(),
            project_root=str(cwd),
            file_path="app.py",
            symbol_name="sum_first_n",
            symbol_kind="function",
            symbol_signature="def sum_first_n(n):",
            pre_edit_hash=sha256_text("pre"),
            post_edit_hash=sha256_text("post"),
            pre_edit_body="range(n + 1)",
            post_edit_body="range(n)",
            what_was_wrong="Used range(n + 1), summed one extra value.",
            what_fixed_it="Switched to range(n).",
            rationale="Function sums first n integers (0..n-1).",
            user_excerpt="please fix the off-by-one in sum_first_n",
            session_id="seed",
            confidence=0.92,
        ),
    )  # type: ignore[return-value]


def test_recall_returns_match(tmp_project: Path) -> None:
    _init_and_seed(tmp_project)
    results = recall(tmp_project, "app.py")
    assert len(results) == 1
    assert results[0]["symbol_name"] == "sum_first_n"
    assert "rationale" in results[0]


def test_recall_with_symbol_filter(tmp_project: Path) -> None:
    _init_and_seed(tmp_project)
    assert recall(tmp_project, "app.py", "sum_first_n")
    assert recall(tmp_project, "app.py", "other") == []


def test_search_finds_by_text(tmp_project: Path) -> None:
    _init_and_seed(tmp_project)
    results = search(tmp_project, "off-by-one")
    assert len(results) == 1
    assert search(tmp_project, "completely-unrelated") == []


def test_recent_lists_active(tmp_project: Path) -> None:
    _init_and_seed(tmp_project)
    results = recent(tmp_project, limit=5)
    assert len(results) == 1
    assert results[0]["file_path"] == "app.py"


def test_mcp_server_builds() -> None:
    """Smoke test: the Server object can be constructed and tools registered."""
    from regression_guard.mcp_server import _build_server

    server = _build_server(Path("/tmp"))
    assert server is not None
    assert getattr(server, "name", None) == "regression-guard"
