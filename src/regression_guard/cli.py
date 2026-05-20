"""Click-based CLI for Regression Guard."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import click

from regression_guard import __version__
from regression_guard.config import (
    CONFIG_FILENAME,
    DATA_DIR_NAME,
    DB_FILENAME,
    HOOK_LOG_FILENAME,
    find_project_root,
    load_config,
    set_mode,
    write_default_config,
)
from regression_guard.db import (
    forget_decision,
    get_decision,
    init_db,
    list_decisions,
    list_events,
    schema_version,
)
from regression_guard.installer import (
    append_to_gitignore,
    install_hooks,
    uninstall_hooks,
)


def _resolve_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return Path(os.environ["CLAUDE_PROJECT_DIR"]).resolve()
    return find_project_root()


@click.group(
    context_settings={"help_option_names": ["-h", "--help"]},
    invoke_without_command=False,
)
@click.version_option(__version__, prog_name="regression-guard")
@click.option(
    "--project-root",
    "project_root",
    type=click.Path(file_okay=False),
    default=None,
    help="Project root directory. Defaults to $CLAUDE_PROJECT_DIR or auto-detect.",
)
@click.pass_context
def main(ctx: click.Context, project_root: str | None) -> None:
    """Regression Guard — stop your AI from silently undoing yesterday's bug fixes."""
    root = _resolve_root(project_root)
    ctx.ensure_object(dict)
    ctx.obj["project_root"] = root


# ---------- init ----------


@main.command()
@click.pass_context
def init(ctx: click.Context) -> None:
    """Set up Regression Guard in the current project."""
    root: Path = ctx.obj["project_root"]
    data_dir = root / DATA_DIR_NAME
    data_dir.mkdir(parents=True, exist_ok=True)

    db_path = data_dir / DB_FILENAME
    cfg_path = data_dir / CONFIG_FILENAME

    pre_existing = db_path.exists() and cfg_path.exists()

    init_db(db_path)
    write_default_config(cfg_path)

    gitignore_changed = append_to_gitignore(root)

    result = install_hooks(root / ".claude" / "settings.json")

    if pre_existing and not result.added and not gitignore_changed:
        click.echo(f"Regression Guard already initialized at {data_dir}. Nothing to do.")
        click.echo("Run `rg doctor` to verify.")
        return

    click.echo(f"✓ Created {data_dir.relative_to(root)}/")
    click.echo(f"  ├── {DB_FILENAME}")
    click.echo(f"  └── {CONFIG_FILENAME}")
    if gitignore_changed:
        click.echo("✓ Appended .regression-guard/ to .gitignore")
    if result.created:
        click.echo(f"✓ Wrote hooks to {result.settings_path.relative_to(root)}")
    elif result.added:
        click.echo(f"✓ Merged hooks into {result.settings_path.relative_to(root)}")
        if result.backed_up_to is not None:
            click.echo(f"  (backup saved to {result.backed_up_to.relative_to(root)})")
    else:
        click.echo(f"✓ Hooks already present in {result.settings_path.relative_to(root)}")

    click.echo("")
    click.echo("Run `rg doctor` to verify, then open Claude Code and try fixing a bug.")


