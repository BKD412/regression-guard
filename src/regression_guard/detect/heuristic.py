"""Deterministic fix-signal heuristics.

The heuristic is the gate before any LLM call. It must be cheap and have very
few false negatives on the "user reports a bug, agent fixes it" path. False
positives are fine — the LLM classifier is the second gate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from regression_guard.diff.analyzer import is_meaningful_change
from regression_guard.models import EditTouch

_BUG_PATTERN = re.compile(
    r"\b("
    r"bug|bugs|buggy|"
    r"error|errors|"
    r"broken|"
    r"doesn'?t\s+work|not\s+working|"
    r"fix|fixes|fixed|"
    r"crash|crashes|crashed|"
    r"wrong|incorrect|"
    r"unexpected|"
    r"regression|"
    r"throws?|throwing|"
    r"fails?|failing|failed|"
    r"issue|"
    r"problem"
    r")\b",
    re.IGNORECASE,
)


@dataclass
class HeuristicResult:
    fires: bool
    reasons: list[str]
    matched_keyword: str | None
    narrow: bool
    meaningful_symbols: list[EditTouch]


def prompt_mentions_bug(prompt: str | None) -> str | None:
    """Return the matched keyword, or None if no bug-indicator was found."""
    if not prompt:
        return None
    m = _BUG_PATTERN.search(prompt)
    return m.group(1).lower() if m else None


def diff_is_narrow(
    touches: list[EditTouch],
    pre_text: str,
    post_text: str,
    *,
    max_symbols: int,
    max_net_lines: int,
) -> bool:
    """A 'fix' should be a narrow change: few symbols, small line delta."""
    meaningful = [t for t in touches if t.changed]
    if not meaningful or len(meaningful) > max_symbols:
        return False
    pre_lines = pre_text.count("\n")
    post_lines = post_text.count("\n")
    if abs(post_lines - pre_lines) > max_net_lines:
        return False
    return True


def evaluate(
    *,
    user_prompt: str | None,
    touches: list[EditTouch],
    pre_text: str,
    post_text: str,
    max_symbols: int,
    max_net_lines: int,
) -> HeuristicResult:
    """Run the full heuristic. The caller still owns the LLM-or-not decision."""
    matched = prompt_mentions_bug(user_prompt)
    reasons: list[str] = []
    if matched:
        reasons.append(f"prompt mentions '{matched}'")
    narrow = diff_is_narrow(
        touches,
        pre_text,
        post_text,
        max_symbols=max_symbols,
        max_net_lines=max_net_lines,
    )
    if narrow:
        reasons.append("narrow diff")
    meaningful = [t for t in touches if is_meaningful_change(t.pre_body, t.post_body)]
    if meaningful:
        reasons.append(f"{len(meaningful)} meaningful symbol change(s)")

    fires = bool(matched) and narrow and bool(meaningful)
    return HeuristicResult(
        fires=fires,
        reasons=reasons,
        matched_keyword=matched,
        narrow=narrow,
        meaningful_symbols=meaningful,
    )
