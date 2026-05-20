"""Tests for the deterministic fix-signal heuristic."""

from __future__ import annotations

from regression_guard.detect.heuristic import (
    diff_is_narrow,
    evaluate,
    prompt_mentions_bug,
)
from regression_guard.models import EditTouch, Symbol


def _touch(name: str, pre: str, post: str) -> EditTouch:
    return EditTouch(
        symbol=Symbol(
            name=name,
            kind="function",
            file_path="app.py",
            start_byte=0,
            end_byte=len(post),
            start_line=1,
            end_line=1,
            signature=None,
        ),
        pre_body=pre,
        post_body=post,
    )


def test_prompt_keywords_match() -> None:
    assert prompt_mentions_bug("there's a bug in compute") == "bug"
    assert prompt_mentions_bug("It throws an error here") == "throws"
    assert prompt_mentions_bug("can you fix the off-by-one?") == "fix"
    assert prompt_mentions_bug("doesn't work after refresh") == "doesn't work"
    assert prompt_mentions_bug("refactor for readability") is None
    assert prompt_mentions_bug("") is None
    assert prompt_mentions_bug(None) is None


def test_diff_is_narrow_caps_symbol_count_and_lines() -> None:
    touches = [
        _touch("a", "1", "2"),
        _touch("b", "1", "2"),
        _touch("c", "1", "2"),
    ]
    assert diff_is_narrow(touches, "", "", max_symbols=3, max_net_lines=10) is True

    too_many = touches + [_touch("d", "1", "2")]
    assert diff_is_narrow(too_many, "", "", max_symbols=3, max_net_lines=10) is False


def test_diff_is_narrow_caps_line_delta() -> None:
    touches = [_touch("a", "1", "2")]
    big_pre = ""
    big_post = "\n" * 100
    assert diff_is_narrow(touches, big_pre, big_post, max_symbols=3, max_net_lines=50) is False


def test_evaluate_fires_on_bug_prompt_and_narrow_meaningful_diff() -> None:
    touch = _touch("compute", "return n+1\n", "return n\n")
    result = evaluate(
        user_prompt="this throws an off-by-one error",
        touches=[touch],
        pre_text="def compute(): return n+1\n",
        post_text="def compute(): return n\n",
        max_symbols=3,
        max_net_lines=50,
    )
    assert result.fires is True
    assert result.matched_keyword in {"error", "throws"}
    assert any("narrow" in r for r in result.reasons)


def test_evaluate_does_not_fire_for_refactor_prompt() -> None:
    touch = _touch("compute", "return a + b\n", "return b + a\n")
    result = evaluate(
        user_prompt="please refactor compute for clarity",
        touches=[touch],
        pre_text="x",
        post_text="y",
        max_symbols=3,
        max_net_lines=50,
    )
    assert result.fires is False


def test_evaluate_does_not_fire_when_only_whitespace_changes() -> None:
    touch = _touch("compute", "return 1\n", "return 1  \n")
    result = evaluate(
        user_prompt="fix the bug",
        touches=[touch],
        pre_text="def compute(): return 1\n",
        post_text="def compute(): return 1  \n",
        max_symbols=3,
        max_net_lines=50,
    )
    assert result.fires is False
    assert result.meaningful_symbols == []
