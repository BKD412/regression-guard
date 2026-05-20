"""Paths, environment variables, and project-root resolution."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR_NAME = ".regression-guard"
DB_FILENAME = "store.db"
CONFIG_FILENAME = "config.toml"
HOOK_LOG_FILENAME = "hook.log"
CLAUDE_SETTINGS_PATH = Path(".claude") / "settings.json"

DEFAULT_CONFIG_TOML = """\
# Regression Guard configuration.
# mode: "warn" (default) injects captured context before edits;
#       "strict" additionally blocks edits that look like regressions.
mode = "warn"

[strict]
# Jaccard similarity thresholds for the strict-mode regression check.
# An edit is flagged as a regression when:
#   similarity(new_body, post_fix_body) < deny_below_post
#   AND similarity(new_body, pre_fix_body) > allow_above_pre
deny_below_post = 0.5
allow_above_pre = 0.5

[detect]
# Minimum confidence from the LLM classifier required to persist a decision.
min_confidence = 0.6
# Maximum number of symbols changed in a single edit for it to count as a "narrow" fix.
max_symbols = 3
# Maximum net line change for it to count as a "narrow" fix.
max_net_lines = 50

[llm]
# Anthropic model used for the fix-detection classifier.
model = "claude-haiku-4-5-20251001"
# Per-call timeout in seconds. If exceeded we fall back to heuristic-only summaries.
timeout_seconds = 8
"""


@dataclass(frozen=True)
class Config:
    """Resolved configuration for a Regression Guard project."""

    project_root: Path
    mode: str = "warn"
    deny_below_post: float = 0.5
    allow_above_pre: float = 0.5
    min_confidence: float = 0.6
    max_symbols: int = 3
    max_net_lines: int = 50
    llm_model: str = "claude-haiku-4-5-20251001"
    llm_timeout_seconds: float = 8.0
    raw: dict = field(default_factory=dict)

    @property
    def data_dir(self) -> Path:
        return self.project_root / DATA_DIR_NAME

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_FILENAME

    @property
    def config_path(self) -> Path:
        return self.data_dir / CONFIG_FILENAME

    @property
    def hook_log_path(self) -> Path:
        return self.data_dir / HOOK_LOG_FILENAME

    @property
    def claude_settings_path(self) -> Path:
        return self.project_root / CLAUDE_SETTINGS_PATH


def find_project_root(start: Path | None = None) -> Path:
    """Walk up from `start` looking for a `.git` dir or an existing `.regression-guard/`.

    Falls back to `start` (or CWD) if neither is found.
    """
    cwd = (start or Path.cwd()).resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / ".git").exists() or (candidate / DATA_DIR_NAME).exists():
            return candidate
    return cwd


def _coerce_float(value: object, default: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _coerce_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_config(project_root: Path | None = None) -> Config:
    """Load configuration for the given project root (or detect one)."""
    root = project_root or find_project_root()
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        root = Path(os.environ["CLAUDE_PROJECT_DIR"]).resolve()

    cfg_path = root / DATA_DIR_NAME / CONFIG_FILENAME
    raw: dict = {}
    if cfg_path.exists():
        try:
            raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}

    strict = raw.get("strict", {}) if isinstance(raw, dict) else {}
    detect = raw.get("detect", {}) if isinstance(raw, dict) else {}
    llm = raw.get("llm", {}) if isinstance(raw, dict) else {}

    mode = str(raw.get("mode", "warn")).lower()
    if mode not in {"warn", "strict"}:
        mode = "warn"

    return Config(
        project_root=root,
        mode=mode,
        deny_below_post=_coerce_float(strict.get("deny_below_post"), 0.5),
        allow_above_pre=_coerce_float(strict.get("allow_above_pre"), 0.5),
        min_confidence=_coerce_float(detect.get("min_confidence"), 0.6),
        max_symbols=_coerce_int(detect.get("max_symbols"), 3),
        max_net_lines=_coerce_int(detect.get("max_net_lines"), 50),
        llm_model=str(llm.get("model", "claude-haiku-4-5-20251001")),
        llm_timeout_seconds=_coerce_float(llm.get("timeout_seconds"), 8.0),
        raw=raw if isinstance(raw, dict) else {},
    )


def write_default_config(path: Path) -> None:
    """Write the default config TOML to `path` if it doesn't already exist."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")


def set_mode(config_path: Path, mode: str) -> None:
    """Rewrite the `mode = "..."` line in config.toml, preserving other content."""
    if mode not in {"warn", "strict"}:
        raise ValueError(f"mode must be 'warn' or 'strict', got {mode!r}")
    if not config_path.exists():
        write_default_config(config_path)
    text = config_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    replaced = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("mode") and "=" in stripped:
            lines[i] = f'mode = "{mode}"'
            replaced = True
            break
    if not replaced:
        lines.insert(0, f'mode = "{mode}"')
    config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
