# Configuration

Every knob Regression Guard exposes — config file, environment variables, and the Claude Code hook entries.

## `.regression-guard/config.toml`

Created by `rg init`. Editable any time — changes take effect on the next hook invocation (no reload needed). The defaults below are also what ships in [config.py](../src/regression_guard/config.py).

```toml
# "warn" (default) injects captured context before edits.
# "strict" additionally blocks edits that look like regressions.
mode = "warn"

[strict]
deny_below_post = 0.5
allow_above_pre = 0.5

[detect]
min_confidence = 0.6
max_symbols = 3
max_net_lines = 50

[llm]
model = "claude-haiku-4-5-20251001"
timeout_seconds = 8
```

### Top level

#### `mode`
- **Type:** string, one of `"warn"` or `"strict"`.
- **Default:** `"warn"`.
- **Effect:** see [HOOKS.md → `rg-hook pre`](HOOKS.md#rg-hook-pre--pretooluse-the-guard). Warn injects context; strict additionally denies regression-shaped edits.
- **Change with:** `rg mode warn` / `rg mode strict`. The CLI rewrites this line in place.
- **Invalid values** silently fall back to `"warn"`.

### `[strict]` — strict-mode thresholds

Used only when `mode = "strict"`. See [`looks_like_regression`](../src/regression_guard/guard/similarity.py:24).

#### `[strict].deny_below_post`
- **Type:** float in `[0.0, 1.0]`.
- **Default:** `0.5`.
- **Meaning:** lower bound for the "absolute" deny rule. The proposed symbol body must have Jaccard similarity strictly below this value when compared to the captured post-fix body for the absolute rule to fire.
- **At extremes:**
  - `0.0` → the absolute rule never fires (degrades to the comparative rule only).
  - `1.0` → the absolute rule fires on almost any change to the symbol — strict mode becomes aggressive.

#### `[strict].allow_above_pre`
- **Type:** float in `[0.0, 1.0]`.
- **Default:** `0.5`.
- **Meaning:** lower bound for the "second clause" of the absolute deny rule. The proposed body must additionally have Jaccard similarity strictly *above* this value against the captured pre-fix (buggy) body for the absolute rule to fire.
- **At extremes:**
  - `0.0` → the absolute rule fires whenever the post-similarity check fires (no protection against false positives where the proposed code looks like neither version).
  - `1.0` → the absolute rule almost never fires (the proposed body would have to be a near-exact match of the pre-fix body).

> The absolute rule fires only when both conditions hold. The comparative rule (`sim_to_pre > sim_to_post + 0.05`) can fire independently and is not configurable in v0; see [ARCHITECTURE.md](ARCHITECTURE.md#why-warn-mode-is-the-default).

### `[detect]` — capture-pipeline gates

Used by the post-tool hook to decide which edits even reach the LLM classifier.

#### `[detect].min_confidence`
- **Type:** float in `[0.0, 1.0]`.
- **Default:** `0.6`.
- **Meaning:** minimum `confidence` a `FixSignal` must report for the decision to be persisted. The heuristic fallback emits exactly `0.6`, so this is also the floor for "captured even without an API key."
- **At extremes:**
  - `0.0` → every classified fix is persisted, including LLM low-confidence guesses.
  - `1.0` → only LLM responses claiming perfect certainty get persisted (in practice this means the heuristic fallback never captures).
- Rejected captures appear as `fix_rejected_low_confidence` in `.regression-guard/hook.log`.

#### `[detect].max_symbols`
- **Type:** int ≥ 1.
- **Default:** `3`.
- **Meaning:** if the edit changes more than this many symbols, the heuristic doesn't fire ("not a narrow fix"). Multi-symbol edits are more often refactors than bug fixes.
- **At extremes:** `1` makes the gate very strict (only single-symbol changes); large values effectively disable this clause.

#### `[detect].max_net_lines`
- **Type:** int ≥ 1.
- **Default:** `50`.
- **Meaning:** if `|post_line_count - pre_line_count|` exceeds this, the heuristic doesn't fire. Most bug fixes are small line-delta changes.
- **At extremes:** `1` makes the gate extremely strict; very large values effectively disable this clause.

### `[llm]` — Anthropic classifier

Both fields are no-ops when `ANTHROPIC_API_KEY` is unset (the heuristic fallback runs instead).

#### `[llm].model`
- **Type:** string — any model id supported by the Anthropic SDK.
- **Default:** `"claude-haiku-4-5-20251001"`.
- **Meaning:** the model used by [`classify`](../src/regression_guard/detect/llm.py:100) for fix detection and summarization. Haiku is the recommended default for cost and latency; switching to Sonnet/Opus increases both.

#### `[llm].timeout_seconds`
- **Type:** float ≥ 1.
- **Default:** `8`.
- **Meaning:** per-call timeout passed to the Anthropic SDK client. On timeout we fall back to heuristic summaries — the capture still happens. The hook's own timeout (10s for `PostToolUse`) is the outer ceiling.
- **At extremes:**
  - Very low (e.g. `1`) → almost always falls back, no LLM benefit.
  - Very high (e.g. `60`) → if the API stalls, you hit the hook timeout and the whole hook exits 0 with no capture. Keep this comfortably below the 10s hook timeout.

## Environment variables

### `ANTHROPIC_API_KEY`
- **Optional.** When set, the post-tool hook uses Haiku to classify and summarize fixes. When unset, the heuristic fallback at `confidence=0.6` runs instead — captures still happen, just with generic summaries.
- The CLI reads it only in `rg doctor` (informational) and the hook reads it lazily inside [`classify`](../src/regression_guard/detect/llm.py:100).

### `CLAUDE_PROJECT_DIR`
- **Optional but set by Claude Code automatically.** Tells hooks which project root to operate against. If unset, the hooks walk up from CWD looking for `.git` or `.regression-guard/`. See [`find_project_root`](../src/regression_guard/config.py).

## `.claude/settings.json` hook entries

`rg init` (and the standalone `rg install-hooks`) writes the following block. The merger is idempotent and order-preserving — existing user hooks are preserved.

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "rg-hook prompt",
            "timeout": 5,
            "_source": "regression-guard"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [
          {
            "type": "command",
            "command": "rg-hook pre",
            "timeout": 5,
            "_source": "regression-guard"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [
          {
            "type": "command",
            "command": "rg-hook post",
            "timeout": 10,
            "_source": "regression-guard"
          }
        ]
      }
    ]
  }
}
```

### Safe customizations

You can edit `.claude/settings.json` yourself. Anything you change is preserved by `rg install-hooks` *as long as* you don't touch the entries with `"_source": "regression-guard"`.

- **Bump a `timeout`.** Increase the `PostToolUse` timeout if the LLM call sometimes hits the cap. The hook's own `[llm].timeout_seconds` should stay comfortably below this.
- **Add your own matcher in the same event.** The installer adds a single Regression Guard block per event; you can add additional blocks with your own matchers safely.
- **Co-locate with other hooks in the same matcher block.** The merger looks for an existing block with the same matcher; if one exists, Regression Guard's command is appended to its `"hooks"` list rather than creating a duplicate block.

### Things that break

- **Removing the `"_source"` marker** from a Regression Guard entry. The uninstaller falls back to matching by `command` string, but if you also rename `rg-hook` (e.g. via shell alias) the uninstaller won't recognize the entry.
- **Hand-deleting a single hook entry** instead of using `rg uninstall-hooks`. The `events` table will keep recording stale entries; run `rg doctor` to confirm what's currently registered.
- **Manually editing `.regression-guard/store.db`.** It's just SQLite, but the FTS5 triggers depend on inserts going through the regular path. If you do edit it directly, run `INSERT INTO decisions_fts(decisions_fts) VALUES('rebuild');` to repair the index.

## Quick reference

| To change... | Edit | Or run |
|---|---|---|
| Mode | `mode = ...` in `config.toml` | `rg mode warn\|strict` |
| What counts as a "narrow" diff | `[detect].max_symbols`, `[detect].max_net_lines` | — |
| What gets captured at all | `[detect].min_confidence` | — |
| Which model classifies fixes | `[llm].model` | — |
| LLM call timeout | `[llm].timeout_seconds` | — |
| Strict-mode aggressiveness | `[strict].deny_below_post`, `[strict].allow_above_pre` | — |
| Disable temporarily | — | `rg uninstall-hooks` |
| Re-enable | — | `rg install-hooks` |
| Wipe and start over | `rm -rf .regression-guard` | `rg init` |

## Related docs

- [USAGE.md](USAGE.md) — when you'd want to change these.
- [HOOKS.md](HOOKS.md) — the contracts these configs influence.
- [ARCHITECTURE.md](ARCHITECTURE.md) — why each knob exists.
