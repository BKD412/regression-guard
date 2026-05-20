# Architecture

Internal design reference for Regression Guard. Read [USAGE.md](USAGE.md) first if you just want to use the tool.

## Data flow at a glance

```
                          ┌─────────────────────────┐
                          │  Claude Code session    │
                          └─────────────────────────┘
                              │           │
            UserPromptSubmit  │           │  PreToolUse              PostToolUse
                              ▼           ▼  (before edit lands)     (after edit lands)
                       ┌──────────┐  ┌──────────┐                ┌──────────┐
                       │ rg-hook  │  │ rg-hook  │                │ rg-hook  │
                       │ prompt   │  │   pre    │                │   post   │
                       └──────────┘  └──────────┘                └──────────┘
                              │           │                            │
                              │           │                            │
                              ▼           ▼                            ▼
                       ┌───────────────────────────────────────────────────┐
                       │  .regression-guard/store.db  (SQLite + FTS5)      │
                       │  decisions · sessions · events                    │
                       └───────────────────────────────────────────────────┘
                                            ▲
                                            │ read-only
                                            │
                       ┌───────────────────────────────────────────────────┐
                       │  rg mcp  (stdio MCP server)                       │
                       │  recall_decisions · search_decisions · list_recent│
                       └───────────────────────────────────────────────────┘
                                            ▲
                                            │
                          ┌─────────────────────────┐
                          │  Other MCP-capable      │
                          │  agents (Cursor, etc.)  │
                          └─────────────────────────┘
```

Three hooks read from / write to one SQLite store. The MCP server is a read-only window onto the same store.

## The two paths

### Capture path — `UserPromptSubmit` → `PostToolUse`

The user reports a bug, Claude edits a file, Regression Guard captures the fix and anchors it to the changed symbol.

1. **`UserPromptSubmit`** ([user_prompt.py](../src/regression_guard/hooks/user_prompt.py)) records the user's message into `sessions.last_prompt` keyed by `session_id`. Logs a `prompt_seen` event.

2. **`PostToolUse`** ([post_tool_use.py](../src/regression_guard/hooks/post_tool_use.py)) fires after Claude's Edit/MultiEdit/Write lands on disk. It:
   - reads the file (which now reflects the edit),
   - *inverts* the edit operations to reconstruct the pre-edit text — see [`file_change_from_tool_input`](../src/regression_guard/diff/analyzer.py:50) with `direction="post"`,
   - runs tree-sitter on both versions to identify which symbol(s) actually changed — see [`analyze_change`](../src/regression_guard/diff/analyzer.py:114),
   - runs the deterministic heuristic gate ([heuristic.py](../src/regression_guard/detect/heuristic.py)),
   - if the gate fires, calls Anthropic Haiku to classify and summarize ([llm.py](../src/regression_guard/detect/llm.py)). On API error, timeout, or missing key, falls back to a heuristic summary at `confidence=0.6`,
   - if `is_fix && confidence ≥ min_confidence` (default 0.6), inserts one `Decision` row per changed symbol,
   - marks any prior active decisions for the same symbol as `superseded_by` the new row.

### Guard path — `PreToolUse`

Before Claude's next edit lands, intercept it.

**`PreToolUse`** ([pre_tool_use.py](../src/regression_guard/hooks/pre_tool_use.py)) reads the file currently on disk (which has NOT yet been edited), simulates the proposed edit forward to determine which symbols *would* change, and looks up active decisions for those symbols:

- **warn mode** (default): emit `hookSpecificOutput.additionalContext` with a Markdown-ish summary of the captured decisions. Claude sees it before running the edit. Never denies.
- **strict mode**: additionally compute Jaccard similarity between the proposed symbol body and the stored pre/post-fix bodies. If the proposed body is closer to the pre-fix (buggy) shape than to the post-fix (correct) shape, return `permissionDecision: "deny"` with a citing reason — see [`looks_like_regression`](../src/regression_guard/guard/similarity.py:24).

