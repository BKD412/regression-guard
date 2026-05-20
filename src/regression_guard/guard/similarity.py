"""Token-level Jaccard similarity for the strict-mode regression check.

This is intentionally simple. v0 ships with token-based Jaccard scoped to the
*touched symbol's body* (not the whole file). Refinements live downstream of
real user feedback, not premature optimization.
"""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+(?:\.[0-9]+)?|[^\s\w]")


def tokenize(text: str) -> list[str]:
    """Split source into a flat list of identifier/number/punct tokens.

    Whitespace and comments are not stripped here — the caller should pass in
    body text that's already meaningful (we use this on extracted symbol bodies).
    """
    return _TOKEN_RE.findall(text)


def jaccard(a: str, b: str) -> float:
    """Token-set Jaccard similarity in [0, 1]. Empty inputs return 0.0 unless both empty."""
    sa = set(tokenize(a))
    sb = set(tokenize(b))
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    inter = sa & sb
    union = sa | sb
    return len(inter) / len(union)


def looks_like_regression(
    *,
    proposed_body: str,
    post_fix_body: str,
    pre_fix_body: str | None,
    deny_below_post: float,
    allow_above_pre: float,
    min_gap: float = 0.05,
) -> bool:
    """Return True if the proposed body looks like it's undoing the captured fix.

    Two signals can fire:

    1. Absolute: proposed body has very low Jaccard with the post-fix body
       (`< deny_below_post`) AND high Jaccard with the pre-fix body
       (`> allow_above_pre`) — the proposed change has thrown out the fix.
    2. Comparative: proposed body is more similar to the pre-fix body than to
       the post-fix body by more than `min_gap`. This catches the common case
       where the edit is small (e.g. a single token restored) — the absolute
       Jaccard is high in both directions, but the proposed version pulls
       toward the buggy shape.

    Without a captured pre-fix body we can't determine direction — be conservative
    and don't block.
    """
    if not pre_fix_body:
        return False
    sim_post = jaccard(proposed_body, post_fix_body)
    sim_pre = jaccard(proposed_body, pre_fix_body)

    if sim_post < deny_below_post and sim_pre > allow_above_pre:
        return True
    if sim_pre > sim_post + min_gap:
        return True
    return False
