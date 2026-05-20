"""SQLite schema, migrations, and query helpers."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from regression_guard.models import Decision, Event, utcnow_iso

CURRENT_SCHEMA_VERSION = 2

_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);

CREATE TABLE IF NOT EXISTS decisions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at        TEXT NOT NULL,
    project_root      TEXT NOT NULL,
    file_path         TEXT NOT NULL,
    symbol_name       TEXT NOT NULL,
    symbol_kind       TEXT NOT NULL,
    symbol_signature  TEXT,
    pre_edit_hash     TEXT,
    post_edit_hash    TEXT NOT NULL,
    pre_edit_body     TEXT,
    post_edit_body    TEXT,
    what_was_wrong    TEXT NOT NULL,
    what_fixed_it     TEXT NOT NULL,
    rationale         TEXT,
    user_excerpt      TEXT,
    session_id        TEXT NOT NULL,
    confidence        REAL NOT NULL,
    superseded_by     INTEGER REFERENCES decisions(id),
    forgotten_at      TEXT,
    UNIQUE(project_root, file_path, symbol_name, post_edit_hash)
);

CREATE INDEX IF NOT EXISTS idx_decisions_lookup
    ON decisions(project_root, file_path, symbol_name)
    WHERE superseded_by IS NULL AND forgotten_at IS NULL;

CREATE VIRTUAL TABLE IF NOT EXISTS decisions_fts USING fts5(
    what_was_wrong, what_fixed_it, rationale, user_excerpt,
    content='decisions', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS decisions_ai AFTER INSERT ON decisions BEGIN
    INSERT INTO decisions_fts(rowid, what_was_wrong, what_fixed_it, rationale, user_excerpt)
    VALUES (new.id, new.what_was_wrong, new.what_fixed_it, new.rationale, new.user_excerpt);
END;

CREATE TRIGGER IF NOT EXISTS decisions_ad AFTER DELETE ON decisions BEGIN
    INSERT INTO decisions_fts(decisions_fts, rowid, what_was_wrong, what_fixed_it, rationale, user_excerpt)
    VALUES('delete', old.id, old.what_was_wrong, old.what_fixed_it, old.rationale, old.user_excerpt);
END;

CREATE TRIGGER IF NOT EXISTS decisions_au AFTER UPDATE ON decisions BEGIN
    INSERT INTO decisions_fts(decisions_fts, rowid, what_was_wrong, what_fixed_it, rationale, user_excerpt)
    VALUES('delete', old.id, old.what_was_wrong, old.what_fixed_it, old.rationale, old.user_excerpt);
    INSERT INTO decisions_fts(rowid, what_was_wrong, what_fixed_it, rationale, user_excerpt)
    VALUES (new.id, new.what_was_wrong, new.what_fixed_it, new.rationale, new.user_excerpt);
END;

CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, id);

CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,
    project_root  TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    last_prompt   TEXT
);
"""