The pre-tool hook is on the hot path of every edit, so it never calls the LLM and never reads more than the file currently being edited.

## Source tree

```
src/regression_guard/
├── __init__.py          Package version + module marker.
├── __main__.py          `python -m regression_guard` entry point.
├── cli.py               Click app: init, doctor, list, show, forget, log, mode, mcp, install/uninstall-hooks.
├── config.py            Project-root detection, config.toml load, default config, set_mode().
├── db.py                SQLite schema (v2), migrations, CRUD helpers, FTS5 search wrapper.
├── models.py            Dataclasses: Symbol, EditTouch, FixSignal, Decision, Event.
├── installer.py         Idempotent merge into .claude/settings.json with backup + clean uninstall.
├── mcp_server.py        Stdio MCP server exposing recall/search/recent over the same DB.
├── symbols/
│   ├── base.py          Symbol type + SymbolExtractor protocol.
│   ├── python_ext.py    tree-sitter-python extractor (functions, methods, classes, decorators).
│   └── js_ext.py        tree-sitter-javascript/typescript/tsx extractor (functions, arrows, classes, interfaces, type aliases).
├── diff/
│   └── analyzer.py      Map Edit/MultiEdit/Write tool_input to (symbol, pre_body, post_body); strip containing-class touches.
├── detect/
│   ├── heuristic.py     Bug-keyword regex + narrowness check.
│   └── llm.py           Haiku classifier with structured-output JSON parsing + heuristic fallback.
├── guard/
│   └── similarity.py    Token Jaccard + relative-gap regression check.
└── hooks/
    ├── __init__.py      `rg-hook` dispatcher (prompt/pre/post). Falls back to no-op safely.
    ├── _runtime.py      safe_run() — wraps every hook in try/except, logs to hook.log, exits 0.
    ├── user_prompt.py   UserPromptSubmit handler.
    ├── pre_tool_use.py  Guard.
    └── post_tool_use.py Capture pipeline.
```

## SQLite schema

```
schema_version
  version INTEGER          (currently 2)

sessions
  id            TEXT PK    (Claude Code session_id, trusted from hook payload)
  project_root  TEXT
  started_at    TEXT
  last_seen_at  TEXT
  last_prompt   TEXT       (most recent UserPromptSubmit, fed to PostToolUse)

decisions
  id                INTEGER PK
  created_at, project_root, file_path, symbol_name, symbol_kind, symbol_signature
  pre_edit_hash, post_edit_hash       (sha256 of bodies — used for the UNIQUE constraint)
  pre_edit_body, post_edit_body       (the actual body text — needed for strict-mode Jaccard)
  what_was_wrong, what_fixed_it, rationale, user_excerpt
  session_id, confidence
  superseded_by INTEGER REFERENCES decisions(id)    (replaced by a newer fix to the same symbol)
  forgotten_at TEXT                                 (soft-delete tombstone, via `rg forget`)
  UNIQUE(project_root, file_path, symbol_name, post_edit_hash)

decisions_fts (FTS5 virtual table)
  what_was_wrong, what_fixed_it, rationale, user_excerpt
  content='decisions', content_rowid='id'
  Kept in sync by AFTER INSERT/UPDATE/DELETE triggers.

events
  id INTEGER PK
  created_at, session_id, event_type    (prompt_seen, edit_applied, fix_captured, edit_proposed, guard_warned, guard_blocked)
  payload_json TEXT
```

### What `superseded_by` and `forgotten_at` mean operationally

A decision is **active** when both `superseded_by IS NULL` and `forgotten_at IS NULL`. Only active decisions trigger the guard and show in `rg list` (without `--all`).

- **Supersession** happens automatically: when a new `Decision` is inserted for the same `(project_root, file_path, symbol_name)`, any earlier active rows for that symbol get `superseded_by = <new_id>`. This is how "Claude fixed the same function again, here's a more recent rationale" gets represented without losing history.
- **Soft delete** happens via `rg forget <id>`: sets `forgotten_at` to the current UTC time. The row stays for audit but stops firing the guard. Idempotent — re-running on an already-forgotten row is a no-op.

