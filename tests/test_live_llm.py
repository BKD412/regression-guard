"""Opt-in live test against the real Anthropic Haiku classifier.

Skipped unless ANTHROPIC_API_KEY is set. Marked `live` so the default
`pytest -q` run does not collect it; opt in with `pytest -m live`.

Run:
    ANTHROPIC_API_KEY=sk-... pytest -m live -v
"""

from __future__ import annotations

import os

import pytest

from regression_guard.detect.llm import ClassifyInput, classify

pytestmark = pytest.mark.live


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="ANTHROPIC_API_KEY not set; live API test is opt-in",
)
def test_classify_real_off_by_one_fix() -> None:
    """The canonical off-by-one diff from spec §15 should be classified as a fix."""
    pre_body = (
        "def sum_first_n(n):\n"
        "    total = 0\n"
        "    for i in range(n + 1):\n"
        "        total += i\n"
        "    return total\n"
    )
    post_body = pre_body.replace("range(n + 1)", "range(n)")

    signal = classify(
        ClassifyInput(
            user_prompt="There is an off-by-one bug in sum_first_n; please fix it.",
            file_path="app.py",
            symbol_name="sum_first_n",
            pre_body=pre_body,
            post_body=post_body,
        ),
        model="claude-haiku-4-5-20251001",
        timeout_seconds=15.0,
    )

    assert signal is not None, "classify() returned None — API call failed or response unparseable"
    assert signal.is_fix is True, f"expected is_fix=True, got {signal!r}"
    assert signal.confidence >= 0.6, f"expected confidence >= 0.6, got {signal.confidence}"
    assert signal.what_was_wrong.strip(), "what_was_wrong is empty"
    assert signal.what_fixed_it.strip(), "what_fixed_it is empty"
    assert signal.rationale.strip(), "rationale is empty"

    haystack = " ".join(
        [signal.what_was_wrong, signal.what_fixed_it, signal.rationale]
    ).lower()
    assert "range" in haystack or "off" in haystack or "n + 1" in haystack or "n+1" in haystack, (
        f"expected the summary to reference the buggy shape; got: {haystack!r}"
    )


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="ANTHROPIC_API_KEY not set; live API test is opt-in",
)
def test_classify_real_refactor_is_not_a_fix() -> None:
    """A pure variable rename should NOT be classified as a fix."""
    pre_body = (
        "def total_for(numbers):\n"
        "    s = 0\n"
        "    for x in numbers:\n"
        "        s += x\n"
        "    return s\n"
    )
    post_body = (
        "def total_for(numbers):\n"
        "    accumulator = 0\n"
        "    for value in numbers:\n"
        "        accumulator += value\n"
        "    return accumulator\n"
    )

    signal = classify(
        ClassifyInput(
            user_prompt="Rename variables in total_for for clarity.",
            file_path="util.py",
            symbol_name="total_for",
            pre_body=pre_body,
            post_body=post_body,
        ),
        model="claude-haiku-4-5-20251001",
        timeout_seconds=15.0,
    )

    assert signal is not None, "classify() returned None"
    # A well-calibrated classifier should either say is_fix=False, or if it
    # says True, only with low confidence (which the post-tool hook would then
    # reject via min_confidence). Accept either as long as the decision wouldn't
    # be persisted.
    if signal.is_fix:
        assert signal.confidence < 0.6, (
            f"refactor was classified as a high-confidence fix: {signal!r}"
        )