def sha256_text(text: str) -> str:
    """Stable hash for symbol bodies."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with sensible defaults."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        "PRAGMA foreign_keys=OFF;"
    )  # superseded_by chain can be self-referential mid-migration
    try:
        yield conn
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    """Create tables if missing, run migrations, and stamp the schema version."""
    with connect(db_path) as conn:
        conn.executescript(_SCHEMA_SQL)
        row = conn.execute("SELECT version FROM schema_version LIMIT 1;").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO schema_version(version) VALUES (?);",
                (CURRENT_SCHEMA_VERSION,),
            )
        else:
            _migrate(conn, int(row["version"]))


def _migrate(conn: sqlite3.Connection, from_version: int) -> None:
    """Apply schema migrations in order from `from_version` to CURRENT_SCHEMA_VERSION."""
    if from_version >= CURRENT_SCHEMA_VERSION:
        return
    if from_version < 2:
        # v1 -> v2: add body columns for strict-mode similarity check.
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(decisions);").fetchall()}
        if "pre_edit_body" not in cols:
            conn.execute("ALTER TABLE decisions ADD COLUMN pre_edit_body TEXT;")
        if "post_edit_body" not in cols:
            conn.execute("ALTER TABLE decisions ADD COLUMN post_edit_body TEXT;")
    conn.execute("DELETE FROM schema_version;")
    conn.execute(
        "INSERT INTO schema_version(version) VALUES (?);",
        (CURRENT_SCHEMA_VERSION,),
    )


def schema_version(db_path: Path) -> int | None:
    if not db_path.exists():
        return None
    with connect(db_path) as conn:
        try:
            row = conn.execute("SELECT version FROM schema_version LIMIT 1;").fetchone()
        except sqlite3.OperationalError:
            return None
        return int(row["version"]) if row else None


# ---------- sessions ----------


def upsert_session(
    db_path: Path,
    session_id: str,
    project_root: str,
    last_prompt: str | None = None,
) -> None:
    now = utcnow_iso()
    with connect(db_path) as conn:
        existing = conn.execute("SELECT id FROM sessions WHERE id = ?;", (session_id,)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO sessions(id, project_root, started_at, last_seen_at, last_prompt) "
                "VALUES (?, ?, ?, ?, ?);",
                (session_id, project_root, now, now, last_prompt),
            )
        else:
            if last_prompt is None:
                conn.execute(
                    "UPDATE sessions SET last_seen_at = ? WHERE id = ?;",
                    (now, session_id),
                )
            else:
                conn.execute(
                    "UPDATE sessions SET last_seen_at = ?, last_prompt = ? WHERE id = ?;",
                    (now, last_prompt, session_id),
                )


def get_last_prompt(db_path: Path, session_id: str) -> str | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT last_prompt FROM sessions WHERE id = ?;", (session_id,)
        ).fetchone()
        return row["last_prompt"] if row else None


# ---------- decisions ----------


def insert_decision(db_path: Path, decision: Decision) -> int | None:
    """Insert a decision row. Returns its id, or None if it was a duplicate."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO decisions(
                created_at, project_root, file_path, symbol_name, symbol_kind,
                symbol_signature, pre_edit_hash, post_edit_hash,
                pre_edit_body, post_edit_body,
                what_was_wrong, what_fixed_it, rationale, user_excerpt,
                session_id, confidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                decision.created_at,
                decision.project_root,
                decision.file_path,
                decision.symbol_name,
                decision.symbol_kind,
                decision.symbol_signature,
                decision.pre_edit_hash,
                decision.post_edit_hash,
                decision.pre_edit_body,
                decision.post_edit_body,
                decision.what_was_wrong,
                decision.what_fixed_it,
                decision.rationale,
                decision.user_excerpt,
                decision.session_id,
                decision.confidence,
            ),
        )
        if cur.rowcount == 0:
            return None
        new_id = int(cur.lastrowid or 0)
        _supersede_prior_active(conn, decision, new_id)
        return new_id


def _supersede_prior_active(conn: sqlite3.Connection, decision: Decision, new_id: int) -> None:
    """Mark any earlier active decisions for the same symbol as superseded by this one."""
    conn.execute(
        """
        UPDATE decisions
           SET superseded_by = ?
         WHERE project_root = ?
           AND file_path = ?
           AND symbol_name = ?
           AND id != ?
           AND superseded_by IS NULL
           AND forgotten_at IS NULL;
        """,
        (
            new_id,
            decision.project_root,
            decision.file_path,
            decision.symbol_name,
            new_id,
        ),
    )


