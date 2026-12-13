#!/usr/bin/env bash
# PostToolUse(Write|Edit) hook: lint edited files for tautology smells and nudge
# the testing standards once per session when a test file is touched. See the
# Testing Standards section in ~/.claude/CLAUDE.md. Reads hook JSON on stdin.

input=$(cat)

fp=$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null)
[ -n "$fp" ] || exit 0
[ -f "$fp" ] || exit 0

nudge='Testing standards (~/.claude/CLAUDE.md): pick a tier (Critical/Core/Trivial); use equivalence partitioning + boundary values; every assertion must check an observable outcome so the test FAILS if the implementation is wrong; negative tests assert the SPECIFIC failure; security code needs adversarial cases.'

# --- Lint: tautology smells (assertions that pass regardless of the impl). ---
# The smell patterns only occur in real source code; prose/docs files (Markdown,
# rules files) can mention these tokens verbatim while DOCUMENTING them as banned,
# so linting them produces false positives. Restrict the lint to code extensions.
# (The nudge gate below is intentionally unaffected — a non-code file just falls
# through to it and is filtered there by the test-file check.)
lintable=0
case "$fp" in
  *.rs|*.py|*.go|*.ts|*.tsx|*.js|*.jsx|*.mjs|*.cjs|*.swift|*.rb|*.exs|*.ex|*.java|*.kt|*.kts|*.c|*.h|*.cc|*.cpp|*.hpp|*.cs|*.scala|*.php)
    lintable=1 ;;
esac
if [ "$lintable" -eq 1 ]; then
  smells=$(grep -nE 'assert!\(\s*true\s*\)|assert_eq!\(\s*true\s*,\s*true\s*\)|XCTAssert(True)?\(\s*true\s*\)|XCTAssertEqual\(\s*true\s*,\s*true\s*\)|#expect\(\s*true\s*\)|^\s*assert\s+True\s*$|assert\(\s*True\s*\)|expect\(\s*true\s*\)\.(toBe|toEqual|toBeTruthy)|assert\.ok\(\s*true\s*\)' "$fp" 2>/dev/null)
  if [ -n "$smells" ]; then
    {
      echo "Tautology smell(s) in $fp — these assertions pass regardless of the implementation:"
      echo "$smells"
      echo
      echo "$nudge"
    } >&2
    exit 2
  fi
fi

# --- Nudge gate: is this a test file? ---
# Strict filename conventions OR file content containing a test marker (the
# latter catches Rust unit tests, which live inside ordinary .rs source files).
base=$(basename "$fp")
is_test=0
case "$fp" in
  */tests/*|*/test/*|*__tests__*) is_test=1 ;;
esac
if [ "$is_test" -eq 0 ]; then
  case "$base" in
    test_*.py|*_test.py|*_test.go|*_test.rs|*_test.exs|*_spec.rb) is_test=1 ;;
    *.test.js|*.test.ts|*.test.jsx|*.test.tsx) is_test=1 ;;
    *.spec.js|*.spec.ts|*.spec.jsx|*.spec.tsx) is_test=1 ;;
    *Tests.swift|*Test.swift|*Spec.swift) is_test=1 ;;
  esac
fi
if [ "$is_test" -eq 0 ]; then
  grep -qE '#\[test\]|#\[cfg\(test\)\]|XCTestCase|import XCTest|@Test\b|^\s*def test_|class .*Tests?\b|describe\(' "$fp" 2>/dev/null && is_test=1
fi
[ "$is_test" -eq 1 ] || exit 0

# Nudge once per session (avoid per-edit spam).
sid=$(printf '%s' "$input" | jq -r '.session_id // "nosession"' 2>/dev/null)
sentinel="/tmp/.claude-testnudge-${sid}"
if [ ! -e "$sentinel" ]; then
  : > "$sentinel" 2>/dev/null || true
  printf '{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":%s}}\n' \
    "$(printf '%s' "$nudge" | jq -Rs .)"
fi
exit 0
