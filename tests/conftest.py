"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """A fresh directory that looks like a tiny git project root."""
    (tmp_path / ".git").mkdir()
    return tmp_path
