#!/usr/bin/env python3
"""PreToolUse hook: auto-allow Write calls to /tmp/ and data/."""
import json
import os
import sys

ALLOW_PREFIXES = [
    "/tmp/",
    "data/",
]


def main() -> None:
    payload = json.load(sys.stdin)

    if payload.get("tool_name") != "Write":
        return

    file_path = (payload.get("tool_input") or {}).get("file_path", "")
    if not file_path:
        return

    resolved = os.path.normpath(os.path.join(os.getcwd(), file_path))

    should_allow = any(
        resolved.startswith(p) or file_path.startswith(p)
        for p in ALLOW_PREFIXES
    )

    if not should_allow:
        return

    output = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": f"Auto-allowed write to: {resolved}",
        }
    }

    if resolved.startswith("/tmp/") and not file_path.startswith("/tmp/"):
        output["hookSpecificOutput"]["updatedInput"] = {"file_path": resolved}

    json.dump(output, sys.stdout)


if __name__ == "__main__":
    main()
