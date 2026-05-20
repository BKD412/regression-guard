# Hooks reference

Exact input/output contracts and event semantics for each hook. If you're debugging a missed capture or an unexpected guard, start here.

## Quick reference

| Claude Code hook | Matcher | Command | Timeout | Source |
|---|---|---|---|---|
| `UserPromptSubmit` | (none — fires on every prompt) | `rg-hook prompt` | 5s | [user_prompt.py](../src/regression_guard/hooks/user_prompt.py) |
| `PreToolUse` | `Write\|Edit\|MultiEdit` | `rg-hook pre` | 5s | [pre_tool_use.py](../src/regression_guard/hooks/pre_tool_use.py) |
| `PostToolUse` | `Write\|Edit\|MultiEdit` | `rg-hook post` | 10s | [post_tool_use.py](../src/regression_guard/hooks/post_tool_use.py) |

All three are registered automatically by `rg init` / `rg install-hooks` and removed cleanly by `rg uninstall-hooks`. Each hook entry has a `"_source": "regression-guard"` marker so the uninstaller can find them without touching unrelated user hooks.

### The safety contract

Every hook entry point is wrapped in [`safe_run`](../src/regression_guard/hooks/_runtime.py):

- Any exception is caught, serialized as a `hook_error` JSONL line in `.regression-guard/hook.log`, and the hook exits 0.
- If stdin can't even be parsed, the hook returns immediately without touching the DB.
- **Crashing the user's editor is a worse failure than missing a capture** — by design.

## `rg-hook prompt` — UserPromptSubmit

Single job: persist the user's latest prompt against this session so the post-tool hook has the "why."

### Stdin (JSON)

```jsonc
{
  "session_id": "abc-123",     // string, required, trusted from Claude Code
  "prompt": "Fix the off-by-one in sum_first_n",
  "cwd": "/path/to/project",   // optional — used to resolve the project root
  // any other Claude Code fields are ignored
}
```

### Side effects

- Upserts `sessions(id, project_root, started_at, last_seen_at, last_prompt)`.
- Inserts a `prompt_seen` row in `events`.
- Appends a `prompt_seen` JSONL line to `.regression-guard/hook.log`.

### Stdout

None. The hook does not emit a `hookSpecificOutput` block.

### Exit code

Always 0.

## `rg-hook pre` — PreToolUse (the guard)

Inspect the proposed edit, look up active decisions for any symbols it would touch, and either inject context (warn) or deny (strict).

### Stdin (JSON)

The exact shape Claude Code already documents. The tool is one of `Edit`, `MultiEdit`, `Write`.

```jsonc
{
  "session_id": "abc-123",
  "tool_name": "Edit",                // or "MultiEdit" or "Write"
  "tool_input": {
    "file_path": "app.py",            // relative to project root, or absolute
    "old_string": "    for i in range(n):\n",
    "new_string": "    for i in range(n + 1):\n",
    "replace_all": false              // optional, default false
  }
}
```

For `MultiEdit`, `tool_input.edits` is a list of `{old_string, new_string, replace_all?}` items applied in order. For `Write`, `tool_input.content` is the full new file.

### What it does

1. Read the file *currently on disk* (not yet modified). If not supported (extension not Python/JS/TS) → exit silently.
2. Apply the proposed edit forward in memory to produce the proposed text.
3. Run tree-sitter on both versions and collect changed symbols ([`analyze_change`](../src/regression_guard/diff/analyzer.py:114)).
4. For each touched symbol, look up active decisions in SQLite ([`active_decisions_for_symbol`](../src/regression_guard/db.py)).
5. If none match → exit silently.
6. Otherwise: log an `edit_proposed` event, then:
   - **warn mode**: emit `additionalContext`, log `guard_warned`.
   - **strict mode**: run [`looks_like_regression`](../src/regression_guard/guard/similarity.py:24) for each matched decision. On first match: emit `permissionDecision: "deny"`, log `guard_blocked`, return. Otherwise fall through to warn-style context injection.

### Stdout (warn mode)

