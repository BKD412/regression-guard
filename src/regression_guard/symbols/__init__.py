"""Symbol extraction for Python and JS/TS source files."""

from __future__ import annotations

from pathlib import Path

from regression_guard.symbols.base import Symbol, SymbolExtractor
from regression_guard.symbols.js_ext import JsTsExtractor
from regression_guard.symbols.python_ext import PythonExtractor

_PYTHON_EXTS = {".py"}
_JS_EXTS = {".js", ".jsx", ".mjs", ".cjs"}
_TS_EXTS = {".ts", ".tsx"}


def extractor_for(file_path: str | Path) -> SymbolExtractor | None:
    """Return the right extractor for a file's extension, or None if unsupported."""
    suffix = Path(file_path).suffix.lower()
    if suffix in _PYTHON_EXTS:
        return PythonExtractor()
    if suffix in _JS_EXTS:
        return JsTsExtractor(language="javascript")
    if suffix == ".ts":
        return JsTsExtractor(language="typescript")
    if suffix == ".tsx":
        return JsTsExtractor(language="tsx")
    return None


def is_supported(file_path: str | Path) -> bool:
    return extractor_for(file_path) is not None


__all__ = [
    "Symbol",
    "SymbolExtractor",
    "PythonExtractor",
    "JsTsExtractor",
    "extractor_for",
    "is_supported",
]
