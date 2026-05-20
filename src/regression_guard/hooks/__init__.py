"""Hook dispatcher for the `rg-hook` console script.

Phase 1 ships a no-op dispatcher so `rg-hook` resolves and the entrypoint
does not crash a Claude Code session if hooks are installed before the real
handlers land. Real handlers arrive in Phases 3 and 4.
"""

from __future__ import annotations

import sys


def dispatch(argv: list[str] | None = None) -> int:
    """Dispatch on argv[1] to the appropriate handler. Never crashes."""
    args = sys.argv if argv is None else argv
    sub = args[1] if len(args) > 1 else ""
    try:
        if sub == "prompt":
            from regression_guard.hooks.user_prompt import run

            return run()
        if sub == "post":
            from regression_guard.hooks.post_tool_use import run

            return run()
        if sub == "pre":
            from regression_guard.hooks.pre_tool_use import run

            return run()
    except ModuleNotFoundError:
        # Handler not implemented yet (Phase 1 stub). Consume stdin so we don't
        # block Claude Code and exit cleanly.
        try:
            sys.stdin.read()
        except Exception:
            pass
        return 0
    except Exception:
        # Never propagate. Crashing the user's editor is worse than a missed capture.
        try:
            sys.stdin.read()
        except Exception:
            pass
        return 0
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(dispatch())
