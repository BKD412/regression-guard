"""Tests for the SQLite schema and helpers."""

from __future__ import annotations

from pathlib import Path

from regression_guard.db import (
    CURRENT_SCHEMA_VERSION,
    active_decisions_for_symbol,
    forget_decision,
    get_decision,
    get_last_prompt,
    init_db,
    insert_decision,
    list_decisions,
    list_events,
    log_event,
    schema_version,
    search_decisions,
    sha256_text,
    upsert_session,
)
from regression_guard.models import Decision, utcnow_iso


def _make_decision(
    *,
    file_path: str = "src/app.py",
    symbol_name: str = "compute",
    body: str = "def compute():\n    return 1\n",
    session_id: str = "s1",
    confidence: float = 0.9,
    project_root: str = "/proj",
) -> Decision:
    return Decision(
        id=None,
        created_at=utcnow_iso(),
        project_root=project_root,
        file_path=file_path,
        symbol_name=symbol_name,
        symbol_kind="function",
        symbol_signature="def compute():",
        pre_edit_hash=sha256_text("pre"),
        post_edit_hash=sha256_text(body),
        what_was_wrong="off-by-one",
        what_fixed_it="use range(n)",
        rationale="loop boundary",
        user_excerpt="please fix the off-by-one",
        session_id=session_id,
        confidence=confidence,
    )


def test_init_creates_schema(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    assert schema_version(db) == CURRENT_SCHEMA_VERSION
    # idempotent
    init_db(db)
    assert schema_version(db) == CURRENT_SCHEMA_VERSION


def test_insert_and_fetch_decision(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    dec = _make_decision()
    new_id = insert_decision(db, dec)
    assert new_id is not None

    fetched = get_decision(db, new_id)
    assert fetched is not None
    assert fetched.symbol_name == "compute"
    assert fetched.confidence == 0.9
    assert fetched.what_fixed_it == "use range(n)"


def test_insert_duplicate_is_ignored(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    dec = _make_decision()
    first = insert_decision(db, dec)
    second = insert_decision(db, dec)
    assert first is not None
    assert second is None
    rows = list_decisions(db)
    assert len(rows) == 1


def test_new_fix_supersedes_old(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    old = _make_decision(body="old body")
    old_id = insert_decision(db, old)
    new = _make_decision(body="new body")
    new_id = insert_decision(db, new)
    assert old_id is not None
    assert new_id is not None
    assert old_id != new_id

    active = active_decisions_for_symbol(db, "/proj", "src/app.py", "compute")
    assert len(active) == 1
    assert active[0].id == new_id

    superseded = get_decision(db, old_id)
    assert superseded is not None
    assert superseded.superseded_by == new_id


def test_forget_marks_inactive(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    dec_id = insert_decision(db, _make_decision())
    assert dec_id is not None
    assert forget_decision(db, dec_id) is True
    active = active_decisions_for_symbol(db, "/proj", "src/app.py", "compute")
    assert active == []
    # idempotent
    assert forget_decision(db, dec_id) is False


def test_list_filters(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    insert_decision(db, _make_decision(file_path="a.py", symbol_name="x"))
    insert_decision(db, _make_decision(file_path="b.py", symbol_name="y"))
    rows = list_decisions(db, file_path="a.py")
    assert len(rows) == 1
    assert rows[0].file_path == "a.py"

    rows = list_decisions(db, symbol="y")
    assert len(rows) == 1
    assert rows[0].symbol_name == "y"


def test_fts_search(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    insert_decision(db, _make_decision(symbol_name="compute"))
    results = search_decisions(db, "off-by-one")
    assert len(results) == 1
    assert results[0].symbol_name == "compute"
    assert search_decisions(db, "completely-unrelated") == []


def test_session_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    upsert_session(db, "sess-1", "/proj", last_prompt="fix the bug in compute")
    assert get_last_prompt(db, "sess-1") == "fix the bug in compute"
    upsert_session(db, "sess-1", "/proj")
    assert get_last_prompt(db, "sess-1") == "fix the bug in compute"
    upsert_session(db, "sess-1", "/proj", last_prompt="refactor")
    assert get_last_prompt(db, "sess-1") == "refactor"


def test_event_log(tmp_path: Path) -> None:
    db = tmp_path / "store.db"
    init_db(db)
    log_event(db, "sess-1", "prompt_seen", {"prompt": "fix the bug"})
    log_event(db, "sess-1", "fix_captured", {"decision_id": 1})
    events = list_events(db)
    assert len(events) == 2
    assert events[0].event_type == "fix_captured"
    only = list_events(db, session_id="sess-1")
    assert len(only) == 2
