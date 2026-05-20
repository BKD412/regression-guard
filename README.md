<div align="center">

<img src="docs/images/hero.svg" alt="Regression Guard — stop your AI from silently undoing yesterday's bug fixes" width="100%"/>

# Regression Guard

### Stop your AI from silently undoing yesterday's bug fixes.

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-72%20passing-brightgreen.svg)](#tests)
[![Claude Code](https://img.shields.io/badge/Claude%20Code-supported-8B5CF6.svg)](https://docs.claude.com/en/docs/claude-code)
[![MCP](https://img.shields.io/badge/MCP-stdio%20server-3B82F6.svg)](https://modelcontextprotocol.io/)
[![Status](https://img.shields.io/badge/status-alpha-orange.svg)](#roadmap)

**[Quickstart](docs/QUICKSTART.md)** • **[How it works](docs/ARCHITECTURE.md)** • **[Docs](#-documentation)** • **[FAQ](#-faq)**

</div>

---

## The problem

AI coding agents **forget**. Across a long session their context window compresses and earlier fixes drop out. So three weeks from now your agent will cheerfully rewrite a function and **silently undo a bug fix you landed yesterday**.

Memory MCPs help with *recall* — the agent can search a note store if it remembers to. But the agent doesn't always remember. By the time it's typed the regression, it's too late.

## The fix

**Regression Guard intercepts the edit before it lands.** Every fix you make in Claude Code is automatically captured and anchored to the specific function/class/method that changed. The next time *any* Claude session tries to touch that symbol, the captured rationale is injected into Claude's context **before** the edit runs — or, in strict mode, the edit is denied outright.

```diff
- Memory MCPs: optional read. Agent has to ask.
+ Regression Guard: mandatory inject. Agent can't miss it.
```

## See it in 30 seconds

**Week 1.** You and Claude fix an off-by-one:

```python
def sum_first_n(n):
    total = 0
    for i in range(n):          # ← fixed last week
        total += i
    return total
```

Regression Guard captures the fix:

```
$ rg list
#1  app.py::sum_first_n  (function, conf=0.92)
    fixed: Switched to range(n) so the loop sums exactly n values.
    was:   Used range(n + 1), summing one extra value.
    when:  2026-05-20T08:57Z
```

**Week 3, fresh Claude session.** You: *"Refactor `sum_first_n` for clarity."* Claude proposes restoring the bug. **Regression Guard intercepts:**

```
⚠️  Regression Guard: this edit touches symbols with captured fixes.

#### app.py::sum_first_n (decision #1)
- What was wrong: Used range(n + 1), summing one extra value.
- What fixed it:  Switched to range(n) so the loop sums exactly n values.
- Why this code is shaped this way: sum_first_n must sum the first n integers (0..n-1).
- Originally reported by user: "There is an off-by-one bug in sum_first_n"
```

Claude sees it, backs off, explains the constraint. In **strict mode**, the edit is denied outright:

```json
{
  "hookSpecificOutput": {
    "permissionDecision": "deny",
    "permissionDecisionReason": "Regression Guard (strict mode): the proposed edit
      to app.py::sum_first_n looks like it would undo the captured fix in decision #1
      (sim_to_post=0.94, sim_to_pre=1.00). If you intend to remove this fix,
      run `rg forget 1` first."
  }
}
```

The regression never lands. Your past work survives the model's amnesia.

## Install in one line

```sh
uvx regression-guard init
```

That's it. From the root of a git repo:

- Creates `.regression-guard/` (SQLite store + config).
- Adds itself to `.gitignore`.
- Merges three hooks into `.claude/settings.json`.
- Optionally summarizes fixes with Claude Haiku if `ANTHROPIC_API_KEY` is set (heuristic fallback otherwise — captures still happen).

Run `rg doctor` to verify. Then open Claude Code and fix a bug — Regression Guard takes care of the rest.

**Full setup recipes** (Claude Code + Cursor) live in [docs/QUICKSTART.md](docs/QUICKSTART.md).

## How it works

```mermaid
flowchart LR
    A([👤 You: 'fix the bug']) --> B[UserPromptSubmit hook]
    B -->|stores prompt| DB[(SQLite<br/>.regression-guard/store.db)]

    C([🤖 Claude edits file]) --> D[PostToolUse hook]
    D -->|tree-sitter:<br/>identify symbol| D2{heuristic<br/>fires?}
    D2 -->|yes| D3[Haiku classifies<br/>+ summarizes]
    D3 -->|is_fix &amp;&amp; conf ≥ 0.6| DB

    E([🤖 Future Claude edit]) --> F[PreToolUse hook]
    F -->|lookup by symbol| DB
    F -->|warn mode| G[inject<br/>additionalContext]
    F -->|strict mode &amp;&amp;<br/>regression-shaped| H[permissionDecision:<br/>deny]

    DB -.->|read-only MCP| I([🤖 Cursor, Windsurf, etc.<br/>recall_decisions])

    style B fill:#3b82f6,color:#fff
    style D fill:#10b981,color:#fff
    style F fill:#ef4444,color:#fff
    style DB fill:#1e293b,color:#fff
    style I fill:#8b5cf6,color:#fff
```

**Three hooks, one SQLite store, one MCP server.** The hot path (PreToolUse) is symbol extraction + a SQLite lookup — typically under 100ms, no LLM call ever. The PostToolUse hook does the LLM classification asynchronously after the edit lands.

Deep dive: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What you get

| | Regression Guard | CLAUDE.md / Cursor Rules | Memory MCPs |
|---|:---:|:---:|:---:|
| **Captures fixes automatically** | ✅ | ❌ you write them | ⚠️ agent has to remember |
| **Anchored to the specific symbol** | ✅ | ❌ free-form prose | ❌ free-form notes |
| **Injected before the edit runs** | ✅ | ⚠️ at session start, drifts | ❌ agent must query |
| **Can deny regression-shaped edits** | ✅ strict mode | ❌ | ❌ |
| **Works across sessions** | ✅ | ✅ | ✅ |
| **Cost** | $0 + optional Haiku ($) | $0 | varies |

## CLI cheat sheet

```sh
rg init                  # set up in a project
rg doctor                # verify install
rg list                  # show captured decisions
rg show <id>             # full JSON for one decision
rg log [--limit N]       # event log (prompt_seen, fix_captured, guard_blocked, ...)
rg log --raw             # JSONL hook log (for debugging)
rg mode warn|strict      # toggle guard behavior
rg forget <id>           # soft-delete a stale decision
rg mcp                   # run the stdio MCP server
rg install-hooks         # idempotent merge into .claude/settings.json
rg uninstall-hooks       # remove only RG's entries
```

## Use it from Cursor, Windsurf, Claude Desktop

The same SQLite store is exposed as a read-only MCP server. Drop this into any MCP-capable agent's config:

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

Three tools available: `recall_decisions(file_path, symbol?)`, `search_decisions(query)`, `list_recent_decisions(limit?)`.

> **Heads up:** auto-capture and the pre-edit guard are Claude-Code-only today (those features need PreToolUse/PostToolUse hooks). Cursor & friends get the read-only memory surface. See [docs/QUICKSTART.md](docs/QUICKSTART.md#cursor--read-only-memory-only) for the honest setup.

## 📚 Documentation

| Doc | What's in it |
|---|---|
| [QUICKSTART.md](docs/QUICKSTART.md) | Tomorrow-morning setup recipes for Claude Code and Cursor |
| [USAGE.md](docs/USAGE.md) | Worked examples for every CLI command and the MCP integration |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Data flow, source-tree map, SQLite schema, design rationale |
| [HOOKS.md](docs/HOOKS.md) | Exact JSON contracts for each hook + the event taxonomy + debugging |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Every config knob, env var, and `.claude/settings.json` entry |

## ❓ FAQ

<details>
<summary><b>How is this different from Cursor Rules or <code>CLAUDE.md</code>?</b></summary><br>

Rules and `CLAUDE.md` are static prose injected at the *start* of context. They drift, get truncated, and depend on the agent reading them. Regression Guard captures decisions **at the moment they're made**, anchors them to the actual symbol that changed, and injects them **only when that symbol is about to be edited** — targeted, automatic, durable.
</details>

<details>
<summary><b>How is this different from a memory MCP?</b></summary><br>

Memory MCPs solve *recall*: the agent can search a note store if it remembers to. Regression Guard solves **active interception**: the captured context shows up in front of the agent *before* it executes the edit, without the agent having to ask. Memory MCPs are an optional read; the guard is mandatory.
</details>

<details>
<summary><b>Does this slow Claude Code down?</b></summary><br>

The `PreToolUse` hook (the hot path of every edit) does tree-sitter symbol extraction + a SQLite lookup — typically under 100ms, no LLM call. The `PostToolUse` hook may call Haiku (with a configurable timeout) but it runs *after* the edit lands, so it doesn't block your next prompt.
</details>

<details>
<summary><b>Do I need an Anthropic API key?</b></summary><br>

No. Without one, the heuristic fallback captures fixes at `confidence=0.6` with generic summaries. With one, Haiku produces calibrated summaries (`what_was_wrong`, `what_fixed_it`, `rationale`). Cost is small — a few hundred tokens per fix.
</details>

<details>
<summary><b>Will strict mode flag legit refactors?</b></summary><br>

Sometimes, yes. Token-Jaccard similarity is a v0 heuristic. That's why **warn mode is the default** — it's forgiving and explanatory. Use strict mode in well-trodden code where you really don't want regressions. If a captured decision is stale, `rg forget <id>` retires it cleanly.
</details>

<details>
<summary><b>What about removing a captured fix?</b></summary><br>

`rg forget <id>` soft-deletes it. The row stays in SQLite (audit trail intact, `forgotten_at` set) but stops triggering the guard. The next legitimate fix to the same symbol will supersede it automatically.
</details>

<details>
<summary><b>Telemetry?</b></summary><br>

None. Zero. The only network call is to the Anthropic API for fix classification, and only when `ANTHROPIC_API_KEY` is set. Decisions live in `.regression-guard/store.db` in your project — local SQLite, gitignored, never leaves your machine.
</details>

<details>
<summary><b><code>rg</code> clashes with ripgrep on my PATH.</b></summary><br>

Known collision. Use the full `regression-guard` name when both are installed, or alias one. The console script is registered both ways.
</details>

<details>
<summary><b>What languages are supported?</b></summary><br>

v0: Python (`.py`) and JavaScript/TypeScript (`.js`, `.jsx`, `.ts`, `.tsx`) via tree-sitter. Other languages still work for whole-file captures but symbols aren't anchored. More languages welcome as PRs.
</details>

## 🗺️ Roadmap

- **v0.2** — auto-generated regression tests for each captured decision.
- **v0.3** — Cursor integration *when/if* Cursor exposes pre-edit hooks.
- **v0.4** — optional team sync via a shared store.
- **v0.5** — more languages (Go, Rust, Java) — community contributions welcome.

## 🤝 Contributing

PRs welcome — especially for new language extractors and false-positive reports on strict mode.

```sh
git clone https://github.com/BKD412/regression-guard
cd regression-guard
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
pytest -q       # 72 tests should pass
ruff check src/ tests/
```

The `tests/` directory has unit tests for every module plus an end-to-end capture-then-guard test. The codebase is small and well-commented — start at [src/regression_guard/hooks/](src/regression_guard/hooks/).

## License

[MIT](LICENSE). Free for personal and commercial use.

---

<div align="center">

**If Regression Guard saves you from one production bug, please ⭐ the repo.**

[Get started](docs/QUICKSTART.md) • [Report an issue](https://github.com/BKD412/regression-guard/issues) • [Discussions](https://github.com/BKD412/regression-guard/discussions)

</div>
