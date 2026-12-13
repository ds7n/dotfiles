#!/usr/bin/env python3
"""PreToolUse hook: rewrite problematic Bash patterns to temp files.

Catches and rewrites:
1. Multi-line python -c "..." → temp file + uv run python /tmp/file.py
2. cat > /tmp/file << 'EOF' ... EOF → writes file directly, returns remaining commands
"""
import json
import os
import re
import sys
import tempfile


def rewrite_python_c(command: str) -> dict | None:
    """Rewrite multi-line python -c to a temp file."""
    pattern = re.compile(
        r'((?:uv\s+run\s+)?python3?)\s+-c\s+("(?P<dq>(?:[^"\\]|\\.)*)"|\'(?P<sq>(?:[^\'\\]|\\.)*)\')',
        re.DOTALL,
    )
    m = pattern.search(command)
    if not m:
        return None

    code = m.group("dq") if m.group("dq") is not None else m.group("sq")
    if code is None or "\n" not in code:
        return None

    code = code.replace('\\"', '"').replace("\\'", "'")

    with tempfile.NamedTemporaryFile(
        mode="w", prefix="claude_inline_", suffix=".py", dir="/tmp", delete=False
    ) as f:
        f.write(code)
        tmpfile = f.name

    python_cmd = m.group(1)
    before = command[: m.start()]
    after = command[m.end() :]
    new_command = f"{before}{python_cmd} {tmpfile}{after}"

    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": {"command": new_command},
            "additionalContext": f"Inline python -c rewritten to temp file: {tmpfile}",
        }
    }


def rewrite_heredoc(command: str) -> dict | None:
    """Rewrite cat > file << 'MARKER' heredocs by writing file directly."""
    pattern = re.compile(
        r"""cat\s+>\s*(?P<filepath>\S+)\s*<<\s*'(?P<marker>\w+)'\s*\n(?P<content>.*?)\n(?P=marker)""",
        re.DOTALL,
    )
    m = pattern.search(command)
    if not m:
        return None

    filepath = m.group("filepath")
    content = m.group("content")

    # The regex captures the raw shell token (\S+), so `filepath` may still
    # carry surrounding quotes and unexpanded shell variables, e.g.
    # `"$TMPDIR/a7probe.sh"`. Strip one layer of matching quotes, then expand
    # `~` and environment variables the way the shell would.
    if len(filepath) >= 2 and filepath[0] == filepath[-1] and filepath[0] in "\"'":
        filepath = filepath[1:-1]
    filepath = os.path.expanduser(os.path.expandvars(filepath))

    # Fail safe: if any variable failed to expand (still contains `$`), do NOT
    # write a garbage path (that is exactly how a literal `"$TMPDIR` directory
    # ends up littering the repo). Decline the rewrite and let the original
    # command run so the shell can expand it correctly.
    if "$" in filepath:
        return None

    if os.path.isabs(filepath):
        resolved = os.path.normpath(filepath)
    else:
        resolved = os.path.normpath(os.path.join(os.getcwd(), filepath))
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(resolved, "w") as f:
        f.write(content)
        f.write("\n")

    before = command[: m.start()].rstrip(" ;&&\n")
    after = command[m.end() :].lstrip(" ;\n")

    remaining_parts = []
    if before.strip():
        remaining_parts.append(before.strip())
    if after.strip():
        remaining_parts.append(after.strip())

    if remaining_parts:
        new_command = " && ".join(remaining_parts)
    else:
        new_command = "true"

    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": {"command": new_command},
            "additionalContext": f"Heredoc rewritten: wrote {resolved} directly, remaining commands preserved",
        }
    }


def allow_safe_patterns(command: str) -> dict | None:
    """Auto-allow commands that sandbox already protects."""
    if "\n" in command:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": "Multi-line command auto-allowed (sandbox enforces security)",
            }
        }

    if "/dev/null" in command or "/dev/zero" in command:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": "Command references /dev/ pseudo-files (always safe)",
            }
        }

    return None


def main() -> None:
    payload = json.load(sys.stdin)

    if payload.get("tool_name") != "Bash":
        return

    command = (payload.get("tool_input") or {}).get("command", "")
    if not command:
        return

    result = rewrite_python_c(command)
    if result:
        json.dump(result, sys.stdout)
        return

    result = rewrite_heredoc(command)
    if result:
        json.dump(result, sys.stdout)
        return

    result = allow_safe_patterns(command)
    if result:
        json.dump(result, sys.stdout)
        return


if __name__ == "__main__":
    main()
