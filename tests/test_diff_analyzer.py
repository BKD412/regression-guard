"""Tests for the Edit/MultiEdit/Write diff analyzer."""

from __future__ import annotations

from regression_guard.diff.analyzer import (
    analyze_change,
    apply_edit,
    file_change_from_tool_input,
    is_meaningful_change,
)

# ---------- Python: 3 scenarios ----------


def test_py_edit_one_function() -> None:
    before = (
        "def sum_first_n(n):\n"
        "    total = 0\n"
        "    for i in range(n + 1):\n"
        "        total += i\n"
        "    return total\n"
        "\n"
        "def greet(name):\n"
        "    return f'hello {name}'\n"
    )
    tool_input = {
        "file_path": "app.py",
        "old_string": "    for i in range(n + 1):\n",
        "new_string": "    for i in range(n):\n",
    }
    change = file_change_from_tool_input("Edit", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = [t.symbol.name for t in touches]
    assert names == ["sum_first_n"]
    assert "range(n + 1)" in touches[0].pre_body
    assert "range(n)" in touches[0].post_body
    assert is_meaningful_change(touches[0].pre_body, touches[0].post_body)


def test_py_multiedit_method_and_function() -> None:
    before = (
        "class AuthService:\n"
        "    def login(self, user, password):\n"
        "        return user == password\n"
        "\n"
        "def greet(name):\n"
        "    return f'hi {name}'\n"
    )
    tool_input = {
        "file_path": "auth.py",
        "edits": [
            {
                "old_string": "        return user == password\n",
                "new_string": "        return self.store.check(user, password)\n",
            },
            {
                "old_string": "    return f'hi {name}'\n",
                "new_string": "    return f'hello {name}'\n",
            },
        ],
    }
    change = file_change_from_tool_input("MultiEdit", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = sorted(t.symbol.name for t in touches)
    assert names == ["AuthService.login", "greet"]


def test_py_write_replaces_whole_file() -> None:
    before = "def a():\n    return 1\n"
    after = "def a():\n    return 1\n\ndef b():\n    return 2\n"
    tool_input = {"file_path": "x.py", "content": after}
    change = file_change_from_tool_input("Write", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = sorted(t.symbol.name for t in touches)
    assert names == ["b"]


# ---------- TypeScript: 3 scenarios ----------


def test_ts_edit_one_function() -> None:
    before = (
        "export function sumFirstN(n: number): number {\n"
        "  let total = 0;\n"
        "  for (let i = 0; i <= n; i += 1) {\n"
        "    total += i;\n"
        "  }\n"
        "  return total;\n"
        "}\n"
    )
    tool_input = {
        "file_path": "math.ts",
        "old_string": "i <= n",
        "new_string": "i < n",
    }
    change = file_change_from_tool_input("Edit", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = [t.symbol.name for t in touches]
    assert names == ["sumFirstN"]
    assert "i <= n" in touches[0].pre_body
    assert "i < n" in touches[0].post_body


def test_ts_multiedit_class_method_and_arrow() -> None:
    before = (
        "export const greet = (n: string): string => `hi ${n}`;\n"
        "\n"
        "export class AuthService {\n"
        "  login(u: string, p: string): boolean {\n"
        "    return u === p;\n"
        "  }\n"
        "}\n"
    )
    tool_input = {
        "file_path": "auth.ts",
        "edits": [
            {"old_string": "`hi ${n}`", "new_string": "`hello ${n}`"},
            {"old_string": "return u === p;", "new_string": "return this.store.check(u, p);"},
        ],
    }
    change = file_change_from_tool_input("MultiEdit", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = sorted(t.symbol.name for t in touches)
    assert names == ["AuthService.login", "greet"]


def test_ts_write_adds_new_function() -> None:
    before = "export function a(): number { return 1; }\n"
    after = before + "export function b(): number { return 2; }\n"
    tool_input = {"file_path": "x.ts", "content": after}
    change = file_change_from_tool_input("Write", tool_input, before, direction="pre")
    touches = analyze_change(change)
    names = sorted(t.symbol.name for t in touches)
    assert names == ["b"]


# ---------- direction=post (PostToolUse) ----------


def test_post_direction_inverts_edit() -> None:
    # File on disk already reflects the new content
    post_text = "def f():\n    return 2\n"
    tool_input = {
        "file_path": "x.py",
        "old_string": "    return 1\n",
        "new_string": "    return 2\n",
    }
    change = file_change_from_tool_input("Edit", tool_input, post_text, direction="post")
    assert change.pre_text == "def f():\n    return 1\n"
    assert change.post_text == post_text


def test_post_direction_inverts_multiedit_order() -> None:
    # Two edits applied in order; reversing must use reverse order to invert
    final = "def f():\n    return 30\n"
    tool_input = {
        "file_path": "x.py",
        "edits": [
            {"old_string": "return 1", "new_string": "return 20"},
            {"old_string": "return 20", "new_string": "return 30"},
        ],
    }
    change = file_change_from_tool_input("MultiEdit", tool_input, final, direction="post")
    assert change.pre_text == "def f():\n    return 1\n"


# ---------- helpers ----------


def test_apply_edit_uniqueness_guard() -> None:
    try:
        apply_edit("aa", "a", "b", replace_all=False)
    except ValueError as exc:
        assert "unique" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_apply_edit_replace_all() -> None:
    assert apply_edit("aaa", "a", "b", replace_all=True) == "bbb"


def test_is_meaningful_change_ignores_whitespace_and_comments() -> None:
    pre = "def f():\n    return 1\n"
    post = "def f():\n    # added a comment\n    return 1\n"
    assert is_meaningful_change(pre, post) is False
    post2 = "def f():\n    return 2\n"
    assert is_meaningful_change(pre, post2) is True


def test_unsupported_language_returns_module_touch() -> None:
    before = "fn main() { 1 }\n"
    tool_input = {"file_path": "main.rs", "old_string": "1 }", "new_string": "2 }"}
    change = file_change_from_tool_input("Edit", tool_input, before, direction="pre")
    touches = analyze_change(change)
    assert len(touches) == 1
    assert touches[0].symbol.kind == "module"
    assert touches[0].symbol.name == "main"
