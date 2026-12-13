#!/usr/bin/env python3
"""PostToolUse hook: strip Unicode dashes from files Claude writes/edits.

The global CLAUDE.md bans em-dashes (and their close cousins) in ALL generated
output. Prose reminders are not holding (an audit found ~3,400 committed files
containing em-dashes), so this hook enforces the rule deterministically on the
one surface a hook can reach: files written or edited via Write/Edit.

It replaces:
  - em-dash  (U+2014) and horizontal bar (U+2015) -> ", " sentence-splitter
  - en-dash  (U+2013) -> "-" (a plain hyphen; safe in ranges and prose)

It is intentionally conservative:
  - Only rewrites files whose extension is a text/source type.
  - Skips binary-looking content (embedded NUL) and unreadable files.
  - Skips paths under data/ and common vendored dirs to avoid touching fixtures.
  - Never fails the tool call: any error exits 0 silently.
"""
from __future__ import annotations

import json
import os
import sys

# Extensions we are willing to rewrite. Keep this tight: source + docs + config.
TEXT_EXTS = {
    ".py", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx", ".swift",
    ".md", ".mdx", ".rst", ".txt",
    ".sh", ".bash", ".zsh",
    ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf",
    ".html", ".css", ".scss",
    ".c", ".h", ".cpp", ".hpp", ".java", ".rb",
}

# Path fragments we never touch (fixtures/vendored/generated data).
SKIP_FRAGMENTS = ("/data/", "/node_modules/", "/target/", "/.venv/", "/vendor/", "/dist/", "/build/")

# Dash -> replacement. em-dash / horizontal bar become a comma-space (matches
# the CLAUDE.md guidance to rewrite with a colon/comma/parens); en-dash becomes
# a plain hyphen.
REPLACEMENTS = {
    "—": ", ",  # em-dash
    "―": ", ",  # horizontal bar
    "–": "-",   # en-dash
}


def _emit(msg: str) -> None:
    """Surface a short note back into the transcript via hook JSON output."""
    try:
        json.dump({"systemMessage": msg}, sys.stdout)
    except Exception:
        pass


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0

    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or os.environ.get("TOOL_INPUT_FILE_PATH", "")
    if not path or not os.path.isfile(path):
        return 0

    _, ext = os.path.splitext(path)
    if ext.lower() not in TEXT_EXTS:
        return 0
    if any(frag in path for frag in SKIP_FRAGMENTS):
        return 0

    try:
        with open(path, "r", encoding="utf-8") as fh:
            content = fh.read()
    except (UnicodeDecodeError, OSError):
        return 0

    if "\x00" in content:  # binary-ish; leave alone
        return 0
    if not any(d in content for d in REPLACEMENTS):
        return 0

    new = content
    for dash, repl in REPLACEMENTS.items():
        # Collapse surrounding spaces so " — " becomes ", " not ",  ".
        if repl == ", ":
            new = new.replace(" " + dash + " ", repl)
            new = new.replace(" " + dash, repl.rstrip())
            new = new.replace(dash + " ", repl)
        new = new.replace(dash, repl)

    if new == content:
        return 0

    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(new)
    except OSError:
        return 0

    _emit(f"strip-emdash: replaced Unicode dashes in {os.path.basename(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
