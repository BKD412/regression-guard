"""Anthropic-Haiku-backed fix classifier.

The classifier takes the user prompt and a unified diff and returns JSON:

  { "is_fix": bool, "confidence": 0..1,
    "what_was_wrong": "...", "what_fixed_it": "...", "rationale": "..." }

If the API key is missing, the timeout fires, or the response can't be parsed,
we fall back to heuristic-only summaries so the capture pipeline still runs.
"""

from __future__ import annotations

import difflib
import json
import os
import re
from dataclasses import dataclass

from regression_guard.models import EditTouch, FixSignal

CLASSIFIER_PROMPT = """\
You classify whether an AI coding agent's code edit was a BUG FIX.

You will receive:
- USER_PROMPT: the message that triggered the edit
- DIFF: a unified diff of the change, scoped to one symbol

Reply with a single JSON object, no prose, no markdown fences. Fields:
  "is_fix":         boolean. true ONLY if the edit clearly fixes a defect
                    (off-by-one, wrong condition, missing null check, mishandled
                    edge case, broken contract, etc.). Refactors, renames,
                    feature additions, docs, formatting, dependency bumps are NOT fixes.
  "confidence":     number from 0.0 to 1.0. Be calibrated — 0.95 means you'd
                    bet money. If uncertain, set is_fix=false and confidence<0.5.
  "what_was_wrong": one short sentence describing the defect (under 160 chars).
  "what_fixed_it":  one short sentence describing the corrective change (under 160 chars).
  "rationale":      one or two sentences explaining WHY the new code looks the
                    way it does — the invariant or constraint that the fix enforces.
                    This is the most important field for preventing regressions.

If unsure, return is_fix=false. Never return any text outside the JSON object.
"""


@dataclass
class ClassifyInput:
    user_prompt: str
    file_path: str
    symbol_name: str
    pre_body: str
    post_body: str


def _make_diff(pre: str, post: str, file_path: str, symbol: str) -> str:
    pre_lines = pre.splitlines(keepends=True) or [""]
    post_lines = post.splitlines(keepends=True) or [""]
    diff = difflib.unified_diff(
        pre_lines,
        post_lines,
        fromfile=f"a/{file_path}::{symbol} (before)",
        tofile=f"b/{file_path}::{symbol} (after)",
        lineterm="",
    )
    return "".join(diff)


def _coerce_response(text: str) -> dict | None:
    """Extract a JSON object from a model response, even if wrapped in code fences."""
    text = text.strip()
    # Strip ```json ... ``` or ``` ... ``` fences
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    # Try direct parse
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    # Fall back: take the first {...} block
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def heuristic_fallback(prompt: str, touch: EditTouch) -> FixSignal:
    """A minimal FixSignal we can persist without LLM help."""
    snippet = (prompt or "").strip().replace("\n", " ")
    if len(snippet) > 140:
        snippet = snippet[:137] + "..."
    return FixSignal(
        is_fix=True,
        confidence=0.6,
        what_was_wrong=snippet or "User reported a defect.",
        what_fixed_it=f"Edit to {touch.symbol.name} ({touch.symbol.kind}).",
        rationale="Captured without LLM summarization; review and edit if needed.",
    )


def classify(
    inp: ClassifyInput,
    *,
    model: str,
    timeout_seconds: float,
) -> FixSignal | None:
    """Call Anthropic Haiku. Returns None if API key missing or call fails."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return None

    try:
        from anthropic import Anthropic
    except ImportError:
        return None

    diff = _make_diff(inp.pre_body, inp.post_body, inp.file_path, inp.symbol_name)
    if len(diff) > 4000:
        diff = diff[:4000] + "\n... (truncated)\n"
    user_message = f"USER_PROMPT:\n{inp.user_prompt or '(no prompt available)'}\n\nDIFF:\n{diff}\n"

    client = Anthropic(api_key=api_key, timeout=timeout_seconds)
    for attempt in range(2):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=400,
                system=CLASSIFIER_PROMPT,
                messages=[{"role": "user", "content": user_message}],
            )
        except Exception:
            return None
        text_chunks: list[str] = []
        for block in response.content or []:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                text_chunks.append(text)
        raw = "".join(text_chunks).strip()
        obj = _coerce_response(raw)
        if obj is not None:
            try:
                return FixSignal(
                    is_fix=bool(obj.get("is_fix", False)),
                    confidence=max(0.0, min(1.0, float(obj.get("confidence", 0.0)))),
                    what_was_wrong=str(obj.get("what_was_wrong", ""))[:240],
                    what_fixed_it=str(obj.get("what_fixed_it", ""))[:240],
                    rationale=str(obj.get("rationale", ""))[:480],
                )
            except (TypeError, ValueError):
                pass
        if attempt == 0:
            # Retry once with a stricter instruction.
            user_message += (
                "\n\nReminder: reply with a single JSON object only. "
                "No prose, no markdown fences, no commentary."
            )
            continue
    return None