# ---------- doctor ----------


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Verify the install: hooks present, DB writable, API key set."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)

    failures: list[str] = []
    warnings: list[str] = []

    # data dir
    if cfg.data_dir.is_dir():
        click.echo(f"✓ data dir: {cfg.data_dir}")
    else:
        click.echo(f"✗ data dir missing: {cfg.data_dir}")
        failures.append(f"Missing {cfg.data_dir}. Run `rg init`.")

    # db
    version = schema_version(cfg.db_path)
    if version is None:
        click.echo(f"✗ db not initialized: {cfg.db_path}")
        failures.append("DB not initialized. Run `rg init`.")
    else:
        click.echo(f"✓ db schema version {version}: {cfg.db_path}")

    # config
    if cfg.config_path.exists():
        click.echo(f"✓ config: {cfg.config_path} (mode = {cfg.mode})")
    else:
        click.echo(f"✗ config missing: {cfg.config_path}")
        failures.append("Config missing. Run `rg init`.")

    # hooks
    settings_path = cfg.claude_settings_path
    if not settings_path.exists():
        click.echo(f"✗ Claude settings not found at {settings_path}")
        failures.append("Run `rg install-hooks` (or `rg init`).")
    else:
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError as exc:
            click.echo(f"✗ Claude settings unparseable: {exc}")
            failures.append(f"Fix or remove {settings_path}.")
            settings = {}
        hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
        needed = {"UserPromptSubmit", "PreToolUse", "PostToolUse"}
        installed_events = {ev for ev in needed if ev in hooks}
        missing = needed - installed_events
        if missing:
            click.echo(f"✗ missing hook events: {sorted(missing)}")
            failures.append("Run `rg install-hooks`.")
        else:
            click.echo(f"✓ hooks registered: {sorted(installed_events)}")

    # API key (non-fatal)
    if os.environ.get("ANTHROPIC_API_KEY"):
        click.echo("✓ ANTHROPIC_API_KEY is set")
    else:
        click.echo("! ANTHROPIC_API_KEY not set — heuristic-only mode")
        warnings.append(
            "Set ANTHROPIC_API_KEY for richer fix summaries (Haiku-based classification)."
        )

    if failures:
        click.echo("")
        for f in failures:
            click.echo(f"  → {f}", err=True)
        ctx.exit(1)
    if warnings:
        click.echo("")
        for w in warnings:
            click.echo(f"  → {w}")


# ---------- hooks management ----------


@main.command("install-hooks")
@click.pass_context
def install_hooks_cmd(ctx: click.Context) -> None:
    """Idempotently merge Regression Guard hooks into .claude/settings.json."""
    root: Path = ctx.obj["project_root"]
    result = install_hooks(root / ".claude" / "settings.json")
    if result.created:
        click.echo(f"Created {result.settings_path}.")
    if result.added:
        click.echo(f"Added: {', '.join(result.added)}")
    if result.already_present and not result.added:
        click.echo("All Regression Guard hooks already installed.")
    if result.backed_up_to:
        click.echo(f"Backup written to {result.backed_up_to}.")


@main.command("uninstall-hooks")
@click.pass_context
def uninstall_hooks_cmd(ctx: click.Context) -> None:
    """Remove only Regression Guard's entries from .claude/settings.json."""
    root: Path = ctx.obj["project_root"]
    removed, backup = uninstall_hooks(root / ".claude" / "settings.json")
    if removed:
        click.echo(f"Removed {removed} Regression Guard hook entr{'y' if removed == 1 else 'ies'}.")
        if backup:
            click.echo(f"Backup written to {backup}.")
    else:
        click.echo("No Regression Guard hooks found to remove.")


# ---------- list / show / forget / log ----------


