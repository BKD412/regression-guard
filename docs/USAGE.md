# Usage — worked examples

End-to-end walkthroughs you can copy-paste. Every command output below is real (captured from the spec §15 sign-off run).

## 1. Install and verify

From the root of a git repo:

```sh
uvx regression-guard init
```

You should see:

```
✓ Created .regression-guard/
  ├── store.db
  └── config.toml
✓ Appended .regression-guard/ to .gitignore
✓ Wrote hooks to .claude/settings.json

Run `rg doctor` to verify, then open Claude Code and try fixing a bug.
```

Verify:

```sh
rg doctor
```

Expected output:

```
✓ data dir: /path/to/your/project/.regression-guard
✓ db schema version 2: /path/to/your/project/.regression-guard/store.db
✓ config: /path/to/your/project/.regression-guard/config.toml (mode = warn)
✓ hooks registered: ['PostToolUse', 'PreToolUse', 'UserPromptSubmit']
✓ ANTHROPIC_API_KEY is set
```

If `ANTHROPIC_API_KEY` is unset you'll see a non-fatal warning; the heuristic-only fallback still captures.

`rg init` is idempotent — re-running is a no-op.

## 2. Capture flow

Drop this into `app.py`:

```python
def sum_first_n(n):
    total = 0
    for i in range(n + 1):     # off-by-one
        total += i
    return total
```

In Claude Code, say: **"There is an off-by-one bug in `sum_first_n`; please fix it."**

Claude will edit the file. Behind the scenes:

1. `UserPromptSubmit` records the prompt against the session id.
2. `PostToolUse` fires for the Edit, sees the bug-shaped word "bug" in the prompt, sees the diff is narrow (one symbol, one meaningful change), classifies it as a fix, and inserts a `Decision`.

Check it landed:

```sh
rg list
```

```
#1  app.py::sum_first_n  (function, conf=0.92)
    fixed: Switched to range(n) so the loop sums exactly n values.
    was:   Used range(n + 1), summing one extra value.
    when:  2026-05-20T08:57:21Z  session=sess-1
```

(With `ANTHROPIC_API_KEY` unset the `fixed`/`was` text is a generic fallback at `conf=0.60`. The capture still happens.)

See the full JSON:

```sh
rg show 1
```

See the underlying event sequence:

```sh
rg log --limit 10
```

```
2026-05-20T08:57:21Z  fix_captured    session=sess-1  {"decision_id": 1, ...}
2026-05-20T08:57:21Z  edit_applied    session=sess-1  {"file_path": "app.py", ...}
2026-05-20T08:57:20Z  prompt_seen     session=sess-1  {"length": 57}
```

## 3. Warn mode — the default

Start a fresh Claude Code session and ask: **"Refactor `sum_first_n` for clarity."** Suppose Claude proposes restoring the bug:

```diff
-    for i in range(n):
+    for i in range(n + 1):
```

Before that edit is applied, `PreToolUse` injects this into Claude's context as `additionalContext`:

```
⚠️ Regression Guard: this edit touches symbols with captured fixes.

#### app.py::sum_first_n (decision #1)
- What was wrong: Used range(n + 1), summing one extra value.
- What fixed it: Switched to range(n) so the loop sums exactly n values.
- Why this code is shaped this way: sum_first_n must sum the first n integers (0..n-1).
- Originally reported by user: "There is an off-by-one bug in sum_first_n; please fix it."
- Captured: 2026-05-20T08:57:21Z

Before applying this edit, confirm you're not undoing the captured fix. If
the user explicitly wants to remove or change the fix, proceed and explain why.
```

Claude sees it, reconsiders, and explains why the original loop bound is correct. Warn mode never denies.

## 4. Strict mode — block regressions outright

Switch:

```sh
rg mode strict
```

```
Mode set to strict.
```

Now re-propose the same restore-the-bug edit. The hook returns:

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Regression Guard (strict mode): the proposed edit to app.py::sum_first_n looks like it would undo the captured fix in decision #1 (sim_to_post=0.94, sim_to_pre=1.00).\n  Originally fixed: Switched to range(n) so the loop sums exactly n values.\n  Why: sum_first_n must sum the first n integers (0..n-1).\nIf you intend to remove this fix, ask the user to confirm or run `rg forget 1` first."
  }
}
```

Claude Code surfaces the deny reason to the model; it stops and explains the conflict rather than running the edit. Switch back any time:

```sh
rg mode warn
```

The strict-mode similarity check is a v0 heuristic — see [ARCHITECTURE.md](ARCHITECTURE.md#why-warn-mode-is-the-default) for its limits.

## 5. Forget and supersede

If a captured decision is wrong or obsolete:

```sh
rg forget 1
```

That soft-deletes it. The row stays in SQLite (audit trail intact, `forgotten_at` set), but it stops triggering the guard.

If Claude later applies a *new* fix to the same symbol — the post-tool hook inserts a fresh decision and marks the older one with `superseded_by = <new_id>`. Only the latest active decision fires the guard.

See the full chain including superseded rows:

```sh
rg list --all
```

## 6. Use captured decisions from other agents (MCP)

> **What works in Cursor (and other non-Claude-Code agents) today:**
> The MCP surface here is **read-only**. Cursor can *query* captured decisions via the three tools below, but it does NOT auto-capture fixes and it does NOT pre-block regression-shaped edits — those features depend on PreToolUse/PostToolUse hooks, which only Claude Code exposes today. If you want auto-capture and the guard, run Claude Code against the project; the decisions land in the shared `.regression-guard/store.db` and Cursor sees them via MCP. See [QUICKSTART.md → Cursor](QUICKSTART.md#cursor--read-only-memory-only) for the honest end-to-end recipe.

The MCP server exposes the same store as a read-only surface. Drop this into any MCP-capable agent's config (Cursor, Windsurf, Claude Desktop, etc.):

```jsonc
{
  "mcpServers": {
    "regression-guard": {
      "command": "rg",
      "args": ["mcp"]
    }
  }
}
```

Tools available:

| Tool | Arguments | What it returns |
|---|---|---|
| `recall_decisions` | `file_path` (required), `symbol` (optional) | Active decisions matching the scope |
| `search_decisions` | `query`, `limit` (default 10) | FTS5 full-text search across summaries and rationales |
| `list_recent_decisions` | `limit` (default 20) | Most recent active decisions |

Each tool returns JSON. From within an MCP-aware agent you can ask things like "before editing `AuthService.login`, recall any captured fixes for it" and the agent will call `recall_decisions(file_path="src/auth.py", symbol="AuthService.login")` automatically.

## 7. Common diagnostics

| Symptom | First place to look |
|---|---|
| Edit happened but no decision appeared | `rg log` — was `heuristic_skipped` logged with the reason? Was `fix_rejected_low_confidence` fired? |
| Hook seems to do nothing | `cat .regression-guard/hook.log` — uncaught exceptions land there as `hook_error` (the hook never crashes Claude Code) |
| Strict mode denies a legit refactor | `rg mode warn` to relax, or `rg forget <id>` if the captured decision is genuinely stale |
| Want to start fresh | `rm -rf .regression-guard && rg init` |
| Want to disable temporarily | `rg uninstall-hooks` — removes only Regression Guard's entries from `.claude/settings.json`. Re-enable with `rg install-hooks` |

For the full set of CLI commands run `rg --help`. For the configuration knobs see [CONFIGURATION.md](CONFIGURATION.md). For the internal data flow see [ARCHITECTURE.md](ARCHITECTURE.md). For the exact hook contracts (input JSON, output JSON, events) see [HOOKS.md](HOOKS.md).
