"""Tests for the Python symbol extractor."""

from __future__ import annotations

from pathlib import Path

from regression_guard.symbols import extractor_for, is_supported
from regression_guard.symbols.python_ext import PythonExtractor

FIXTURE = Path(__file__).parent / "fixtures" / "python_sample.py"


def _names(symbols) -> list[str]:
    return [s.name for s in symbols]


def test_extract_top_level_and_methods() -> None:
    source = FIXTURE.read_text()
    syms = PythonExtractor().extract(source, "fixtures/python_sample.py")
    names = _names(syms)

    assert "sum_first_n" in names
    assert "greet" in names
    assert "AuthService" in names
    assert "AuthService.__init__" in names
    assert "AuthService.login" in names
    assert "AuthService.normalize" in names
    assert "_unused_helper" in names


def test_kinds() -> None:
    syms = PythonExtractor().extract(FIXTURE.read_text(), "x.py")
    by_name = {s.name: s for s in syms}
    assert by_name["sum_first_n"].kind == "function"
    assert by_name["AuthService"].kind == "class"
    assert by_name["AuthService.login"].kind == "method"
    assert by_name["AuthService.normalize"].kind == "method"


def test_decorated_method_is_captured() -> None:
    src = "class C:\n    @classmethod\n    def make(cls):\n        return cls()\n"
    syms = PythonExtractor().extract(src, "x.py")
    names = _names(syms)
    assert "C" in names
    assert "C.make" in names


def test_module_with_no_definitions() -> None:
    syms = PythonExtractor().extract("x = 1\ny = 2\n", "x.py")
    assert syms == []


def test_dispatch_by_extension() -> None:
    assert is_supported("foo.py")
    assert is_supported("foo.ts")
    assert is_supported("foo.tsx")
    assert is_supported("foo.js")
    assert is_supported("foo.jsx")
    assert not is_supported("foo.rs")
    assert isinstance(extractor_for("foo.py"), PythonExtractor)


def test_byte_ranges_are_consistent() -> None:
    src = FIXTURE.read_text()
    src_bytes = src.encode("utf-8")
    syms = PythonExtractor().extract(src, "x.py")
    for s in syms:
        chunk = src_bytes[s.start_byte : s.end_byte].decode("utf-8")
        if s.kind in ("function", "method"):
            assert chunk.lstrip().startswith(("def ", "@"))
        elif s.kind == "class":
            assert chunk.lstrip().startswith(("class ", "@"))
