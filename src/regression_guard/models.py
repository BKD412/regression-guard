"""Dataclasses used across the package."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

SymbolKind = Literal["function", "method", "class", "module"]


@dataclass(frozen=True)
class Symbol:
    """A code symbol identified in a source file."""

    name: str  # e.g. "AuthService.login" or "module"
    kind: SymbolKind
    file_path: str  # relative to project root
    start_byte: int
    end_byte: int
    start_line: int  # 1-indexed
    end_line: int  # 1-indexed, inclusive
    signature: str | None = None  # best-effort one-line signature


@dataclass
class EditTouch:
    """One symbol's pre/post body across an edit."""

    symbol: Symbol
    pre_body: str
    post_body: str

    @property
    def changed(self) -> bool:
        return self.pre_body != self.post_body


@dataclass
class FixSignal:
    """Output of the fix-detection pipeline for a single symbol touch."""

    is_fix: bool
    confidence: float
    what_was_wrong: str
    what_fixed_it: str
    rationale: str = ""


@dataclass
class Decision:
    """A captured fix anchored to a specific symbol."""

    id: int | None
    created_at: str
    project_root: str
    file_path: str
    symbol_name: str
    symbol_kind: str
    symbol_signature: str | None
    pre_edit_hash: str | None
    post_edit_hash: str
    what_was_wrong: str
    what_fixed_it: str
    rationale: str
    user_excerpt: str
    session_id: str
    confidence: float
    pre_edit_body: str | None = None
    post_edit_body: str | None = None
    superseded_by: int | None = None
    forgotten_at: str | None = None


def utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string with seconds precision."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Event:
    """A row in the events table — for replay/debugging."""

    id: int | None
    created_at: str
    session_id: str
    event_type: str
    payload: dict = field(default_factory=dict)