We never `DELETE` rows. The full chain is queryable via `rg list --all`.

## Symbol extraction

Both extractors ([python_ext.py](../src/regression_guard/symbols/python_ext.py), [js_ext.py](../src/regression_guard/symbols/js_ext.py)) walk the tree-sitter AST and yield `Symbol(name, kind, file_path, start_byte, end_byte, start_line, end_line, signature)` for:

- Top-level functions (Python `def`, JS `function`, JS arrow functions assigned to `const`/`let`, exported variants)
- Methods (qualified as `ClassName.methodName`)
- Classes (Python `class`, JS `class`, treated alike)
- TypeScript interfaces and type aliases (kind=`class` for now — they're class-like for regression-guard purposes)

Qualified names are how supersession and FTS lookups work; `AuthService.login` is a different symbol than a top-level `login()`.

When the user edits a method, the *class body* also changes (because the method is inside it). To avoid spurious double-warnings, [`_drop_containing`](../src/regression_guard/diff/analyzer.py:174) drops a touch if another touch's symbol name is strictly nested (`Klass.method` inside `Klass`). The innermost changed symbol wins.

Unsupported file extensions fall through to a single module-level touch with `kind="module"` — captures don't anchor to a symbol in that case.

## Why we store both hash and body

The schema has both `post_edit_hash` (the sha256) and `post_edit_body` (the text). Reasons:

- The **hash** powers `UNIQUE(project_root, file_path, symbol_name, post_edit_hash)`, which makes `INSERT OR IGNORE` deduplicate captures cheaply (no full-text comparison).
- The **body text** is needed for strict-mode Jaccard, for FTS5 search, and for the rendered guard context. Storing it is cheap — symbol bodies are typically < 1 KB.

Same for `pre_edit_hash` / `pre_edit_body`.

## Why warn mode is the default

The strict-mode regression check ([similarity.py](../src/regression_guard/guard/similarity.py)) is a v0 token-Jaccard heuristic — explicitly called out in the spec as a v0 hack. Two signals can deny:

1. **Absolute**: similarity to post-fix < `deny_below_post` (default 0.5) AND similarity to pre-fix > `allow_above_pre` (default 0.5).
2. **Comparative**: similarity to pre-fix > similarity to post-fix by more than 0.05 — catches small edits like `range(n) → range(n + 1)` where most tokens overlap so both absolute similarities are high.

This will have false positives on aggressive refactors that legitimately change a function's shape while keeping its contract. That's why **warn mode is the default** — it's forgiving and explanatory. Use strict mode in well-trodden code where you really don't want regressions. The refinement story (semantic embeddings, AST-shape comparison) lives in v0.2+.

## Other design choices worth knowing

- **Hooks never crash Claude Code.** Every hook entry point goes through [`safe_run`](../src/regression_guard/hooks/_runtime.py) which catches everything and writes the traceback to `.regression-guard/hook.log` as a JSONL line. The hook always exits 0.
- **Default heuristic-only path captures at confidence 0.6.** With no `ANTHROPIC_API_KEY` set, fixes still land — the summaries are just generic. This was a deliberate choice so the tool degrades gracefully (per spec §13).
- **`session_id` is trusted from the hook payload.** Claude Code passes it on every event; we never synthesize one.
- **Project root resolution** prefers `CLAUDE_PROJECT_DIR` (set by Claude Code), then `cwd`/`project_dir`/`workspace` in the hook payload, then walks up from CWD looking for `.git` or `.regression-guard/`.
- **No telemetry.** The only network call is to the Anthropic API for fix classification, and only when `ANTHROPIC_API_KEY` is set.

## Where to read further

- [HOOKS.md](HOOKS.md) — exact JSON contracts for each hook + the full event taxonomy.
- [CONFIGURATION.md](CONFIGURATION.md) — every config knob.
- [USAGE.md](USAGE.md) — worked examples.
