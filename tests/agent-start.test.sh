#!/usr/bin/env bash
# Tests for claude(), codex() and inbox() in home/.config/shell/common.sh, in bash and zsh,
# with fake programs that print how they were called.
set -euo pipefail
COMMON="$(cd "$(dirname "$0")/.." && pwd)/home/.config/shell/common.sh"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/nosteward" "$T/home/.claude/inbox"
for p in claude codex cred-steward; do
  printf '#!/bin/sh\necho "%s|$*"\n' "$p" >"$T/bin/$p"
  chmod +x "$T/bin/$p"
done
cp "$T/bin/claude" "$T/nosteward/claude"

FAIL=0
check() { # name want got
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else
    echo "FAIL $1: want '$2' got '$3'"
    FAIL=1
  fi
}

for sh in bash zsh; do
  command -v "$sh" >/dev/null || { echo "skip $sh (not installed)"; continue; }
  run() { # dir extra-env command
    env -i HOME="$T/home" TERM=dumb PATH="$1:/usr/bin:/bin" ${2:+"$2"} "$sh" -c ". '$COMMON' >/dev/null 2>&1; PATH='$1:/usr/bin:/bin'; $3" 2>&1
  }
  B="$T/bin"
  check "$sh plain start" "cred-steward|claude" "$(run "$B" "" 'claude')"
  check "$sh keeps arguments" "cred-steward|claude --resume a b" "$(run "$B" "" 'claude --resume "a b"')"
  check "$sh codex" "cred-steward|codex exec hi" "$(run "$B" "" 'codex exec hi')"
  check "$sh maintenance" "claude|update" "$(run "$B" "" 'claude update')"
  check "$sh codex login" "codex|login" "$(run "$B" "" 'codex login')"
  check "$sh version" "claude|--version" "$(run "$B" "" 'claude --version')"
  check "$sh inside a session" "claude|-p hi" "$(run "$B" "CLAUDECODE=1" 'claude -p hi')"
  check "$sh no cred-steward" "claude|-p hi" "$(run "$T/nosteward" "" 'claude -p hi')"
  rm -f "$T/home/.claude/inbox/"*.md
  check "$sh empty inbox" "Nothing is waiting on you." "$(run "$B" "" 'inbox')"
  echo "# Merge PR 9" >"$T/home/.claude/inbox/2026-12-29-dotfiles-x.md"
  check "$sh inbox lists items" $'\e[33m2026-12-29-dotfiles-x\e[0m\n  # Merge PR 9' "$(run "$B" "" 'inbox')"
done
exit "$FAIL"
