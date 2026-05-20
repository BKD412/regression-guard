"""Shared Symbol type and extractor protocol."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from regression_guard.models import Symbol


@runtime_checkable
class SymbolExtractor(Protocol):
    """Pull a flat list of top-level and class-member symbols from source code."""

    def extract(self, source: str, file_path: str) -> list[Symbol]: ...


def find_symbol_at(symbols: list[Symbol], byte_offset: int) -> Symbol | None:
    """Return the innermost symbol whose byte range contains `byte_offset`."""
    best: Symbol | None = None
    for s in symbols:
        if s.start_byte <= byte_offset < s.end_byte:
            if best is None or (s.end_byte - s.start_byte) < (best.end_byte - best.start_byte):
                best = s
    return best


def find_symbols_overlapping(symbols: list[Symbol], start_byte: int, end_byte: int) -> list[Symbol]:
    """Return symbols whose byte range overlaps [start_byte, end_byte)."""
    out: list[Symbol] = []
    for s in symbols:
        if s.start_byte < end_byte and s.end_byte > start_byte:
            out.append(s)
    return out


__all__ = ["Symbol", "SymbolExtractor", "find_symbol_at", "find_symbols_overlapping"]
