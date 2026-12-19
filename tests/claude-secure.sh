#!/usr/bin/env bash
# Tests for home/.local/bin/claude-secure, run against stub `op` and `claude`.
# Usage: tests/claude-secure.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUT="$REPO/home/.local/bin/claude-secure"
WORK="$(mktemp -d)"
trap 'rm -f -- "$WORK"/h/.claude/settings.json "$WORK"/h/.config/claude/secure-settings.json "$WORK"/h/.config/claude/secrets.env "$WORK"/h/.config/op/claude-sa-token "$WORK"/bin/op "$WORK"/bin/claude "$WORK"/out' EXIT

PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); printf '\e[32m ok\e[0m %s\n' "$1"; }
fail() { FAIL=$((FAIL + 1)); printf '\e[31mFAIL\e[0m %s\n%s\n' "$1" "$(cat "$WORK/out")"; }

mkdir -p "$WORK/bin" "$WORK/h/.claude" "$WORK/h/.config/claude" "$WORK/h/.config/op"

# Stub op: record what it got, then run the command after `--` like `op run` does.
cat >"$WORK/bin/op" <<'STUB'
#!/usr/bin/env bash
printf 'OP_ARGS=%s\nOP_TOKEN=%s\n' "$*" "${OP_SERVICE_ACCOUNT_TOKEN:-unset}"
while [[ $# -gt 0 && "$1" != "--" ]]; do shift; done
shift
exec "$@"
STUB
cat >"$WORK/bin/claude" <<'STUB'
#!/usr/bin/env bash
printf 'CLAUDE_ARGS=%s\nCLAUDE_TOKEN=%s\n' "$*" "${OP_SERVICE_ACCOUNT_TOKEN:-unset}"
STUB
chmod +x "$WORK/bin/op" "$WORK/bin/claude"

GOOD_SETTINGS='{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}'
GOOD_ENV=$'# test item\n\nTEST_USER=op://dev/test/username\nTEST_PASS=op://dev/test/password\n'

SECURE="$WORK/h/.config/claude/secure-settings.json"

# Reset fixtures to a valid setup: masks in the untracked file, user settings empty.
reset() {
    printf '%s' "$GOOD_SETTINGS" >"$SECURE"
    printf '{}' >"$WORK/h/.claude/settings.json"
    printf '%s' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
    printf 'fake-sa-token' >"$WORK/h/.config/op/claude-sa-token"
    chmod 600 "$WORK/h/.config/op/claude-sa-token"
}

run() { HOME="$WORK/h" PATH="$WORK/bin:$PATH" "$SUT" "$@" >"$WORK/out" 2>&1; }

# expect_ok NAME EXPECTED_OUTPUT_LINE ARGS...
expect_ok() {
    local name="$1" want="$2"; shift 2
    if run "$@" && grep -qxF -- "$want" <(sed 's/\x1b\[[0-9;]*m//g' "$WORK/out"); then pass "$name"; else fail "$name"; fi
}
# expect_err NAME EXPECTED_ERROR_SUBSTRING ARGS...
expect_err() {
    local name="$1" want="$2"; shift 2
    if ! run "$@" && grep -qF -- "$want" "$WORK/out"; then pass "$name"; else fail "$name"; fi
}

# Valid setup
reset; expect_ok "check passes and lists secrets" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; expect_ok "launch passes token to op" "OP_TOKEN=fake-sa-token"
reset; expect_ok "op gets env file and no-masking" \
    "OP_ARGS=run --no-masking --env-file=$WORK/h/.config/claude/secrets.env -- env -u OP_SERVICE_ACCOUNT_TOKEN claude --settings $SECURE --resume x" --resume x
reset; expect_ok "claude never receives the token" "CLAUDE_TOKEN=unset"
reset; expect_ok "claude args pass through after --" "CLAUDE_ARGS=--settings $SECURE -h" -- -h
reset; expect_ok "help shows usage" "  -c, --check   Validate the setup and exit without starting Claude" -h

# Secrets file
reset; printf 'TEST_PASS=hunter2\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "plaintext value rejected" "secrets.env:1: TEST_PASS is not an op:// reference" -c
reset; printf 'not a line\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "malformed line rejected" "secrets.env:1: expected NAME=op://..." -c
reset; printf '1BAD=op://dev/x/y\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "invalid variable name rejected" "secrets.env:1: expected NAME=op://..." -c
reset; printf 'TEST_USER=op://dev/test/username' >"$WORK/h/.config/claude/secrets.env"
expect_ok "last line without newline is read" " ok setup valid: TEST_USER" -c
reset; printf '# only a comment\n\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "secrets file with no entries refused" "no secrets listed in" -c
reset; printf '%sTEST_PASS=hunter2\n' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
expect_err "plaintext value after valid lines blocks launch" "secrets.env:5: TEST_PASS is not an op:// reference"
reset; rm "$WORK/h/.config/claude/secrets.env"
expect_err "missing secrets file" "missing $WORK/h/.config/claude/secrets.env" -c

# Masks
reset; printf '%s\nEXTRA=op://dev/x/y\n' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
expect_err "unmasked secret refuses to start" "EXTRA has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":[]}]}}}' >"$SECURE"
expect_err "mask with empty injectHosts refused" "TEST_PASS has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"deny","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "deny entry is not a mask" "TEST_PASS has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "missing tlsTerminate refused" "sandbox.network.tlsTerminate is not set" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USERX","mode":"mask","injectHosts":["h"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["h"]}]}}}' >"$SECURE"
expect_err "mask name must match exactly" "TEST_USER has no mask entry with injectHosts" -c

# Separate masks file
reset; rm "$SECURE"
expect_err "missing masks file refused" "missing $SECURE" -c
reset; printf '{not json' >"$SECURE"
expect_err "unparseable masks file refused" "cannot parse" -c
reset; printf '%s' "$GOOD_SETTINGS" >"$WORK/h/.claude/settings.json"; printf '{}' >"$SECURE"
expect_ok "masks in user settings still count" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$WORK/h/.claude/settings.json"
printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_ok "masks and tlsTerminate merge across both files" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}}}}' >"$WORK/h/.claude/settings.json"
printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "secret masked in neither file refused" "TEST_PASS has no mask entry with injectHosts" -c

# Token file
reset; chmod 644 "$WORK/h/.config/op/claude-sa-token"
expect_err "token readable by others refused" "must be mode 600" -c
reset; chmod 700 "$WORK/h/.config/op/claude-sa-token"
expect_err "token mode 700 refused" "must be mode 600" -c
reset; rm "$WORK/h/.config/op/claude-sa-token"
expect_err "missing token file" "missing $WORK/h/.config/op/claude-sa-token" -c

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
(( FAIL == 0 ))
