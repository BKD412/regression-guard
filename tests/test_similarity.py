"""Tests for the Jaccard similarity helper."""

from __future__ import annotations

from regression_guard.guard.similarity import jaccard, looks_like_regression, tokenize


def test_tokenize_includes_identifiers_and_punct() -> None:
    toks = tokenize("def f(n): return n + 1")
    assert "def" in toks
    assert "f" in toks
    assert "n" in toks
    assert "+" in toks
    assert "1" in toks


def test_jaccard_identity_and_disjoint() -> None:
    assert jaccard("a b c", "a b c") == 1.0
    assert jaccard("a b c", "x y z") == 0.0
    assert jaccard("", "") == 1.0
    assert jaccard("a", "") == 0.0


def test_looks_like_regression_true() -> None:
    pre = "for i in range(n + 1): total += i"
    post = "for i in range(n): total += i"
    proposed = "for i in range(n + 1): total += i"  # restored the bug
    assert (
        looks_like_regression(
            proposed_body=proposed,
            post_fix_body=post,
            pre_fix_body=pre,
            deny_below_post=0.95,
            allow_above_pre=0.5,
        )
        is True
    )


def test_looks_like_regression_false_for_legit_refactor() -> None:
    pre = "for i in range(n + 1): total += i"
    post = "for i in range(n): total += i"
    # Equivalent refactor that keeps the fix — different shape, but n boundary preserved
    proposed = "total = sum(range(n))"
    assert (
        looks_like_regression(
            proposed_body=proposed,
            post_fix_body=post,
            pre_fix_body=pre,
            deny_below_post=0.5,
            allow_above_pre=0.5,
        )
        is False
    )


def test_no_pre_body_does_not_block() -> None:
    """Spec: if we lack the pre-fix body we can't make the call — don't block."""
    proposed = "completely different code"
    assert (
        looks_like_regression(
            proposed_body=proposed,
            post_fix_body="some other code",
            pre_fix_body=None,
            deny_below_post=0.5,
            allow_above_pre=0.5,
        )
        is False
    )
