"""Stdio MCP server for Regression Guard.

Exposes three read-only tools so any MCP-capable agent can query the same
decision store the CLI shows:

  - recall_decisions(file_path, symbol?) → active decisions for that scope
  - search_decisions(query, limit?)      → FTS5 search across decision text
  - list_recent_decisions(limit?)        → most recent active decisions

Writes happen via the hooks and CLI; the MCP surface is intentionally
read-only.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from regression_guard.config import load_config
from regression_guard.db import (
    list_decisions,
    search_decisions,
)
from regression_guard.models import Decision


def _decision_to_dict(d: Decision) -> dict[str, Any]:
    return {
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
        "confidence": d.confidence,
        "session_id": d.session_id,
    }


def _resolve_project_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env).resolve()
    return Path.cwd().resolve()


def recall(
    project_root: Path, file_path: str, symbol: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """Public helper used by both the MCP tool and tests."""
    cfg = load_config(project_root)
    rows = list_decisions(
        cfg.db_path,
        project_root=str(cfg.project_root),
        file_path=file_path,
        symbol=symbol,
        limit=limit,
    )
    return [_decision_to_dict(d) for d in rows]


def search(project_root: Path, query: str, limit: int = 10) -> list[dict[str, Any]]:
    cfg = load_config(project_root)
    rows = search_decisions(cfg.db_path, query, limit=limit)
    return [_decision_to_dict(d) for d in rows]


def recent(project_root: Path, limit: int = 20) -> list[dict[str, Any]]:
    cfg = load_config(project_root)
    rows = list_decisions(
        cfg.db_path,
        project_root=str(cfg.project_root),
        limit=limit,
    )
    return [_decision_to_dict(d) for d in rows]


def _build_server(project_root: Path) -> Any:
    """Construct the MCP Server with all tools wired up."""
    from mcp.server import Server
    from mcp.types import TextContent, Tool

    server: Any = Server("regression-guard")

    @server.list_tools()
    async def _list_tools() -> list[Tool]:
        return [
            Tool(
                name="recall_decisions",
                description=(
                    "Return active Regression Guard decisions captured for a given file "
                    "(and optionally a specific symbol). Use this to check whether the "
                    "code you're about to edit has a captured fix you should preserve."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "Path to the file, relative to the project root.",
                        },
                        "symbol": {
                            "type": "string",
                            "description": "Optional qualified symbol name (e.g. 'AuthService.login').",
                        },
                    },
                    "required": ["file_path"],
                },
            ),
            Tool(
                name="search_decisions",
                description=(
                    "Full-text search across captured fix summaries and rationales. "
                    "Use natural-language queries like 'off by one' or 'null check'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "default": 10},
                    },
                    "required": ["query"],
                },
            ),
            Tool(
                name="list_recent_decisions",
                description="List the most recent active Regression Guard decisions.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 20},
                    },
                },
            ),
        ]

    @server.call_tool()
    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        args = arguments or {}
        if name == "recall_decisions":
            data = recall(
                project_root,
                file_path=str(args.get("file_path", "")),
                symbol=args.get("symbol"),
            )
        elif name == "search_decisions":
            data = search(
                project_root,
                query=str(args.get("query", "")),
                limit=int(args.get("limit", 10)),
            )
        elif name == "list_recent_decisions":
            data = recent(project_root, limit=int(args.get("limit", 20)))
        else:
            raise ValueError(f"Unknown tool: {name}")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    return server


def serve(project_root: Path | None = None) -> None:
    """Run the stdio MCP server. Blocks until the client disconnects."""
    root = _resolve_project_root(project_root)

    async def _main() -> None:
        from mcp.server.stdio import stdio_server

        server = _build_server(root)
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )

    asyncio.run(_main())