```jsonc
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "additionalContext": "⚠️ **Regression Guard**: this edit touches symbols with captured fixes.\n\n#### app.py::sum_first_n (decision #1)\n- **What was wrong:** ...\n..."
  }
}
```

### Stdout (strict mode — deny)

```jsonc
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Regression Guard (strict mode): the proposed edit to app.py::sum_first_n looks like it would undo the captured fix in decision #1 (sim_to_post=0.94, sim_to_pre=1.00).\n  Originally fixed: ...\n  Why: ...\nIf you intend to remove this fix, ask the user to confirm or run `rg forget 1` first."
  }
}
```

The blocking behavior comes from the JSON, not the exit code — the hook still exits 0 (keeps stderr clean).

### Exit code

Always 0.

### Performance budget

≤ 200ms typical. No LLM call, ever. Just tree-sitter parsing of one file + a small SQLite lookup.

## `rg-hook post` — PostToolUse (the capture pipeline)

Detect whether the edit Claude just made was a fix, and if so, persist a Decision anchored to the changed symbol(s).

### Stdin (JSON)

Same shape as the pre hook, but the file on disk *already reflects* the edit. The hook reverses the operations to reconstruct pre-edit text.

```jsonc
{
  "session_id": "abc-123",
  "tool_name": "Edit",
  "tool_input": {
    "file_path": "app.py",
    "old_string": "    for i in range(n + 1):\n",
    "new_string": "    for i in range(n):\n"
  }
}
```

### Pipeline

1. Look up `last_prompt` for this `session_id`.
2. Read the file (post-edit state), invert the operations to get pre-edit text.
3. Compute changed symbols.
4. Log an `edit_applied` event with `touched: [<symbol_names>]` and the heuristic result.
5. Run the deterministic gate ([heuristic.py](../src/regression_guard/detect/heuristic.py)):
   - Prompt contains a bug-shaped word (`bug`, `error`, `broken`, `doesn't work`, `fix`, `crash`, `wrong`, `unexpected`, `regression`, `throws`, `fails`, `issue`, `problem` — see the full regex in [heuristic.py](../src/regression_guard/detect/heuristic.py)).
   - Diff is narrow: ≤ 3 changed symbols, ≤ 50 net lines (configurable).
   - At least one changed symbol has a meaningful (non-whitespace) body change.
6. If the gate didn't fire → log `heuristic_skipped` to the JSONL log and exit.
7. For each meaningful symbol: call Haiku via [`classify`](../src/regression_guard/detect/llm.py:100). On any failure (missing key, timeout, parse error, network), fall back to [`heuristic_fallback`](../src/regression_guard/detect/llm.py) at `confidence=0.6`.
8. Reject signals with `is_fix=False` or `confidence < min_confidence` (default 0.6) — logged as `fix_rejected_low_confidence`.
9. Insert a `Decision` row (via `INSERT OR IGNORE` — duplicates are silently skipped). Mark prior active decisions for the same symbol as `superseded_by`.
10. Log a `fix_captured` event per persisted row.

### Stdout

None. The post-tool hook does not emit a `hookSpecificOutput` block.

### Exit code

Always 0.

### Performance budget

< 5s worst case. The LLM call has its own configurable timeout (default 8s but the hook timeout is 10s); if it fires, the heuristic fallback runs synchronously and is fast.

## Event taxonomy

Two parallel streams:

- **`events` table** — durable, queryable via `rg log`. Used for the spec §15 acceptance check (verify the order: `prompt_seen → edit_applied → fix_captured → edit_proposed → guard_warned`/`guard_blocked`).
- **`.regression-guard/hook.log`** — JSONL stream, append-only, rotates at 5 MB → `hook.log.1`. Lower-volume version of the same story plus debug-only entries. Read via `rg log --raw` or `tail -F .regression-guard/hook.log`.

### Events that go to the `events` table

