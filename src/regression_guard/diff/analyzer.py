"""Map Claude Code tool inputs to (symbol, pre_body, post_body) tuples.

This module operates on the tool_input shape Claude Code passes to its hooks:

  Edit:       { file_path, old_string, new_string, replace_all? }
  MultiEdit:  { file_path, edits: [{ old_string, new_string, replace_all? }, ...] }
  Write:      { file_path, content }

For pre-tool-use (proposed-edit) calls, `current_text` is the file as it
currently exists on disk. For post-tool-use calls, the file already reflects
the edit, so `current_text` is what's on disk *now* (post) and we reconstruct
the pre-state by inverting the edit operations.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from regression_guard.models import EditTouch, Symbol
from regression_guard.symbols import extractor_for


@dataclass(frozen=True)
class FileChange:
    """A proposed or applied file rewrite."""

    file_path: str  # relative to project root (or whatever caller chose)
    pre_text: str
    post_text: str


def apply_edit(text: str, old_string: str, new_string: str, replace_all: bool) -> str:
    """Apply Claude Code's Edit semantics. Raises ValueError if old_string is missing."""
    if old_string == "":
        # Edit-with-empty-old is how Claude Code represents creating a new file.
        return new_string if text == "" else text + new_string
    if replace_all:
        if old_string not in text:
            raise ValueError("old_string not found in file")
        return text.replace(old_string, new_string)
    count = text.count(old_string)
    if count == 0:
        raise ValueError("old_string not found in file")
    if count > 1:
        raise ValueError("old_string is not unique in file; refusing to apply")
    return text.replace(old_string, new_string, 1)


def file_change_from_tool_input(
    tool_name: str,
    tool_input: dict,
    current_text: str,
    *,
    direction: str = "pre",
) -> FileChange:
    """Compute pre/post text for an edit.

    `direction` is "pre" when the file on disk has NOT yet been edited
    (PreToolUse), or "post" when the file already reflects the edit (PostToolUse).
    """
    file_path = str(tool_input.get("file_path", ""))
    if not file_path:
        raise ValueError("tool_input missing file_path")

    if tool_name == "Write":
        new_content = tool_input.get("content", "")
        if not isinstance(new_content, str):
            raise ValueError("Write tool_input.content must be a string")
        if direction == "pre":
            return FileChange(file_path=file_path, pre_text=current_text, post_text=new_content)
        # post: current_text already equals new_content; we don't have the pre.
        return FileChange(file_path=file_path, pre_text=current_text, post_text=current_text)

    if tool_name == "Edit":
        old_s = str(tool_input.get("old_string", ""))
        new_s = str(tool_input.get("new_string", ""))
        replace_all = bool(tool_input.get("replace_all", False))
        if direction == "pre":
            post_text = apply_edit(current_text, old_s, new_s, replace_all)
            return FileChange(file_path=file_path, pre_text=current_text, post_text=post_text)
        # post: invert by applying (new_s -> old_s) to the current (already-edited) text
        pre_text = apply_edit(current_text, new_s, old_s, replace_all)
        return FileChange(file_path=file_path, pre_text=pre_text, post_text=current_text)

    if tool_name == "MultiEdit":
        edits = tool_input.get("edits") or []
        if not isinstance(edits, list):
            raise ValueError("MultiEdit tool_input.edits must be a list")
        if direction == "pre":
            text = current_text
            for e in edits:
                text = apply_edit(
                    text,
                    str(e.get("old_string", "")),
                    str(e.get("new_string", "")),
                    bool(e.get("replace_all", False)),
                )
            return FileChange(file_path=file_path, pre_text=current_text, post_text=text)
        # post: invert in reverse order
        text = current_text
        for e in reversed(edits):
            text = apply_edit(
                text,
                str(e.get("new_string", "")),
                str(e.get("old_string", "")),
                bool(e.get("replace_all", False)),
            )
        return FileChange(file_path=file_path, pre_text=text, post_text=current_text)

    raise ValueError(f"Unsupported tool name: {tool_name}")


def analyze_change(change: FileChange) -> list[EditTouch]:
    """Identify which symbols changed across the edit, with their pre/post bodies.

    Symbol identity is by qualified name. A symbol present in only one side
    (added/removed) is reported with the body empty on the missing side, but
    only if the other side has it. A whole-file change in an unsupported
    language returns a single module-level touch.
    """
    extractor = extractor_for(change.file_path)
    if extractor is None:
        # Treat the entire file as a single module-level "symbol".
        if change.pre_text == change.post_text:
            return []
        module = Symbol(
            name=Path(change.file_path).stem or "module",
            kind="module",
            file_path=change.file_path,
            start_byte=0,
            end_byte=len(change.post_text.encode("utf-8")),
            start_line=1,
            end_line=max(1, change.post_text.count("\n") + 1),
            signature=None,
        )
        return [EditTouch(symbol=module, pre_body=change.pre_text, post_body=change.post_text)]

    pre_syms = extractor.extract(change.pre_text, change.file_path) if change.pre_text else []
    post_syms = extractor.extract(change.post_text, change.file_path) if change.post_text else []
    pre_by_name = {s.name: s for s in pre_syms}
    post_by_name = {s.name: s for s in post_syms}

    pre_bytes = change.pre_text.encode("utf-8")
    post_bytes = change.post_text.encode("utf-8")

    touches: list[EditTouch] = []
    seen: set[str] = set()
    for name, post_sym in post_by_name.items():
        seen.add(name)
        post_body = post_bytes[post_sym.start_byte : post_sym.end_byte].decode(
            "utf-8", errors="replace"
        )
        pre_sym = pre_by_name.get(name)
        if pre_sym is None:
            touches.append(EditTouch(symbol=post_sym, pre_body="", post_body=post_body))
            continue
        pre_body = pre_bytes[pre_sym.start_byte : pre_sym.end_byte].decode(
            "utf-8", errors="replace"
        )
        if pre_body != post_body:
            touches.append(EditTouch(symbol=post_sym, pre_body=pre_body, post_body=post_body))
    for name, pre_sym in pre_by_name.items():
        if name in seen:
            continue
        pre_body = pre_bytes[pre_sym.start_byte : pre_sym.end_byte].decode(
            "utf-8", errors="replace"
        )
        touches.append(EditTouch(symbol=pre_sym, pre_body=pre_body, post_body=""))

    return _drop_containing(touches)


def _drop_containing(touches: list[EditTouch]) -> list[EditTouch]:
    """Drop a touch if another touch's symbol is strictly contained inside it.

    When a method body changes, the enclosing class body also changes, but we
    want the innermost unit. A symbol's qualified name encodes containment
    (`Klass.method` is inside `Klass`), so we use a name-prefix test.
    """
    kept: list[EditTouch] = []
    for t in touches:
        outer_name = t.symbol.name
        if any(
            other is not t
            and other.symbol.file_path == t.symbol.file_path
            and other.symbol.name != outer_name
            and other.symbol.name.startswith(outer_name + ".")
            for other in touches
        ):
            continue
        kept.append(t)
    return kept


def is_meaningful_change(pre: str, post: str) -> bool:
    """True if pre/post differ by more than whitespace and comments."""
    if pre == post:
        return False
    return _strip_trivial(pre) != _strip_trivial(post)


def _strip_trivial(text: str) -> str:
    """Strip blank lines, leading whitespace, and full-line comments.

    Treats `#` (Python) and `//` (JS/TS) as line-comment markers; this is a
    heuristic and intentionally not language-aware.
    """
    out: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#") or s.startswith("//"):
            continue
        out.append(s)
    return "\n".join(out)
