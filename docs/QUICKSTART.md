# Quickstart — start using Regression Guard tomorrow

You opened your IDE. What do you actually do? This is the recipe for both Claude Code and Cursor.

> TL;DR — **Claude Code gets full integration** (auto-capture + the guard). **Cursor gets a read-only memory MCP** (no capture, no blocking). Run both against the same project and the SQLite store is shared.

## Claude Code — full integration

```sh
# 1. Make sure your project is a git repo. Regression Guard walks up from CWD
#    looking for a .git folder to anchor the project root.
cd /path/to/your/project
git init -q                            # skip if already a repo

# 2. Install and initialize.
uvx regression-guard init

# 3. (Optional but recommended) Set your Anthropic key for LLM-quality summaries.
#    Without it, the heuristic fallback still captures — summaries are just generic.
export ANTHROPIC_API_KEY=sk-...

# 4. Verify.
rg doctor
```

Expected `rg doctor` output:

```
✓ data dir: /path/to/your/project/.regression-guard
✓ db schema version 2: /path/to/your/project/.regression-guard/store.db
✓ config: /path/to/your/project/.regression-guard/config.toml (mode = warn)
✓ hooks registered: ['PostToolUse', 'PreToolUse', 'UserPromptSubmit']
✓ ANTHROPIC_API_KEY is set
```

That's the entire setup. Now just **open Claude Code in this project and use it normally** — nothing else to configure inside Claude Code itself, the hooks are already in `.claude/settings.json`.

### What happens automatically from here

| When you... | Regression Guard... |
|---|---|
| Ask Claude to fix a bug | Auto-captures the fix as a `Decision` anchored to the changed symbol (see [USAGE.md → Capture flow](USAGE.md#2-capture-flow)) |
| Start a new Claude Code session and ask about that same symbol | Injects the captured rationale into Claude's context *before* it edits (warn mode, the default) |
| Switch to `rg mode strict` | Additionally denies edits that look like regressions, with a citing reason |
| Run `rg list` | Shows everything captured |
| Run `rg log` | Shows the full event chain (prompt_seen → edit_applied → fix_captured → edit_proposed → guard_warned/guard_blocked) |

### Day-1 commands cheat sheet

```sh
rg list                    # what's been captured
rg show <id>               # full JSON for a single decision
rg log --limit 20          # recent events
rg log --raw               # tail the JSONL hook log (debug-only entries)
rg mode strict             # switch to blocking mode
rg mode warn               # back to context-injection mode
rg forget <id>             # soft-delete a stale decision
rg uninstall-hooks         # disable temporarily (re-enable with rg install-hooks)
```

`rg init` is idempotent. If you ran it before, re-running is a no-op.

## Cursor — read-only memory only

**What Cursor gets today, honestly:**

- ✅ It can **query** the captured decisions via the MCP server (`recall_decisions`, `search_decisions`, `list_recent_decisions`).
- ❌ It does **not auto-capture** fixes when you fix bugs in Cursor.
- ❌ It does **not block** regression-shaped edits before they land.

The reason is that Cursor doesn't expose pre-edit / post-edit hooks the way Claude Code does. Regression Guard's two killer features — auto-capture and the pre-edit guard — depend on those hooks, so they're Claude-Code-only for v0. The "guard" is on the roadmap for whenever (if) Cursor exposes equivalent hooks.

### Setup steps in Cursor

```sh
# 1. Same as for Claude Code — install + initialize against the project.
#    This creates the SQLite store. The .claude/settings.json hooks rg init writes
#    are dormant when only Cursor is open; ignore them.
cd /path/to/your/project
uvx regression-guard init
```

Add this to Cursor's MCP config (Cursor Settings → MCP → Add server):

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

Restart Cursor. The three tools should now be available to the agent:

| Tool | Arguments | Use it to... |
|---|---|---|
| `recall_decisions` | `file_path` (required), `symbol` (optional) | Look up captured fixes before editing a specific file/symbol |
| `search_decisions` | `query` (required), `limit` (default 10) | Full-text search the rationales (e.g. `"off by one"`, `"null check"`) |
| `list_recent_decisions` | `limit` (default 20) | Browse the most recent captures across the project |

Concretely, you can instruct Cursor's agent: *"Before editing `AuthService.login`, call `recall_decisions(file_path='src/auth.py', symbol='AuthService.login')` and respect whatever it returns."* The agent will see captured decisions and reason about them — but it has to choose to consult them. It's an opt-in read, not a guard.

### How to get decisions into Cursor's view

Since Cursor can't auto-capture, you need decisions to be in the store from another source. Three options:

1. **Run Claude Code against the same project for the actual fix sessions.** This is the recommended workflow — see "Both agents in one project" below.
2. **Author decisions manually** by inserting rows into `.regression-guard/store.db` (SQLite). The schema is documented in [ARCHITECTURE.md](ARCHITECTURE.md#sqlite-schema). Not pretty, but possible.
3. **Wait for v0.3** when Cursor support is targeted.

## Both agents in one project (recommended)

This is the most useful real-world setup:

- Use **Claude Code** for the actual bug-fix sessions — auto-capture and the guard do their job.
- Use **Cursor** for everything else (refactors, new features, exploration) — its agent can consult the same decision store via MCP.

Why this works: the SQLite store is just a file at `.regression-guard/store.db` in the project directory. Both tools see the same rows. The `.regression-guard/` line that `rg init` adds to `.gitignore` keeps the store local — so each developer has their own private decision log, which is the right default for v0. (Team sync is v0.4 roadmap.)

You only need to run `rg init` once per project. After that:

- Claude Code automatically picks up the hooks.
- Cursor uses the MCP server config you added.
- Either agent will see the same captures via the same `.regression-guard/store.db`.

## Common day-1 questions

**Do I need an Anthropic API key?**
No. Without one, the heuristic fallback captures fixes at `confidence=0.6` with generic summaries. With one, the Haiku classifier produces real summaries (`what_was_wrong`, `what_fixed_it`, `rationale`). Cost is small — Haiku, a few hundred tokens per fix.

**Do I commit `.regression-guard/` to git?**
No. `rg init` adds it to `.gitignore`. Decisions are local per-developer in v0.

**What if I'm already in a project with `.claude/settings.json` that has other hooks?**
`rg init` merges, doesn't overwrite. Existing hooks are preserved. A backup is written to `.claude/settings.json.bak` on any change. `rg uninstall-hooks` removes only the Regression Guard entries (identified by a `"_source": "regression-guard"` marker).

**`rg` clashes with ripgrep on my PATH.**
That's a known collision. Use the full `regression-guard` name when both are installed, or alias it. The console script is registered both ways.

**The hook never seems to fire / nothing is being captured.**
First check: `rg doctor`. Then: `rg log --raw` — uncaught exceptions land there as `hook_error` lines (the hook never crashes Claude Code, by design). Also see [HOOKS.md → Debugging workflows](HOOKS.md#debugging-workflows).

## Related docs

- [USAGE.md](USAGE.md) — full worked examples for every CLI command.
- [ARCHITECTURE.md](ARCHITECTURE.md) — how the capture and guard paths actually work internally.
- [HOOKS.md](HOOKS.md) — exact JSON contracts for each hook + the event taxonomy.
- [CONFIGURATION.md](CONFIGURATION.md) — every config knob, environment variable, and `.claude/settings.json` entry.