@main.command("list")
@click.option(
    "--file", "file_path", default=None, help="Filter by file path (relative to project root)."
)
@click.option("--symbol", default=None, help="Filter by symbol name.")
@click.option("--limit", default=50, show_default=True, help="Max number of rows to show.")
@click.option("--all", "show_all", is_flag=True, help="Include superseded and forgotten decisions.")
@click.pass_context
def list_cmd(
    ctx: click.Context,
    file_path: str | None,
    symbol: str | None,
    limit: int,
    show_all: bool,
) -> None:
    """List captured decisions."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)
    if not cfg.db_path.exists():
        click.echo("No decisions yet. Run `rg init` and then trigger a fix in Claude Code.")
        return
    rows = list_decisions(
        cfg.db_path,
        project_root=str(cfg.project_root),
        file_path=file_path,
        symbol=symbol,
        limit=limit,
        include_inactive=show_all,
    )
    if not rows:
        click.echo("No decisions match.")
        return
    for d in rows:
        flag = ""
        if d.forgotten_at:
            flag = " [forgotten]"
        elif d.superseded_by:
            flag = f" [superseded by #{d.superseded_by}]"
        click.echo(
            f"#{d.id}  {d.file_path}::{d.symbol_name}  "
            f"({d.symbol_kind}, conf={d.confidence:.2f}){flag}"
        )
        click.echo(f"    fixed: {d.what_fixed_it}")
        if d.what_was_wrong:
            click.echo(f"    was:   {d.what_was_wrong}")
        click.echo(f"    when:  {d.created_at}  session={d.session_id[:8]}")
        click.echo("")


@main.command("show")
@click.argument("decision_id", type=int)
@click.pass_context
def show_cmd(ctx: click.Context, decision_id: int) -> None:
    """Show a single decision in detail."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)
    d = get_decision(cfg.db_path, decision_id)
    if d is None:
        click.echo(f"No decision with id {decision_id}.", err=True)
        ctx.exit(1)
        return
    click.echo(
        json.dumps(
            {
                "id": d.id,
                "created_at": d.created_at,
                "file_path": d.file_path,
                "symbol_name": d.symbol_name,
                "symbol_kind": d.symbol_kind,
                "symbol_signature": d.symbol_signature,
                "what_was_wrong": d.what_was_wrong,
                "what_fixed_it": d.what_fixed_it,
                "rationale": d.rationale,
                "user_excerpt": d.user_excerpt,
                "session_id": d.session_id,
                "confidence": d.confidence,
                "pre_edit_hash": d.pre_edit_hash,
                "post_edit_hash": d.post_edit_hash,
                "superseded_by": d.superseded_by,
                "forgotten_at": d.forgotten_at,
            },
            indent=2,
        )
    )


@main.command("forget")
@click.argument("decision_id", type=int)
@click.pass_context
def forget_cmd(ctx: click.Context, decision_id: int) -> None:
    """Soft-delete a decision."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)
    ok = forget_decision(cfg.db_path, decision_id)
    if ok:
        click.echo(f"Forgot decision #{decision_id}.")
    else:
        click.echo(f"No active decision with id {decision_id}.", err=True)
        ctx.exit(1)


@main.command("log")
@click.option("--session", "session_id", default=None, help="Filter by session id.")
@click.option("--limit", default=50, show_default=True)
@click.option("--raw", is_flag=True, help="Tail the JSONL hook log instead of structured events.")
@click.pass_context
def log_cmd(
    ctx: click.Context,
    session_id: str | None,
    limit: int,
    raw: bool,
) -> None:
    """Show recent events (or the raw hook log)."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)
    if raw:
        log_path = cfg.data_dir / HOOK_LOG_FILENAME
        if not log_path.exists():
            click.echo("No hook log yet.")
            return
        click.echo(log_path.read_text(encoding="utf-8"))
        return
    if not cfg.db_path.exists():
        click.echo("No events yet.")
        return
    events = list_events(cfg.db_path, session_id=session_id, limit=limit)
    if not events:
        click.echo("No events.")
        return
    for e in events:
        click.echo(
            f"{e.created_at}  {e.event_type:<14}  session={e.session_id[:8]}  "
            f"{json.dumps(e.payload, default=str)[:160]}"
        )


@main.command("mode")
@click.argument("new_mode", required=False, type=click.Choice(["warn", "strict"]))
@click.pass_context
def mode_cmd(ctx: click.Context, new_mode: str | None) -> None:
    """Show or set the guard mode."""
    root: Path = ctx.obj["project_root"]
    cfg = load_config(root)
    if new_mode is None:
        click.echo(cfg.mode)
        return
    if not cfg.config_path.exists():
        write_default_config(cfg.config_path)
    set_mode(cfg.config_path, new_mode)
    click.echo(f"Mode set to {new_mode}.")


@main.command("mcp")
@click.pass_context
def mcp_cmd(ctx: click.Context) -> None:
    """Run the MCP server on stdio. (Implemented in Phase 5.)"""
    try:
        from regression_guard.mcp_server import serve  # noqa: WPS433
    except ImportError:
        click.echo(
            "MCP server is not available in this build. Reinstall regression-guard.",
            err=True,
        )
        ctx.exit(1)
        return
    root: Path = ctx.obj["project_root"]
    serve(root)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(standalone_mode=True))