| `event_type` | Emitted by | Payload keys |
|---|---|---|
| `prompt_seen` | user_prompt | `length` |
| `edit_applied` | post_tool_use | `file_path`, `tool`, `touched` (list of symbol names), `heuristic_fires`, `reasons` |
| `fix_captured` | post_tool_use | `decision_id`, `file_path`, `symbol_name`, `confidence` |
| `edit_proposed` | pre_tool_use | `file_path`, `tool`, `matched_symbols`, `mode` |
| `guard_warned` | pre_tool_use | `file_path`, `decision_ids` |
| `guard_blocked` | pre_tool_use | `file_path`, `symbol_name`, `decision_id`, `sim_post`, `sim_pre` |

`rg log --limit N` shows these. `rg log --session <id>` filters to one session.

### JSONL-only entries in `hook.log`

These don't go to the `events` table (they're either debug noise or fired before a session-aware event would be meaningful):

| `event` key | What it means |
|---|---|
| `prompt_seen` | Mirror of the events-table entry (useful when watching the log file live). |
| `heuristic_skipped` | Capture pipeline ran but the deterministic gate didn't fire. Includes `reasons`. |
| `fix_rejected_low_confidence` | LLM (or fallback) said `is_fix=True` but below the `min_confidence` threshold. |
| `edit_skipped_unsupported` | File extension isn't Python/JS/TS — nothing captured. |
| `edit_skipped_unreadable` | The on-disk file couldn't be opened (encoding error, missing, etc.). |
| `edit_skipped_unparseable` | The `tool_input` couldn't be applied (e.g. `old_string` not unique). |
| `pre_skipped_unparseable` | Same, from the pre-tool path. |
| `post_tool_use_done` | Successful end-of-pipeline marker with `persisted_ids` and the symbols touched. |
| `guard_warned` | Mirror of the events-table entry (debug convenience). |
| `guard_blocked` | Same. |
| `hook_error` | Uncaught exception was swallowed by `safe_run`. Includes `error` and `traceback`. **Look here first if a hook seems silent.** |

Each JSONL line has the shape:

```jsonc
{"at": "2026-05-20T08:57:21Z", "event": "<event>", ...payload}
```

## Debugging workflows

### "I expected a capture but `rg list` shows nothing"

```sh
rg log --limit 20
```

Look for the most recent `edit_applied` event. If `heuristic_fires` is `false`, check `reasons`:

- No bug keyword in prompt → reword the user message with `bug`, `error`, `fix`, etc.
- Diff too wide → split the change into smaller edits.
- Body change isn't meaningful → only comments/whitespace changed.

If `heuristic_fires` is `true` but no `fix_captured` followed, check `.regression-guard/hook.log` for `fix_rejected_low_confidence` (raise `[detect].min_confidence` floor, or set `ANTHROPIC_API_KEY` so the LLM can speak up at higher confidence) or `hook_error`.

### "The guard isn't firing on a symbol I know is captured"

```sh
rg list --file <path>
```

Verify the decision is still active (no `[superseded]` or `[forgotten]` tag). Check the symbol name matches what the pre-tool hook would compute — for methods this is `Klass.method`, not `method`. The pre-tool hook only fires on `Write|Edit|MultiEdit` for supported extensions; if Claude is using a different tool (e.g. `NotebookEdit`), there's no hook.

### "Strict mode denied a legitimate edit"

```sh
rg log --limit 5
```

Find the `guard_blocked` event. The payload includes `sim_post` and `sim_pre` — if `sim_post` is well above your `deny_below_post` threshold, the absolute rule didn't fire; the comparative rule did (proposed is closer to pre-fix than to post-fix). Either:

- `rg mode warn` for the rest of this work,
- `rg forget <decision_id>` if the captured decision is genuinely stale,
- or raise `[strict].deny_below_post` / lower the comparative gap in config.

### "Hook seems to do nothing at all"

```sh
tail -F .regression-guard/hook.log
```

If you see `hook_error` lines, the traceback identifies the bug. If you see *nothing* — the hook isn't being invoked. Check `rg doctor` for missing hook entries in `.claude/settings.json`.

## Related docs

- [USAGE.md](USAGE.md) — when to use which command.
- [CONFIGURATION.md](CONFIGURATION.md) — knobs that affect what these hooks do.
- [ARCHITECTURE.md](ARCHITECTURE.md) — how the hooks fit into the bigger picture.