def active_decisions_for_symbol(
    db_path: Path,
    project_root: str,
    file_path: str,
    symbol_name: str,
) -> list[Decision]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM decisions
             WHERE project_root = ?
               AND file_path = ?
               AND symbol_name = ?
               AND superseded_by IS NULL
               AND forgotten_at IS NULL
             ORDER BY id DESC;
            """,
            (project_root, file_path, symbol_name),
        ).fetchall()
    return [_row_to_decision(r) for r in rows]


def list_decisions(
    db_path: Path,
    project_root: str | None = None,
    file_path: str | None = None,
    symbol: str | None = None,
    limit: int = 50,
    include_inactive: bool = False,
) -> list[Decision]:
    clauses: list[str] = []
    params: list[object] = []
    if project_root is not None:
        clauses.append("project_root = ?")
        params.append(project_root)
    if file_path is not None:
        clauses.append("file_path = ?")
        params.append(file_path)
    if symbol is not None:
        clauses.append("symbol_name = ?")
        params.append(symbol)
    if not include_inactive:
        clauses.append("superseded_by IS NULL")
        clauses.append("forgotten_at IS NULL")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM decisions{where} ORDER BY id DESC LIMIT ?;"
    params.append(limit)
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_decision(r) for r in rows]


def get_decision(db_path: Path, decision_id: int) -> Decision | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?;", (decision_id,)).fetchone()
    return _row_to_decision(row) if row else None


def forget_decision(db_path: Path, decision_id: int) -> bool:
    """Soft-delete a decision. Returns True if a row was updated."""
    with connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE decisions SET forgotten_at = ? WHERE id = ? AND forgotten_at IS NULL;",
            (utcnow_iso(), decision_id),
        )
        return cur.rowcount > 0


def search_decisions(db_path: Path, query: str, limit: int = 10) -> list[Decision]:
    """FTS5 full-text search across decision text fields."""
    fts_query = _to_fts_query(query)
    if not fts_query:
        return []
    with connect(db_path) as conn:
        try:
            rows = conn.execute(
                """
                SELECT d.* FROM decisions_fts
                  JOIN decisions d ON d.id = decisions_fts.rowid
                 WHERE decisions_fts MATCH ?
                   AND d.superseded_by IS NULL
                   AND d.forgotten_at IS NULL
                 ORDER BY rank
                 LIMIT ?;
                """,
                (fts_query, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    return [_row_to_decision(r) for r in rows]


def _to_fts_query(query: str) -> str:
    """Turn a user query into a safe FTS5 expression.

    FTS5 treats `-`, `*`, `:`, etc. as operators; an unsanitized query like
    `off-by-one` raises a syntax error. We extract alphanumeric tokens and
    OR-join them so the search is forgiving.
    """
    import re

    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def _row_to_decision(row: sqlite3.Row) -> Decision:
    keys = set(row.keys())
    pre_body = row["pre_edit_body"] if "pre_edit_body" in keys else None
    post_body = row["post_edit_body"] if "post_edit_body" in keys else None
    return Decision(
        id=row["id"],
        created_at=row["created_at"],
        project_root=row["project_root"],
        file_path=row["file_path"],
        symbol_name=row["symbol_name"],
        symbol_kind=row["symbol_kind"],
        symbol_signature=row["symbol_signature"],
        pre_edit_hash=row["pre_edit_hash"],
        post_edit_hash=row["post_edit_hash"],
        pre_edit_body=pre_body,
        post_edit_body=post_body,
        what_was_wrong=row["what_was_wrong"],
        what_fixed_it=row["what_fixed_it"],
        rationale=row["rationale"] or "",
        user_excerpt=row["user_excerpt"] or "",
        session_id=row["session_id"],
        confidence=float(row["confidence"]),
        superseded_by=row["superseded_by"],
        forgotten_at=row["forgotten_at"],
    )


# ---------- events ----------


def log_event(
    db_path: Path,
    session_id: str,
    event_type: str,
    payload: dict | None = None,
) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO events(created_at, session_id, event_type, payload_json) "
            "VALUES (?, ?, ?, ?);",
            (utcnow_iso(), session_id, event_type, json.dumps(payload or {}, default=str)),
        )
        return int(cur.lastrowid or 0)


def list_events(
    db_path: Path,
    session_id: str | None = None,
    limit: int = 100,
) -> list[Event]:
    clauses: list[str] = []
    params: list[object] = []
    if session_id is not None:
        clauses.append("session_id = ?")
        params.append(session_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM events{where} ORDER BY id DESC LIMIT ?;"
    params.append(limit)
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    out: list[Event] = []
    for r in rows:
        try:
            payload = json.loads(r["payload_json"])
        except Exception:
            payload = {}
        out.append(
            Event(
                id=r["id"],
                created_at=r["created_at"],
                session_id=r["session_id"],
                event_type=r["event_type"],
                payload=payload,
            )
        )
    return out


def iter_active_symbols(db_path: Path, project_root: str) -> Iterable[tuple[str, str]]:
    """Yield (file_path, symbol_name) for all active decisions in a project."""
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT file_path, symbol_name FROM decisions
             WHERE project_root = ?
               AND superseded_by IS NULL
               AND forgotten_at IS NULL;
            """,
            (project_root,),
        ).fetchall()
    for r in rows:
        yield r["file_path"], r["symbol_name"]
