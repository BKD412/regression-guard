"""Tests for the JS/TS symbol extractor."""

from __future__ import annotations

from pathlib import Path

from regression_guard.symbols.js_ext import JsTsExtractor

FIXTURE = Path(__file__).parent / "fixtures" / "ts_sample.ts"


def _names(symbols) -> list[str]:
    return [s.name for s in symbols]


def test_extract_ts_top_level_and_methods() -> None:
    syms = JsTsExtractor(language="typescript").extract(
        FIXTURE.read_text(), "fixtures/ts_sample.ts"
    )
    names = _names(syms)
    assert "sumFirstN" in names
    assert "greet" in names
    assert "AuthService" in names
    assert "AuthService.login" in names
    assert "AuthService.normalize" in names
    assert "UserRecord" in names
    assert "Token" in names


def test_javascript_function_and_class() -> None:
    src = (
        "function add(a, b) { return a + b; }\n"
        "const sub = (a, b) => a - b;\n"
        "class Counter {\n"
        "  constructor() { this.n = 0; }\n"
        "  inc() { this.n += 1; }\n"
        "  static zero() { return new Counter(); }\n"
        "}\n"
    )
    syms = JsTsExtractor(language="javascript").extract(src, "x.js")
    names = _names(syms)
    assert "add" in names
    assert "sub" in names
    assert "Counter" in names
    assert "Counter.inc" in names
    assert "Counter.zero" in names
    assert "Counter.constructor" in names


def test_exported_function_declaration() -> None:
    src = "export function foo() { return 1; }\nexport default function bar() { return 2; }\n"
    syms = JsTsExtractor(language="javascript").extract(src, "x.js")
    names = _names(syms)
    assert "foo" in names
    # `export default function bar` — bar should still be captured by name
    assert "bar" in names


def test_byte_ranges_are_consistent_ts() -> None:
    src = FIXTURE.read_text()
    src_bytes = src.encode("utf-8")
    syms = JsTsExtractor(language="typescript").extract(src, "x.ts")
    for s in syms:
        chunk = src_bytes[s.start_byte : s.end_byte].decode("utf-8")
        # Just verify the start byte points inside the file
        assert s.start_byte < s.end_byte
        assert len(chunk) > 0
